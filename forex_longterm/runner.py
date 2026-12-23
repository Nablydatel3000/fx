import os, sys, sqlite3, signal, time, shutil, fcntl, subprocess, csv, logging, resource
from logging.handlers import RotatingFileHandler
from pathlib import Path
from datetime import datetime, timezone
from email.message import EmailMessage
from market import load, digest, Series
import json, hashlib
from research import VERSION, expanded, ident, screen, calendar_split, compare, Config

STOP = False
ROOT = Path(__file__).resolve().parent


def stop(*args):
    global STOP
    STOP = True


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
        cg = Path("/sys/fs/cgroup") / Path(
            "/proc/self/cgroup"
        ).read_text().strip().split("::")[-1].lstrip("/")
        if int((cg / "memory.current").read_text()) > 315 * 1024**2:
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
            row = json.loads(body)
            data["tests"] += row["tests"]
            data["unique"] += 1
            for i in range(1, stage + 1):
                data["stages"][i] += 1
            if stage < 7:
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
    target = os.getenv("FX_EMAIL")
    if target:
        mail = EmailMessage()
        mail["To"] = target
        mail["Subject"] = "FOREX LONG-TERM M1 " + today
        mail.set_content(text)
        try:
            subprocess.run(
                ["/usr/sbin/sendmail", "-t", "-oi"],
                input=mail.as_bytes(),
                check=True,
                timeout=30,
            )
        except (OSError, subprocess.SubprocessError):
            logging.exception("mail delivery failed")
    with db:
        db.execute("insert or replace into meta values('reported',?)", (today,))


class CheckedSeries(Series):
    def __init__(self, b, home):
        self.a = b.a
        self.home = home
        self.calls = 0

    def __getitem__(self, i):
        self.calls += 1
        if self.calls % 16384 == 0:
            if STOP:
                raise InterruptedError
            guard(self.home)
        return super().__getitem__(i)


def main():
    started = time.monotonic()
    mode = sys.argv[1]
    home = Path(os.environ.get("FX_HOME", "state")).resolve()
    home.mkdir(parents=True, exist_ok=True, mode=0o700)
    if mode == "report":
        print((home / "report.json").read_text())
        return
    logging.basicConfig(
        handlers=[
            RotatingFileHandler(home / "errors.log", maxBytes=131072, backupCount=2)
        ]
    )
    guard(home)
    if mode == "run":
        owner = open(home / "process.lock", "a")
        fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if os.environ.get("FX_SERVICE") != "1":
            raise RuntimeError("systemd only")
        subprocess.run(
            [sys.executable, "-B", "-m", "unittest", "test_fx"], cwd=ROOT, check=True
        )

    def progress():
        if STOP:
            raise InterruptedError
        guard(home)

    b, passport = load(sys.argv[2], sys.argv[3], sys.argv[4], progress)
    if STOP:
        return
    code = hashlib.sha256(
        "".join(digest(x) for x in sorted(ROOT.glob("*.py"))).encode()
    ).hexdigest()
    key = hashlib.sha256(
        json.dumps([passport, code], sort_keys=True).encode()
    ).hexdigest()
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
    start = int(dict(db.execute("select * from meta")).get("checkpoint", 0))
    lo, hi = period(0, 12)[0][0]
    ranges = sorted(b[i][3] - b[i][4] for i in range(lo, hi))
    cut = ranges[len(ranges) // 2]
    del ranges
    trials = sum(1 for _ in expanded())
    for i, p in enumerate(expanded()):
        if not i % 2:
            parent = ident(p)
        if i < start:
            continue
        if STOP:
            break
        guard(home)
        daily(db, home, started)
        if i % 2:
            prior = db.execute(
                "select stage from results where id=?", (parent,)
            ).fetchone()
            if not prior or prior[0] < 3:
                save(db, i, None)
                continue
        if db.execute("select 1 from results where id=?", (ident(p),)).fetchone():
            save(db, i, None)
        else:
            result = screen(b, period, p, trials, cut)
            save(db, i, result)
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
