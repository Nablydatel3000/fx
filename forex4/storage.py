"""Versioned, locked SQLite. No datasets or credentials in the repository."""

import fcntl, sqlite3, json, hashlib, shutil, os
from pathlib import Path


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def identity(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


class Store:
    def __init__(self, path, manifest):
        self.path = Path(path)
        self.path.mkdir(parents=True, exist_ok=True, mode=0o700)
        if shutil.disk_usage(self.path).free < 400 * 1024**2:
            raise RuntimeError("disk reserve")
        self.lock = (self.path / "lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lock.close()
            raise
        self.db = sqlite3.connect(self.path / "study.sqlite")
        try:
            if self.db.execute("pragma user_version").fetchone()[0] not in (0, 1):
                raise ValueError("schema")
            self.db.executescript(
                """pragma synchronous=FULL; pragma max_page_count=65536;
            pragma cache_size=-2048; pragma user_version=1;
            create table if not exists meta(k text primary key,v text);
            create table if not exists trials(id text primary key,config text,score real,body text);
            create table if not exists artifacts(id text primary key,body text);
            """
            )
            key = identity(manifest)
            with self.db:
                self.db.execute(
                    "insert or ignore into meta values('manifest',?)", (key,)
                )
            if (
                self.db.execute("select v from meta where k='manifest'").fetchone()[0]
                != key
            ):
                raise ValueError("manifest changed")
        except Exception:
            self.close()
            raise

    def close(self):
        if hasattr(self, "db"):
            self.db.close()
        self.lock.close()

    def trial(self, config):
        row = self.db.execute(
            "select score,body from trials where id=?", (identity(config),)
        ).fetchone()
        return None if row is None else (row[0], json.loads(row[1]))

    def save(self, config, score, body):
        if shutil.disk_usage(self.path).free < 400 * 1024**2:
            raise RuntimeError("disk reserve")
        with self.db:
            self.db.execute(
                "insert into trials values(?,?,?,?)",
                (identity(config), canonical(config), float(score), canonical(body)),
            )
            self.db.execute(
                "insert or replace into meta values('checkpoint',?)",
                (identity(config),),
            )

    def artifact(self, key, body):
        with self.db:
            self.db.execute("insert into artifacts values(?,?)", (key, canonical(body)))

    def get(self, key):
        row = self.db.execute(
            "select body from artifacts where id=?", (key,)
        ).fetchone()
        return json.loads(row[0]) if row else None


def atomic_json(path, body):
    path = Path(path)
    partial = path.with_suffix(path.suffix + ".partial")
    with partial.open("w") as stream:
        stream.write(canonical(body))
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(partial, path)
