"""Verify core/policy_alerts.py against live DB."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

_TMP = ROOT / ".tmp"
_TMP.mkdir(exist_ok=True)
os.environ["TMP"] = os.environ["TEMP"] = str(_TMP)
tempfile.tempdir = str(_TMP)

for stream in (sys.stdout, sys.stderr):
    try:
        stream.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass

import pandas as pd                                 # noqa: E402
from streamlit.testing.v1 import AppTest            # noqa: E402

from config.database import run_query               # noqa: E402
from core.auth import SESSION_USER                  # noqa: E402
from core.policy_alerts import evaluate_policy_alerts  # noqa: E402
from core.queries import (                          # noqa: E402
    Q_ELEC_GEN,
    Q_ENERGY_OVERVIEW,
    Q_NATURAL_GAS,
    Q_PRIMARY_SUPPLY,
    Q_RENEWABLE_ENERGY,
)


def main() -> int:
    # 1. Live DB evaluation
    res = evaluate_policy_alerts(
        overview_df=run_query(Q_ENERGY_OVERVIEW),
        primary_df=run_query(Q_PRIMARY_SUPPLY),
        re_df=run_query(Q_RENEWABLE_ENERGY),
        gas_df=run_query(Q_NATURAL_GAS),
        gen_df=run_query(Q_ELEC_GEN),
    )
    alerts = res["alerts"]
    assert len(alerts) >= 5, f"Expected >= 5 watchlist checks, got {len(alerts)}"
    print(
        f"[OK] Live DB Watchlist: total={len(alerts)} "
        f"(red={res['red_count']}, amber={res['amber_count']}, green={res['green_count']})"
    )
    for a in alerts:
        print(f"     - [{a['zone'].upper():5s}] {a['title']} ({a['year']}): {a['summary']}")

    # 2. Synthetic red-zone test (high T&D losses, critical gas, widening supply gap)
    ov_syn = pd.DataFrame([
        {"calendar_year": 2021, "total_primary_supply_toe": 100.0, "total_final_consumption_toe": 72.0,
         "total_losses_toe": 28.0, "td_losses_toe": 1.5},
        {"calendar_year": 2024, "total_primary_supply_toe": 100.0, "total_final_consumption_toe": 60.0,
         "total_losses_toe": 45.0, "td_losses_toe": 22.0},
    ])
    gas_syn = pd.DataFrame([
        {"calendar_year": 2024, "production_bcf": 600.0, "consumption_bcf": 1000.0},
    ])
    syn_res = evaluate_policy_alerts(
        overview_df=ov_syn,
        primary_df=pd.DataFrame([{"calendar_year": 2024, "source_name": "LNG Imports", "supply_toe": 40.0, "imports_toe": 40.0}]),
        re_df=pd.DataFrame(),
        gas_df=gas_syn,
        gen_df=pd.DataFrame(),
    )
    syn_keys = {a["key"]: a for a in syn_res["alerts"]}
    assert syn_keys["td_losses_pct"]["zone"] == "red", f"Expected red T&D alert, got {syn_keys['td_losses_pct']}"
    assert syn_keys["gas_self_suff_pct"]["zone"] == "red", f"Expected red gas alert, got {syn_keys['gas_self_suff_pct']}"
    assert syn_keys["supply_gap_trend"]["zone"] == "red", f"Expected red supply gap alert, got {syn_keys['supply_gap_trend']}"
    print("[OK] Synthetic red-zone thresholds triggered accurately.")

    # 3. Render Overview via AppTest and assert Admin Threshold Watchlist HTML
    at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=300)
    at.session_state[SESSION_USER] = {"user_id": 1, "username": "verify", "full_name": "Verify Admin", "role": "admin"}
    at.run()
    assert not at.exception, f"Overview AppTest raised: {at.exception}"
    html_blob = "\n".join(str(m.value) for m in at.markdown)
    assert "Policy Alerts" in html_blob, "Policy Alerts strip missing on Overview"
    print("[OK] Overview page rendered Policy Alerts strip cleanly.")
    return 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
