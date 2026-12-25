"""Read source files, stable-copy SQLite+WAL, snapshot privately; never execute research."""
import hashlib,json,os,shutil,sqlite3,sys,tempfile,zipfile
from pathlib import Path
EXPECTED='0871ee9decd05917ec1abca7bf7e592995d5fb180944f1f0221425b5aaab711c'


def digest(p):
    with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()


def export(source_root=Path('/'),temporary_parent=None):
    source_root=Path(source_root)
    required=['opt/forex-momentum/results.csv','opt/forex-momentum/check.py','opt/forex-mega-v2/research.sqlite','opt/forex-longterm/data/FxPro_EURUSD_M1.zip']
    for name in required:
        if not (source_root/name).is_file():raise FileNotFoundError('/'+name)
    archive=source_root/required[-1];archive_hash=digest(archive)
    files=set(required[:-1])
    if archive_hash!=EXPECTED:files.add(required[-1])
    dbname='opt/forex-mega-v2/research.sqlite'
    wal_existed=(source_root/(dbname+'-wal')).exists()
    if (source_root/(dbname+'-journal')).exists():raise RuntimeError('Rollback journal present; retry during a quiet interval')
    if wal_existed:files.add(dbname+'-wal')
    for folder in ('opt/forex-momentum','opt/forex-mega-v2','opt/forex-longterm','opt/forex-monthly','opt/forex-mega-research','opt/forex-research'):
        if (source_root/folder/'results.csv').is_file():files.add(folder+'/results.csv')
        for path,dirs,names in os.walk(source_root/folder,followlinks=False):
            dirs[:]=[d for d in dirs if not d.startswith('.') and d not in ('venv','env','__pycache__','node_modules','data')]
            for name in names:
                p=Path(path)/name
                if p.is_symlink():continue
                if p.suffix in ('.py','.mq5','.mqh','.set','.c','.h','.cpp','.hpp') or (name.startswith('requirements') and name.endswith('.txt')):files.add(str(p.relative_to(source_root)))
    total=sum((source_root/name).stat().st_size for name in files)
    if shutil.disk_usage(temporary_parent or tempfile.gettempdir()).free<2*total+256*1024**2:raise OSError('Insufficient export space: need 2x input sizes + 256MiB reserve')
    work=Path(tempfile.mkdtemp(prefix='forex-exits-export-',dir=temporary_parent));os.chmod(work,0o700)
    try:
        raw=work/'copied';raw.mkdir()
        before={name:digest(source_root/name) for name in sorted(files)}
        for name in sorted(files):
            target=raw/name;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source_root/name,target)
        after={name:digest(source_root/name) for name in sorted(files)}
        if before!=after or wal_existed!=(source_root/(dbname+'-wal')).exists() or (source_root/(dbname+'-journal')).exists() or digest(archive)!=archive_hash:raise RuntimeError('Source changed during copy; retry later without stopping services')
        if any(digest(raw/name)!=sha for name,sha in before.items()):raise RuntimeError('Copy hash mismatch')
        # Only the private copy is opened by SQLite. Source DB/SHM are never opened.
        copy=sqlite3.connect(raw/dbname);snapshot=work/'research.snapshot.sqlite'
        dest=sqlite3.connect(snapshot)
        try:
            copy.backup(dest)
            if dest.execute('pragma quick_check').fetchone()[0]!='ok':raise RuntimeError('Snapshot integrity')
        finally:dest.close();copy.close()
        meta=dict(original_paths_and_sha256=before,archive_sha256=archive_hash,archive_included=archive_hash!=EXPECTED,
          database='SQLite backup of stable binary DB+committed WAL copy, not original file hash',
          snapshot_sha256=digest(snapshot),source_database_opened=False,python_version=sys.version.split()[0],
          missing_evidence='Original Adaptive Pullback v1 MQ5/SET/tester report may be elsewhere; include separately if absent')
        (raw/'MANIFEST.json').write_text(json.dumps(meta,indent=2))
        # Free copied DB/WAL before packaging the standalone snapshot.
        for name in (dbname,dbname+'-wal',dbname+'-shm'):
            p=raw/name
            if p.exists():p.unlink()
        shutil.move(snapshot,raw/dbname)
        output=work/'forex-exits-inputs.zip'
        with zipfile.ZipFile(output,'w',compression=zipfile.ZIP_DEFLATED,compresslevel=1) as z:
            for p in raw.rglob('*'):
                if p.is_file():z.write(p,str(p.relative_to(raw)))
        shutil.rmtree(raw)
        output.with_suffix('.zip.sha256').write_text(digest(output)+'  '+output.name+'\n')
        return output
    except BaseException:
        shutil.rmtree(work);raise

if __name__=='__main__':print(export())
