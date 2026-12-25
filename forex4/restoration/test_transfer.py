import unittest,tempfile,sqlite3,hashlib,zipfile,json,importlib.util
from pathlib import Path
spec=importlib.util.spec_from_file_location('exit_export',Path(__file__).with_name('export_vps_inputs.py'))
m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)

class Export(unittest.TestCase):
    def test_committed_wal_is_preserved_and_sources_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)/'source'
            for folder in ('forex-momentum','forex-mega-v2','forex-longterm/data'):(root/'opt'/folder).mkdir(parents=True)
            (root/'opt/forex-momentum/check.py').write_text("raise RuntimeError('MUST NEVER EXECUTE')")
            (root/'opt/forex-momentum/results.csv').write_text('config,profit\nfixture,123\n')
            (root/'opt/forex-longterm/data/FxPro_EURUSD_M1.zip').write_bytes(b'fixture only')
            p=root/'opt/forex-mega-v2/research.sqlite';db=sqlite3.connect(p)
            db.execute('pragma journal_mode=WAL');db.execute('create table evidence(value)');db.execute('insert into evidence values(42)');db.commit()
            before={str(f):m.digest(f) for f in root.rglob('*') if f.is_file()}
            output=m.export(root,tmp)
            self.assertEqual(before,{str(f):m.digest(f) for f in root.rglob('*') if f.is_file()})
            with zipfile.ZipFile(output) as z:
                z.extract('opt/forex-mega-v2/research.sqlite',Path(tmp)/'verify')
                manifest=json.loads(z.read('MANIFEST.json'));self.assertFalse(manifest['source_database_opened'])
                self.assertTrue(manifest['archive_included'])
            check=sqlite3.connect(Path(tmp)/'verify/opt/forex-mega-v2/research.sqlite')
            self.assertEqual(check.execute('select value from evidence').fetchone()[0],42)
            check.close();db.close()
