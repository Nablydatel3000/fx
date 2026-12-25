import os, sys, sqlite3, signal, time, shutil, fcntl, subprocess, csv, logging, resource
from logging.handlers import RotatingFileHandler
from pathlib import Path
from datetime import datetime, timezone
from mailer import deliver
from market import load, digest, Series
from fxpro_audit import EXPECTED
import json, hashlib
from dataclasses import asdict
from analysis_fx import evaluate
from research import (
    BASE,
    VERSION,
    discover,
    failed,
    ident,
    screen,
    calendar_split,
    compare,
    Config,
)

STOP = False
ROOT = Path(__file__).resolve().parent


def stop(*args):
    global STOP
    STOP = True


def cgroup():
    return Path("/sys/fs/cgroup") / Path("/proc/self/cgroup").read_text().strip().split(
        "::"
    )[-1].lstrip("/")


def validate_limits():
    cg = cgroup()
    quota, period = map(int, (cg / "cpu.max").read_text().split())
    if (
        quota * 10 != period * 3
        or int((cg / "memory.max").read_text()) != 350 * 1024**2
        or (cg / "memory.swap.max").read_text().strip() != "0"
        or os.nice(0) != 19
    ):
        raise RuntimeError("unexpected service limits")


def memory():
    values = {}
    for key in ("current", "peak", "max"):
        path = (
            Path("/sys/fs/cgroup")
            / Path("/proc/self/cgroup").read_text().strip().split("::")[-1].lstrip("/")
            / ("memory." + key)
        )
        if path.exists():
            values[key] = path.read_text().strip()
    return dict(values, rss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)


def guard(home):
    if shutil.disk_usage(home).free < 400 * 1024**2:
        raise RuntimeError("disk reserve")
    if resource.getrusage(resource.RUSAGE_SELF).ru_maxrss > 300 * 1024:
        raise RuntimeError("RSS")
    if os.getenv("FX_SERVICE"):
        if int(memory()["current"]) > 315 * 1024**2:
            raise RuntimeError("service memory")


def connect(home, key):
    handle = open(home / "lock", "a")
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        raise
    db = sqlite3.connect(home / "state.sqlite")
    if db.execute("pragma user_version").fetchone()[0] not in (0, 1):
        raise ValueError("schema")
    db.executescript("""pragma max_page_count=98304;
 pragma cache_size=-2048;
 create table if not exists meta(key text primary key,value text);
 create table if not exists results(id text primary key,stage integer,score real,body text);
 create index if not exists ranked on results(score desc);
 pragma user_version=1;""")
    with db:
        db.execute("insert or ignore into meta values ('run',?)", (key,))
    if dict(db.execute("select * from meta"))["run"] != key:
        db.close()
        handle.close()
        raise ValueError("new state directory required")
    return db, handle


def save(db, i, result):
    with db:
        if result:
            db.execute(
                "insert into results values(?,?,?,?)",
                (
                    result["id"],
                    result["stage"],
                    result["score"],
                    json.dumps(result, allow_nan=False),
                ),
            )
        db.execute("insert or replace into meta values ('checkpoint',?)", (str(i + 1),))


def report(db, home, started):
    data = dict(
        version=VERSION,
        meta=dict(db.execute("select * from meta")),
        uptime_s=time.monotonic() - started,
        cpu_s=time.process_time(),
        memory=memory(),
        free=shutil.disk_usage(home).free,
        tests=0,
        unique=0,
        excluded=0,
        stages=dict.fromkeys(range(1, 8), 0),
        reasons={},
        top=[],
        errors=[],
    )
    if (home / "errors.log").exists():
        data["errors"] = (home / "errors.log").read_text()[-1500:]
    with open(home / "candidates.tmp", "w") as f, open(home / "export.tmp", "w") as g:
        writer = csv.writer(g)
        writer.writerow(["id", "score", "config", "status"])
        f.write("[")
        for stage, body in db.execute(
            "select stage,body from results order by score desc"
        ):
            if data["unique"] % 128 == 0:
                guard(home)
                if STOP:
                    raise InterruptedError
            row = json.loads(body)
            data["tests"] += row["tests"]
            data["unique"] += 1
            for i in range(1, stage + 1):
                data["stages"][i] += 1
            if stage == 2 and not row["reason"]:
                data["awaiting_validation"] = data.get("awaiting_validation", 0) + 1
            elif stage < 7:
                data["excluded"] += 1
                for reason in row["reason"]:
                    k = str(reason)
                    data["reasons"][k] = data["reasons"].get(k, 0) + 1
            else:
                if data["top"]:
                    f.write(",")
                f.write(body)
                writer.writerow(
                    [row["id"], row["score"], json.dumps(row["config"]), row["status"]]
                )
                if len(data["top"]) < 3:
                    data["top"].append(row)
        f.write("]")
    if not data["top"]:
        data["status"] = "Ни одна стратегия не прошла критерии"
    for src, dst in [
        ("candidates.tmp", "candidates.json"),
        ("export.tmp", "candidates.csv"),
    ]:
        os.replace(home / src, home / dst)
    text = json.dumps(data, ensure_ascii=False, indent=2)
    atomic(home / "report.json", text)
    return text


def atomic(path, text):
    tmp = path.with_suffix(".partial")
    tmp.write_text(text)
    tmp.replace(path)


def daily(db, home, started):
    today = str(datetime.now(timezone.utc).date())
    if dict(db.execute("select * from meta")).get("reported") == today:
        return
    text = report(db, home, started)
    # Reserve the UTC date durably before SMTP. Ambiguous delivery must not
    # produce a second message after an interrupted process restarts.
    with db:
        claimed = db.execute(
            "insert or ignore into meta values(?, 'reserved')", ("mail:" + today,)
        ).rowcount
        db.execute("insert or replace into meta values('reported',?)", (today,))
    if claimed:
        sent = deliver("FOREX LONG-TERM M1 " + today, text)
        with db:
            db.execute(
                "update meta set value=? where key=?",
                ("accepted" if sent else "unconfirmed", "mail:" + today),
            )


class CheckedSeries(Series):
    def __init__(self, b, home):
        self.a = b.a
        self.home = home
        self.calls = 0

    def progress(self):
        if STOP:
            raise InterruptedError
        guard(self.home)

    def __getitem__(self, i):
        self.calls += 1
        if self.calls % 16384 == 0:
            self.progress()
        return super().__getitem__(i)


def pipeline(db, b, period, cut, tick, seeds=None, *, benchmark=False):
    """Commit each training observation. Replay cached train-only decisions on restart."""
    db.execute(
        """create table if not exists development(
        seq integer primary key, id text unique not null, metrics text not null, eligible integer not null)"""
    )
    meta = dict(db.execute("select * from meta"))
    count = db.execute("select count(*) from development").fetchone()[0]
    windows, months = period(0, 12)

    def probe(p, generation, parent):
        nonlocal count
        tick()
        key = ident(p)
        cached = db.execute(
            "select metrics from development where id=?", (key,)
        ).fetchone()
        if cached:
            return json.loads(cached[0])
        train = evaluate(b, p, BASE, windows, months)
        reasons = failed(train)
        result = dict(
            id=key,
            config=asdict(p),
            generation=generation,
            parent=parent,
            stage=2,
            train=train,
            tests=1,
            score=None,
            reason=reasons,
        )
        with db:
            db.execute(
                "insert into development(id,metrics,eligible) values(?,?,?)",
                (key, json.dumps(train, allow_nan=False), int(not reasons)),
            )
            db.execute(
                "insert into results values(?,2,null,?)", (key, json.dumps(result))
            )
            count += 1
            db.execute(
                "insert or replace into meta values('checkpoint',?)",
                (f"train:{count}",),
            )
        return train

    if "frozen" not in meta:
        if benchmark:
            if not seeds or len(seeds) > 28:
                raise ValueError("benchmark queue")
            for seed in seeds:
                probe(seed, 0, None)
            return
        discover(probe, seeds)
    roster = hashlib.sha256()
    for entry in db.execute(
        "select seq,id,eligible,metrics from development order by seq"
    ):
        roster.update(json.dumps(entry).encode())
    if "frozen" not in meta:
        with db:
            db.execute("insert into meta values('frozen',?)", (roster.hexdigest(),))
            db.execute("insert into meta values('trials',?)", (str(count),))
    elif count != int(meta["trials"]) or roster.hexdigest() != meta["frozen"]:
        raise RuntimeError("changed training roster")

    # Validation never invokes discover. No new parameters can enter the roster.
    last = int(meta.get("validated_row", 0))
    while True:
        batch = db.execute(
            """select d.seq,d.id,d.metrics,r.body from development d
            join results r on d.id=r.id where d.eligible=1 and d.seq>?
            order by d.seq limit 16""",
            (last,),
        ).fetchall()
        if not batch:
            break
        for last, key, metrics, body in batch:
            tick()
            row = json.loads(body)
            p = Config(**row["config"])
            if ident(p) != key or row["train"] != json.loads(metrics):
                raise RuntimeError("changed candidate")
            result = screen(b, period, p, max(count, 22332), cut, trained=row["train"])
            result.update(parent=row["parent"], generation=row["generation"])
            with db:
                db.execute(
                    "update results set stage=?,score=?,body=? where id=?",
                    (
                        result["stage"],
                        result["score"],
                        json.dumps(result, allow_nan=False),
                        result["id"],
                    ),
                )
                db.execute(
                    "insert or replace into meta values('validated_row',?)",
                    (str(last),),
                )
                db.execute(
                    "insert or replace into meta values('checkpoint',?)",
                    (f"validation:{last}",),
                )
    with db:
        db.execute("insert or replace into meta values('checkpoint','complete')")


def log_handler(home):
    return RotatingFileHandler(home / "errors.log", maxBytes=131072, backupCount=2)


def identity(passport):
    code = hashlib.sha256(
        "".join(digest(x) for x in sorted(ROOT.glob("*.py"))).encode()
    ).hexdigest()
    key = hashlib.sha256(
        json.dumps([passport, code], sort_keys=True).encode()
    ).hexdigest()
    return code, key


def main():
    started = time.monotonic()
    mode = sys.argv[1]
    home = Path(os.environ.get("FX_HOME", "state")).resolve()
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    if mode == "report":
        print((home / "report.json").read_text())
        return
    logging.basicConfig(handlers=[log_handler(home)])
    guard(home)
    if mode == "run":
        owner = open(home / "process.lock", "a")
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if os.environ.get("FX_SERVICE") != "1":
            raise RuntimeError("systemd only")
        validate_limits()
        subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "test_fx"],
            cwd=ROOT,
            check=True,
            env={k: v for k, v in os.environ.items() if not k.startswith("FX_")},
        )

    def progress():
        if STOP:
            raise InterruptedError
        guard(home)

    b, passport = load(sys.argv[2], sys.argv[3], sys.argv[4], progress)
    if STOP:
        return
    code, key = identity(passport)
    if mode == "inspect":
        from engines import Trade

        with (home / (key + ".csv.partial")).open("w") as stream:
            ledger = csv.writer(stream)
            ledger.writerow(Trade._fields)
            control = compare(b, Config(), 0, len(b), ledger)
        (home / (key + ".csv.partial")).replace(home / (key + ".csv"))
        passport.update(
            code=code,
            key=key,
            control_trades=control,
            memory=memory(),
        )
        atomic(home / (key + ".json"), json.dumps(passport, indent=2))
        print(json.dumps(passport, indent=2))
        return
    if (
        mode != "run"
        or passport["source"] != "FxPro"
        or passport["rows"] != 999505
        or passport["sha256"] != EXPECTED
        or not passport["first"].startswith("2024-04-17")
        or not passport["last"].startswith("2026-12-23")
    ):
        raise ValueError("archive")
    approval = json.loads(Path("/etc/forex-longterm.approval").read_text())
    if any(
        approval.get(k) != key
        for k in ("fxpro_review", "load_review", "owner", "search")
    ):
        raise PermissionError("gates")
    b = CheckedSeries(b, home)
    period = calendar_split(b)
    if not compare(b, Config(), 0, len(b)):
        raise ValueError("no control trades")
    db, lock = connect(home, key)
    with db:
        db.execute(
            "insert or replace into meta values('passport',?)", (json.dumps(passport),)
        )
    lo, hi = period(0, 12)[0][0]
    ranges = sorted(b[i][3] - b[i][4] for i in range(lo, hi))
    cut = ranges[len(ranges) // 2]
    del ranges

    def tick():
        progress()
        if db.execute("select 1 from results limit 1").fetchone():
            daily(db, home, started)

    try:
        pipeline(db, b, period, cut, tick)
    except InterruptedError:
        if not STOP:
            raise
        return
    report(db, home, started)
    while not STOP:
        guard(home)
        daily(db, home, started)
        time.sleep(5)


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    try:
        main()
    except InterruptedError:
        if not STOP:
            raise
    except Exception:
        logging.exception("stopped")
        raise
