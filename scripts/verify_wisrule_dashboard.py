"""Check that the dashboard and the command line give identical WisRule results.

Run from the project folder:   python scripts/verify_wisrule_dashboard.py
For each case it runs the dashboard engine (dashboard_run) and the command line
(python wise_final_v3.py --batch ...) and compares the rules CSV files (run_id ignored).
"""
import glob, io, shutil, subprocess, sys, tempfile, warnings
from pathlib import Path
warnings.filterwarnings("ignore")
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import pandas as pd
import wise_final_v3 as W

DB = ROOT / "energy.db"
CASES = [dict(), dict(context="gdp_growth_rate"), dict(design="B", context="gas_shortfall_rate"),
         dict(design="C", context="sustainability_rating"), dict(design="D", context="grid_loss_rate"),
         dict(design="E"), dict(design="F"), dict(province="Punjab"), dict(province="KPK", context="gdp_growth_rate"),
         dict(time="T2", support=0.25), dict(year_group=5, support=0.10, confidence=0.90, coverage=0.80)]
FLAG = dict(year_group="--year-group", time="--time", province="--province", design="--design",
            context="--context", support="--supports", confidence="--mc", coverage="--min-coverage")
ok = 0
for c in CASES:
    d = W.dashboard_run(DB, make_report=False, **c)
    dash = pd.read_csv(io.BytesIO(d["rules_csv"])).drop(columns=["run_id"])
    out = tempfile.mkdtemp()
    args = [sys.executable, str(ROOT / "wise_final_v3.py"), "--batch", "--out-dir", out]
    for k, v in c.items():
        args += [FLAG[k], str(v)]
    subprocess.run(args, check=True, capture_output=True, cwd=ROOT)
    cli = pd.read_csv(glob.glob(out + "/*_rules.csv")[0]).drop(columns=["run_id"])
    shutil.rmtree(out, ignore_errors=True)
    same = dash.equals(cli)
    ok += same
    print(f"{str(c):70s} dashboard {(dash.set == 'final').sum():4d}  command line {(cli.set == 'final').sum():4d}  "
          f"{'IDENTICAL' if same else 'DIFFERENT'}")
print(f"\n{ok}/{len(CASES)} identical")
