"""End-to-end verification of Executive PDF exports across all 11 reportable dashboards."""

from __future__ import annotations

import io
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

from pypdf import PdfReader                         # noqa: E402
from streamlit.testing.v1 import AppTest            # noqa: E402

from core.auth import SESSION_USER                  # noqa: E402
from core.reporting import (                        # noqa: E402
    REPORTABLE_KEYS,
    _STATE_KEY,
    build_pdf_bytes,
)
from dashboards.registry import DASHBOARDS          # noqa: E402

_TEST_USER = {"user_id": 1, "username": "verify", "full_name": "Verify Admin", "role": "admin"}

# Non-default units to prove exports reflect sidebar unit selection
_NON_DEFAULT_UNITS = {
    "energy": "MTOE",
    "electricity": "TWh",
    "power": "GW",
    "gas": "TCF",
    "emission": "Mt",
    "cost": "USD mn",
}


def main() -> int:
    failures = 0
    reportable = [d for d in DASHBOARDS if d["key"] in REPORTABLE_KEYS]

    for dash in reportable:
        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=300)
        at.session_state[SESSION_USER] = _TEST_USER
        at.session_state["unit_prefs"] = dict(_NON_DEFAULT_UNITS)
        at.run()
        if at.exception:
            print(f"[FAIL] {dash['label']}: startup exception -> {at.exception[0].value}")
            failures += 1
            continue

        at.sidebar.selectbox[0].set_value(dash["label"]).run()
        if at.exception:
            print(f"[FAIL] {dash['label']}: render exception -> {at.exception[0].value}")
            failures += 1
            continue

        ctx = at.session_state[_STATE_KEY]
        if not ctx or not ctx.kpis or not ctx.tables or not ctx.charts:
            print(
                f"[FAIL] {dash['label']}: incomplete report context "
                f"(kpis={len(ctx.kpis) if ctx else 0}, tables={len(ctx.tables) if ctx else 0}, "
                f"charts={len(ctx.charts) if ctx else 0})"
            )
            failures += 1
            continue

        # 1. Verify Executive PDF (with real Kaleido PNG rendering + all tables +
        pdf_bytes = build_pdf_bytes(ctx)
        reader = PdfReader(io.BytesIO(pdf_bytes))
        n_pages = len(reader.pages)
        full_txt = "\n".join((p.extract_text() or "") for p in reader.pages)
        if n_pages < 1 or "EXECUTIVE BRIEF" not in full_txt:
            print(f"[FAIL] {dash['label']}: invalid PDF (pages={n_pages})")
            failures += 1
            continue
        first_txt = reader.pages[0].extract_text() or ""

        # Verify selected non-default unit appears in exported metadata
        expected_unit_ok = True
        if dash.get("units"):
            first_dom = dash["units"][0]
            if first_dom in _NON_DEFAULT_UNITS:
                expected_u = _NON_DEFAULT_UNITS[first_dom]
                if expected_u not in first_txt:
                    expected_unit_ok = False
        if not expected_unit_ok:
            print(f"[FAIL] {dash['label']}: active unit missing from PDF metadata")
            failures += 1
            continue

        # 2. Verify one-click download_button (no 2-step st.button) & scenario updates
        if dash["key"] == "q2":
            two_step_btns = [b for b in at.button if str(b.label) == "Export PDF"]
            if two_step_btns:
                print(f"[FAIL] {dash['label']}: Export PDF should be a direct download_button, not a 2-step st.button")
                failures += 1
                continue
            dl_btns = [b for b in at.get("download_button") if str(b.label) == "Export PDF"]
            if not dl_btns:
                print(f"[FAIL] {dash['label']}: Export PDF download_button missing in UI")
                failures += 1
                continue
            # Switch scenario to Solar-led and verify report updates accordingly
            sc_boxes = [s for s in at.sidebar.selectbox if "Pick a scenario" in str(s.label)]
            if sc_boxes:
                sc_boxes[0].set_value("Solar-led").run()
                ctx_solar = at.session_state[_STATE_KEY]
                solar_pdf = build_pdf_bytes(ctx_solar)
                solar_txt = "\n".join((p.extract_text() or "") for p in PdfReader(io.BytesIO(solar_pdf)).pages)
                if "Solar-led" not in solar_txt:
                    print(f"[FAIL] {dash['label']}: scenario change did not propagate to PDF")
                    failures += 1
                    continue

        print(
            f"[OK] {dash['label']:28s} | kpis={len(ctx.kpis)} charts={len(ctx.charts)} "
            f"tables={len(ctx.tables)} insights={len(ctx.insights)} | "
            f"pdf_pages={n_pages} ({len(pdf_bytes)//1024} KB)"
        )

    print(
        "\nAll 11 dashboards passed Executive PDF verification."
        if not failures
        else f"\n{failures} dashboard(s) failed export verification."
    )
    return 1 if failures else 0


if __name__ == "__main__":
    code = main()
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(code)
