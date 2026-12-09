"""WisRule page — runs the SAME engine as the command line (wise_final_v3.py).

Every number on this page comes from wise_final_v3.dashboard_run(), which calls run_analysis(),
the function the command-line program (python wise_final_v3.py) also uses.  The page only turns
the drop-down choices into arguments and displays the result, so the dashboard and the command
line give the same rules for the same choices.  The rules CSV and the Word report offered for
download are produced by the engine's own export functions.

Fixed in the engine (not shown as options): v3 context handling, per-context item set,
year-on-year change, 2 levels (Low/High), at most 3 items per itemset, minimum interest 0.01,
minimum UPII 0.10, minimum utility 0.70, at least 5 years per group, a rule must occur in at
least 3 years, equivalent items not merged.
"""

from __future__ import annotations

import sys
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List

import pandas as pd
import streamlit as st

ROOT = Path(__file__).resolve().parents[2]          # project folder (where app.py is)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import wise_final_v3 as W                            # noqa: E402  (the engine file in the project root)

DB_PATH = ROOT / "energy.db"                         # absolute: does not depend on the start folder
OPT = W.DASHBOARD_OPTIONS
PROVINCES = list(W.PROVINCE_ORDER)
ALL = "all"


# =============================================================================
# Helpers
# =============================================================================
def _pct(v: float) -> str:
    return f"{v * 100:g}%"


def _db_stamp() -> float:
    """Changes whenever energy.db is edited (e.g. in 'Manage Energy Data'), so cached results refresh."""
    try:
        return DB_PATH.stat().st_mtime
    except OSError:
        return 0.0


@st.cache_data(show_spinner=False)
def _years(stamp: float) -> tuple[int, int]:
    W.reset_config()
    W.Config.DB_PATH = str(DB_PATH)
    conn = W.connect()
    try:
        data = W.load_data(conn)
    finally:
        conn.close()
    return tuple(data["years"])


@st.cache_data(show_spinner=False)
def _context_info(stamp: float) -> Dict[str, str]:
    """Plain-language label of each background condition with its normal range (resolved from data)."""
    W.reset_config()
    W.Config.DB_PATH = str(DB_PATH)
    conn = W.connect()
    try:
        W.load_data(conn)                            # fills data-based normal ranges
    finally:
        conn.close()
    out = {}
    for c, cfg in W.Config.NUMERIC_CONTEXTS.items():
        out[c] = (f"{W.Config.VARIABLE_INFO.get(c, (c, ''))[0].capitalize()} "
                  f"(normal {cfg['lo']:.3g} to {cfg['hi']:.3g})")
    for c, cfg in W.Config.CATEGORICAL_CONTEXTS.items():
        out[c] = f"{W.Config.VARIABLE_INFO.get(c, (c, ''))[0].capitalize()} (special value: {cfg['abnormal']})"
    return out


@st.cache_data(show_spinner="Finding rules with WisRule…", ttl=3600, max_entries=64)
def _run(stamp: float, year_group: int, time: str, province: str, design: str, context: str | None,
         support: float, confidence: float, coverage: float, flagged: tuple, ua: float) -> Dict[str, Any]:
    out = W.dashboard_run(DB_PATH, year_group=year_group, time=time, province=province, design=design,
                          context=context, support=support, confidence=confidence, coverage=coverage,
                          flagged=list(flagged) or None, ua=ua, validate=False, make_report=True)
    # keep only what the page shows (small and picklable for the cache)
    key, res = next(iter(out["results"].items()))
    return dict(final=res["final"], partial=res["partial"], log=res["log"], evaluated=res["evaluated"],
                algo=res["algo"], summary=out["summary"], selections=out["selections"],
                time_groups=out["time_groups"], years=out["years"], province=out["province"],
                design=out["design"], rules_csv=out["rules_csv"], report_docx=out["report_docx"],
                settings=out["settings"])


def _rules_table(rules: List[Dict[str, Any]]) -> pd.DataFrame:
    rows = []
    for r in rules:
        cases = [c for c in r["context_cases"] if c not in ("context normal", "no context")]
        rows.append({
            "Rule": r["form"],
            "In plain words": W.describe_rule(r),
            "Type": "Positive" if r["type"] == "positive" else "Negative",
            "Holds in": f"{r['n_slices']}/{r['n_total']} groups ({r['coverage']:.0%})",
            "Support": round(r["support"], 3),
            "Confidence": round(r["confidence"], 3),
            "Interest": round(r["interest"], 3),
            "UPII": round(r["upii"], 3),
            "Utility": round(r["utility"], 3),
            "Background condition effect": "; ".join(cases) if cases else "normal / none",
        })
    return pd.DataFrame(rows)


RULE_COLS = {
    "Rule": st.column_config.TextColumn("Rule (if ⇒ then)", width="large"),
    "In plain words": st.column_config.TextColumn("In plain words", width="large"),
    "Type": st.column_config.TextColumn("Type", width="small"),
    "Holds in": st.column_config.TextColumn("Holds in", width="small"),
    "Support": st.column_config.NumberColumn("Support", format="%.3f",
                                             help="share of years in a group in which the whole rule occurs"),
    "Confidence": st.column_config.NumberColumn("Confidence", format="%.3f",
                                                help="when the 'if' part happens, how often the 'then' part follows"),
    "Interest": st.column_config.NumberColumn("Interest", format="%.3f"),
    "UPII": st.column_config.NumberColumn("UPII", format="%.3f"),
    "Utility": st.column_config.NumberColumn("Utility", format="%.3f"),
    "Background condition effect": st.column_config.TextColumn("Background condition effect", width="medium"),
}


# =============================================================================
# 1. SIDEBAR — drop-down menus (same questions as the command line)
# =============================================================================
def sidebar() -> None:
    st.sidebar.markdown('<div class="dsh-side-title">WisRule settings</div>', unsafe_allow_html=True)
    stamp = _db_stamp()

    st.sidebar.selectbox("How many years should one time period cover?", OPT["year_group"],
                         index=OPT["year_group"].index(10), format_func=lambda v: f"{v} years",
                         key="wr_year_group")
    y0, y1 = _years(stamp)
    W.Config.YEAR_GROUP_SIZE = st.session_state["wr_year_group"]
    groups = W.make_time_groups(y0, y1)
    tg_opts = list(groups) + [ALL]
    if st.session_state.get("wr_time") not in tg_opts:
        st.session_state["wr_time"] = ALL
    st.sidebar.selectbox("Which time period do you want to analyse?", tg_opts, key="wr_time",
                         format_func=lambda k: f"All years ({y0}–{y1})" if k == ALL
                         else f"{k} ({groups[k][0]}–{groups[k][1]})")

    st.sidebar.selectbox("Which province do you want to analyse?", PROVINCES + [ALL],
                         index=len(PROVINCES), key="wr_province",
                         format_func=lambda p: "All provinces (recommended)" if p == ALL else p)
    one_prov = st.session_state["wr_province"] != ALL

    if one_prov:
        st.sidebar.caption(f"Grouping: by time period within {st.session_state['wr_province']}")
        design = "A"
    else:
        st.sidebar.selectbox("Do you want to evaluate across time, location, or both?", list(W.DESIGNS),
                             index=0, key="wr_design",
                             format_func=lambda k: f"{k}: {W.DESIGNS[k]['label']}")
        design = st.session_state["wr_design"]

    info = _context_info(stamp)
    if design == "E":
        st.sidebar.caption("Background condition: the special-case provinces chosen below")
        st.sidebar.multiselect("Which provinces should be treated as special cases?", PROVINCES,
                               default=[p for p in W.DEFAULT_FLAGGED["province"] if p in PROVINCES],
                               key="wr_flagged")
        st.sidebar.selectbox("How much extra importance should their rules get?", OPT["ua"],
                             index=OPT["ua"].index(W.DEFAULT_UA), key="wr_ua",
                             format_func=lambda v: {0.05: "A little (+0.05)", 0.10: "Some (+0.10)",
                                                    0.20: "A lot (+0.20)"}.get(v, f"+{v}"))
    else:
        ctx_opts = list(W.Config.NUMERIC_CONTEXTS)
        if design != "D":
            ctx_opts = ["none"] + ctx_opts + list(W.Config.CATEGORICAL_CONTEXTS)
        if st.session_state.get("wr_context") not in ctx_opts:
            st.session_state["wr_context"] = ctx_opts[0]
        st.sidebar.selectbox("Which value do you want to use as the economic/environmental context?",
                             ctx_opts, key="wr_context",
                             format_func=lambda c: "No background condition" if c == "none" else info.get(c, c))

    st.sidebar.selectbox("How common must a rule be to matter?", OPT["support"],
                         index=OPT["support"].index(0.20), key="wr_support",
                         format_func=lambda v: f"{_pct(v)} of the years in a group")
    st.sidebar.selectbox("How reliable must the rule be?", OPT["confidence"],
                         index=OPT["confidence"].index(0.75), key="wr_confidence",
                         format_func=lambda v: {0.50: "50% — at least half the time",
                                                0.75: "75% — three times out of four",
                                                0.90: "90% — almost always"}.get(v, _pct(v)))
    if design != "F":
        where = (f"every time period of {st.session_state['wr_province']}" if one_prov else
                 {"A": "every time period in every province", "B": "every time period",
                  "E": "every time period", "C": "every province", "D": "every province"}[design])
        st.sidebar.selectbox(f"Must the rule be true in {where}, or is it enough in most of them?",
                             OPT["coverage"], index=OPT["coverage"].index(0.60), key="wr_coverage",
                             format_func=lambda v: {1.0: "Every one (100%)", 0.80: "Most of them (80%)",
                                                    0.60: "60% is okay"}.get(v, _pct(v)))
    st.sidebar.markdown("---")


# =============================================================================
# 2. PAGE
# =============================================================================
CSS = """
<style>
.wisrule-metric-grid{display:grid!important;grid-template-columns:repeat(4,1fr)!important;gap:16px!important;
  margin-bottom:20px!important;align-items:stretch!important}
@media (max-width:900px){.wisrule-metric-grid{grid-template-columns:repeat(2,1fr)!important}}
.wisrule-metric-box{background:rgba(20,24,34,.7);border:1px solid rgba(255,255,255,.08);border-radius:8px;
  padding:16px 18px;position:relative;overflow:hidden;min-height:110px;display:flex;flex-direction:column;
  justify-content:space-between}
.wisrule-metric-box::before{content:"";position:absolute;top:0;left:0;right:0;height:2.5px;
  background:linear-gradient(90deg,#00A6FB,#10B981)}
.wisrule-metric-title{font-size:11px;font-weight:600;text-transform:uppercase;letter-spacing:.8px;color:#8B95A7}
.wisrule-metric-value{font-size:26px;font-weight:700;color:#F8FAFC;line-height:1.1;margin:8px 0}
.wisrule-metric-sub{font-size:11.5px;color:#94A3B8;line-height:1.25}
.wisrule-banner{background:rgba(15,23,42,.65);border:1px solid rgba(56,189,248,.22);border-left:3px solid #00A6FB;
  border-radius:6px;padding:10px 16px;font-size:13px;color:#CBD5E1;margin-bottom:18px;display:flex;
  justify-content:space-between;align-items:center;flex-wrap:wrap;gap:10px}
.wisrule-banner b{color:#00A6FB}
.wisrule-chip{font-size:12px;color:#7DD3FC;background:rgba(0,166,251,.12);padding:3px 10px;border-radius:4px;
  border:1px solid rgba(0,166,251,.3)}
</style>
"""


def _card(title: str, value: str, sub: str) -> str:
    return (f'<div class="wisrule-metric-box"><div class="wisrule-metric-title">{title}</div>'
            f'<div class="wisrule-metric-value">{value}</div><div class="wisrule-metric-sub">{sub}</div></div>')


def render() -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    ss = st.session_state
    province = ss.get("wr_province", ALL)
    design = "A" if province != ALL else ss.get("wr_design", "A")
    context = None
    if design != "E":
        context = ss.get("wr_context", "none")
        context = None if context == "none" else context
    coverage = ss.get("wr_coverage", 0.60) if design != "F" else 0.60
    flagged = tuple(sorted(ss.get("wr_flagged", W.DEFAULT_FLAGGED["province"]))) if design == "E" else ()
    ua = ss.get("wr_ua", W.DEFAULT_UA) if design == "E" else W.DEFAULT_UA
    if design == "E" and not flagged:
        st.warning("Choose at least one special-case province in the sidebar.")
        return

    try:
        out = _run(_db_stamp(), ss.get("wr_year_group", 10), ss.get("wr_time", ALL), province, design, context,
                   ss.get("wr_support", 0.20), ss.get("wr_confidence", 0.75), coverage, flagged, ua)
    except (ValueError, FileNotFoundError) as e:
        st.error(str(e))
        return

    final, partial, log = out["final"], out["partial"], out["log"]
    y0, y1 = out["years"]
    tg = ss.get("wr_time", ALL)
    years_txt = f"All years ({y0}–{y1})" if tg == ALL else f"{tg} ({out['time_groups'][tg][0]}–{out['time_groups'][tg][1]})"
    where = out["province"] if province != ALL else "All provinces"
    grouping = (f"by time period within {where}" if province != ALL
                else f"{design}: {W.DESIGNS[design]['label']}")
    ctx_txt = (W.location_context_name("province") if design == "E" else (context or "none"))
    st.markdown(
        f'<div class="wisrule-banner"><div><b>Years:</b> {years_txt} &nbsp;|&nbsp; <b>Province:</b> {where}'
        f' &nbsp;|&nbsp; <b>Grouping:</b> {grouping} &nbsp;|&nbsp; <b>Context:</b> {ctx_txt}</div>'
        f'<div class="wisrule-chip">{out["algo"]}</div></div>', unsafe_allow_html=True)

    n_groups = len(out["evaluated"])
    skipped = sum(1 for s in log if str(s[3]).startswith("skipped"))
    pos = sum(r["type"] == "positive" for r in final)
    st.markdown(
        '<div class="wisrule-metric-grid">'
        + _card("Groups evaluated", f"{n_groups}", f"{skipped} skipped (fewer than {W.Config.MIN_ROWS_PER_SLICE} years)")
        + _card("Rules kept", f"{len(final)}", f"hold in ≥ {_pct(coverage)} of the groups")
        + _card("Positive / negative", f"{pos} / {len(final) - pos}", "‘then’ happens / ‘then’ does not happen")
        + _card("Near-miss rules", f"{len(partial)}",
                f"hold in {_pct(W.Config.PARTIAL_COVERAGE)}–{_pct(coverage)} of the groups"
                if coverage > W.Config.PARTIAL_COVERAGE else "none at this coverage")
        + '</div>', unsafe_allow_html=True)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    c1, c2, _ = st.columns([1, 1, 2])
    c1.download_button("Download rules (CSV)", out["rules_csv"], file_name=f"WisRule_{where}_{tg}_{stamp}_rules.csv",
                       mime="text/csv", key="wr_dl_csv", use_container_width=True)
    if out["report_docx"]:
        c2.download_button("Download Word report", out["report_docx"], file_name=f"WisRule_Report_{where}_{tg}_{stamp}.docx",
                           mime="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                           key="wr_dl_docx", use_container_width=True)
    else:
        c2.caption("Word report: install python-docx")

    t_rules, t_near, t_log, t_set, t_names = st.tabs([
        f"Rules kept ({len(final)})", f"Near-miss rules ({len(partial)})", "Groups", "Settings", "Variable names"])
    with t_rules:
        df = _rules_table(final)
        if df.empty:
            st.info("No rule holds in enough groups with these settings. Try a lower 'How common' or "
                    "'How reliable' value, or accept fewer groups.")
        else:
            for typ in ("Positive", "Negative"):
                part = df[df.Type == typ]
                if len(part):
                    st.markdown(f"**{typ} rules ({len(part)})**")
                    st.dataframe(part.drop(columns=["Type"]), use_container_width=True, hide_index=True,
                                 height=min(38 + 35 * len(part), 460), column_config=RULE_COLS)
    with t_near:
        df = _rules_table(partial)
        if df.empty:
            st.info("No near-miss rules.")
        else:
            st.dataframe(df, use_container_width=True, hide_index=True, height=440, column_config=RULE_COLS)
    with t_log:
        st.dataframe(pd.DataFrame([dict(**{"Time period": s[0], "Location": s[1], "Years": s[2], "Result": s[3]})
                                   for s in log]), use_container_width=True, hide_index=True, height=360)
    with t_set:
        sel = {k: v for k, v in out["selections"].items() if not k.startswith("_")}
        st.dataframe(pd.DataFrame([(k, str(v)) for k, v in sel.items()], columns=["Setting", "Value"]),
                     use_container_width=True, hide_index=True, height=520)
        st.caption("Engine settings line (same as the command line): " + out["settings"])
    with t_names:
        used = sorted({W.item_variable(i) for r in final + partial for i in r["ante"] + r["cons"]})
        rows = [(v, *W.Config.VARIABLE_INFO.get(v, ("", ""))) for v in (used or W.Config.VARIABLE_INFO)]
        st.dataframe(pd.DataFrame(rows, columns=["Variable", "Meaning", "Unit"]), use_container_width=True,
                     hide_index=True, height=440)
        st.caption("A rule such as 'A ⇒ B' means: in the years when A happens, B usually happens too. "
                   "'¬' means 'not'. ':change=High' = grew faster than usual; ':change=Low' = grew slower "
                   "than usual (or fell).")
