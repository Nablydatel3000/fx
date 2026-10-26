"""Read-only source/environment inventory. NEVER compiles MQL5 or runs an MT5 test.
Writes only JSON evidence, with no credentials, account data or environment-variable dump.
"""
from pathlib import Path
import csv, hashlib, json, os, platform, shutil, subprocess

ROOT = Path(__file__).resolve().parents[1]
REPO = ROOT.parent
OUT = ROOT / 'docs' / 'mt5_validation'
CONTROL = 'ad089e6193ad9ab949f3a5514c0a9ff394d8b61f'
REL = 'liquidity_sweep_fixed_v1/EURUSD_M5_LiquiditySweep_fixed_v1.mq5'
EXPECTED = '55b865a6ddb126fb1d89beafaa08b752a0fbd45ebf444dbd7d1c7ffe1acfe61c'
BASE_EXPECTED = '7a99cebf64fbc0b85a0daa6a35aea702c99d29c517cfd7aa5f432bd47bcdf5a5'

def git(*args):
    return subprocess.check_output(['git', *args], cwd=REPO)

def sha(data):
    return hashlib.sha256(data).hexdigest()

source = (REPO / REL).read_bytes()
reference = git('show', f'{CONTROL}:{REL}')
baseline = ROOT / 'EURUSD_M5_LiquiditySweep_baseline.mq5'
base_sha = sha(baseline.read_bytes()) if baseline.exists() else None
assert sha(source) == EXPECTED and source == reference, 'SOURCE DOES NOT MATCH CONTROL'
assert base_sha is None or base_sha == BASE_EXPECTED, 'LOCAL BASELINE CHANGED'
# No raw process arguments, registry dumps, account identifiers, environment or user files published.
names = ['metaeditor64', 'metaeditor', 'MetaEditor64.exe', 'MetaEditor.exe',
         'terminal64', 'terminal64.exe', 'terminal.exe', 'wine', 'wine64',
         'pwsh', 'powershell']
paths = {name: bool(shutil.which(name)) for name in names}
roots = [Path('/workspace'), Path('/opt'), Path('/home'), Path('/mnt'), Path('/root/.wine')]
scan = []
prune = {'.git', 'node_modules', '__pycache__', '.cache', '.venv', 'venv'}
binary_names = {'metaeditor.exe', 'metaeditor64.exe', 'terminal.exe', 'terminal64.exe'}
cache_suffixes = {'.ex5', '.hcc', '.hc', '.tkc'}
for root in roots:
    result = {'root': str(root), 'status': '', 'binary_candidates': 0, 'cache_candidates': 0,
              'unreadable_subdirectories': 0}
    try:
        exists = root.exists()
    except PermissionError:
        result['status'] = 'PERMISSION_DENIED'
        scan.append(result)
        continue
    if not exists:
        result['status'] = 'DOES_NOT_EXIST'
        scan.append(result)
        continue
    def denied(_):
        result['unreadable_subdirectories'] += 1
    for _, dirs, files in os.walk(root, onerror=denied):
        dirs[:] = [d for d in dirs if d not in prune]
        result['binary_candidates'] += sum(f.lower() in binary_names for f in files)
        result['cache_candidates'] += sum(Path(f).suffix.lower() in cache_suffixes for f in files)
    result['status'] = 'SCANNED_WITH_GAPS' if result['unreadable_subdirectories'] else 'SCANNED'
    scan.append(result)
calendars = []
for name in ['server_offsets.csv', 'news.csv', 'early_closes.csv', 'pd_sessions.csv']:
    p = ROOT / 'MQL5' / 'Files' / 'LiquiditySweep' / name
    calendars.append({'relative_path': str(p.relative_to(REPO)), 'exists': p.exists(),
                      'bytes': p.stat().st_size if p.exists() else None,
                      'has_nonwhitespace_content': bool(p.read_bytes().strip()) if p.exists() else None,
                      'historical_authenticity': 'NOT TESTED'})
# Identify candidate CSV schemas without copying values, timestamps, account details or file names.
csv_counts = {'all_workspace_csv': 0, 'candidate_fixed_ls_diagnostic_csv': 0,
              'candidate_raw_ohlc_csv': 0, 'candidate_tick_csv': 0, 'other_strategy_diagnostic_csv': 0}
for parent, dirs, files in os.walk('/workspace'):
    dirs[:] = [d for d in dirs if d not in prune]
    for name in files:
        if not name.lower().endswith('.csv'):
            continue
        csv_counts['all_workspace_csv'] += 1
        try:
            with (Path(parent) / name).open('r', encoding='utf-8-sig', errors='replace') as f:
                header = f.readline().strip().lower()
                fields = {x.strip().strip('<>') for x in next(csv.reader([header]))}
        except OSError:
            continue
        csv_counts['candidate_fixed_ls_diagnostic_csv'] += {'run_id', 'event', 'excursion_quality', 'position_net'} <= fields
        csv_counts['candidate_raw_ohlc_csv'] += {'open', 'high', 'low', 'close'} <= fields
        csv_counts['candidate_tick_csv'] += {'bid', 'ask', 'time_msc'} <= fields
        csv_counts['other_strategy_diagnostic_csv'] += {'variant', 'touch_age', 'm15_ema20', 'm15_ema50', 'run_status'} <= fields
source_evidence = {
    'scope': 'static identity checks only; NOT MQL5 compilation / NOT MT5 runtime',
    'control_commit': CONTROL, 'source_path': REL, 'sha256': sha(source),
    'bytes': len(source), 'lines': len(source.splitlines()),
    'matches_control_blob': source == reference,
    'local_baseline_sha256': base_sha, 'expected_baseline_sha256': BASE_EXPECTED,
    'baseline_check': 'PASS' if base_sha else 'NOT TESTED (baseline not present)',
    'changed_tracked_mq5_vs_control': git('diff', '--name-only', CONTROL, '--', '*.mq5').decode().splitlines(),
    'status': 'PASS',
}
environment_evidence = {
    'date_user_timezone': '2026-10-26 Europe/Saratov',
    'platform': platform.system(), 'architecture': platform.machine(),
    'commands_found_in_PATH': paths, 'scoped_installation_scan': scan,
    'scope_note': 'Accessible directories only. An inaccessible installation or user Windows terminal is not usable here. Not a whole-machine absence proof.',
    'compilation': {'status': 'NOT TESTED', 'errors': None, 'warnings': None,
                    'compiler_log': None, 'reason': 'No accessible MetaEditor/MT5 installation identified.'},
    'backtest': {'status': 'NOT TESTED', 'tester_report': None,
                 'reason': 'No accessible MT5, no successful MQL5 compilation, no identified FxPro raw history/calendar evidence.'},
    'local_ls_calendars': calendars, 'workspace_csv_schema_inventory': csv_counts,
    'data_note': 'Other-strategy CSV/calendars and comparison placeholders are not FxPro fixed-v1 validation data. Candidates are not authenticated data.',
}
OUT.mkdir(parents=True, exist_ok=True)
for name, evidence in [('SOURCE_IDENTITY.json', source_evidence), ('ENVIRONMENT_AND_DATA.json', environment_evidence)]:
    (OUT / name).write_text(json.dumps(evidence, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
print('PASS: source bytes match control commit; local baseline check:', source_evidence['baseline_check'])
print('PASS: no tracked MQ5 changes vs control:', not source_evidence['changed_tracked_mq5_vs_control'])
print('NOT TESTED: MQL5 compilation; errors/warnings unknown; no compilation log exists.')
print('NOT TESTED: FxPro winter/summer/DST ticks and bars, actual financial CSV, Strategy Tester backtest.')
print('Inventory evidence written; no synthetic prices, orders, credentials or account details exported.')
