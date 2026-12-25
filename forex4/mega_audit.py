"""Read-only inventory of prior research. Never imports or executes its code."""

import os, json, sqlite3, hashlib, shutil, tempfile, time
from pathlib import Path

ROOTS = (
    "/opt/forex-mega-v2",
    "/opt/forex-monthly",
    "/opt/forex-momentum",
    "/opt/forex-mega-research",
    "/opt/forex-research",
)


def sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def database(path, max_bytes=256 * 1024**2):
    files = [path] + [
        Path(str(path) + suffix)
        for suffix in ("-wal", "-shm")
        if Path(str(path) + suffix).exists()
    ]
    if any(p.is_symlink() for p in files):
        return dict(status="symlink skipped")
    size = sum(p.stat().st_size for p in files)
    if size > max_bytes:
        return dict(status="size exceeds snapshot budget", bytes=size)
    if shutil.disk_usage("/tmp").free < size + 400 * 1024**2:
        return dict(status="insufficient snapshot reserve")
    before = {str(p): (p.stat().st_size, p.stat().st_mtime_ns, sha(p)) for p in files}
    with tempfile.TemporaryDirectory() as tmp:
        target = Path(tmp) / path.name
        for source in files:
            shutil.copyfile(source, Path(tmp) / source.name)
        after = {
            str(p): (p.stat().st_size, p.stat().st_mtime_ns, sha(p)) for p in files
        }
        if before != after:
            return dict(status="source changed; snapshot rejected")
        db = sqlite3.connect(target.as_uri() + "?mode=ro", uri=True)
        try:
            db.execute("pragma query_only=ON")
            db.execute("pragma trusted_schema=OFF")
            until = time.monotonic() + 3
            db.set_progress_handler(lambda: int(time.monotonic() > until), 1000)
            tables = []
            for (name,) in db.execute(
                "select name from sqlite_master where type='table' order by name limit 32"
            ):
                escaped = '"' + name.replace('"', '""') + '"'
                columns = [
                    dict(name=x[1], type=x[2])
                    for x in db.execute("pragma table_info(" + escaped + ")")
                ]
                try:
                    count = db.execute("select count(*) from " + escaped).fetchone()[0]
                except sqlite3.DatabaseError:
                    count = "unavailable within budget"
                tables.append(dict(name=name, columns=columns, rows=count))
            return dict(
                status="snapshot inspected",
                bytes=size,
                source_files=before,
                schema_version=db.execute("pragma user_version").fetchone()[0],
                tables=tables,
                trust="all profitability fields unverified",
            )
        finally:
            db.close()


def inventory(roots=ROOTS):
    result = []
    for value in roots:
        root = Path(value)
        if not root.is_dir():
            result.append(dict(path=str(root), status="unavailable"))
            continue
        rows = []
        for parent, dirs, names in os.walk(root, followlinks=False):
            dirs[:] = sorted(
                d
                for d in dirs
                if d not in (".git", ".venv", "venv", "node_modules")
                and not (Path(parent) / d).is_symlink()
            )
            for name in sorted(names):
                p = Path(parent) / name
                if p.is_symlink() or p.suffix.lower() not in (
                    ".sqlite",
                    ".sqlite3",
                    ".db",
                    ".csv",
                    ".json",
                    ".npz",
                    ".zip",
                ):
                    continue
                entry = dict(path=str(p.relative_to(root)), bytes=p.stat().st_size)
                if p.suffix.lower() in (".sqlite", ".sqlite3", ".db"):
                    try:
                        entry["database"] = database(p)
                    except (OSError, sqlite3.DatabaseError) as exc:
                        entry["error"] = type(exc).__name__
                rows.append(entry)
                if len(rows) >= 256:
                    break
            if len(rows) >= 256:
                break
        result.append(
            dict(
                path=str(root),
                status="inventory only",
                files=rows,
                truncated=len(rows) >= 256,
            )
        )
    return dict(
        roots=result,
        no_old_profitability_trusted=True,
        requirements=[
            "bind rows to original dataset hash and timezone",
            "preserve signal definitions and parameter identity",
            "deduplicate configuration definitions, not equal profits",
            "replay trade records against current Bid/Ask, fees and account",
            "recompute chronological OOS with outcome purging",
            "mark all previous selection data as used, never a new final test",
        ],
    )


if __name__ == "__main__":
    import sys

    report = inventory(sys.argv[2:] or ROOTS)
    Path(sys.argv[1]).write_text(json.dumps(report, indent=2))
