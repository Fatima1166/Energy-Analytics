"""
dashboards/what_if_analysis/page.py -- Professional Executive UI for WisRule Engine.

Implements Khan & Shaheen (2022), "WisRule: First cognitive algorithm of wise association rule mining".
Directly executes wise_final_v2.py:
  1. Clean, executive parameters selection
  2. High-performance multi-slice association rule mining on energy.db
  3. Interactive professional table presentation of discovered rules
  4. CSV dataset export placed cleanly at the bottom of the table
"""

from __future__ import annotations

import io
from collections import defaultdict
from datetime import datetime
from typing import Any, Dict, List

import numpy as np
import pandas as pd
import streamlit as st

import wise_final_v2 as wv2


# =============================================================================
# 1. SIDEBAR CONFIGURATION (Clean & Professional)
# =============================================================================
TIME_LABELS = {
    "all": "All Years (1999–2025)",
    "T1": "T1 Cohort (1999–2008)",
    "T2": "T2 Cohort (2009–2018)",
    "T3": "T3 Cohort (2019–2025)",
}

CONTEXT_LABELS = {
    "eco_gdp_growth_pct": "GDP Growth Rate (Numeric: Algorithm 2)",
    "re_share_hydro_pct": "Hydro Generation Share (Numeric: Algorithm 2)",
    "ov_savings_pct": "Energy Savings Rate (Numeric: Algorithm 2)",
    "ov_sustainability_class": "Sustainability Class (Categorical: Algorithm 1)",
    "none": "None (Standard Baseline Mining)",
}

LOCATION_LABELS = {
    "province": "Province Level Consumption",
    "sector": "Sector Level Consumption",
    "both": "National Multi-Level (Province & Sector)",
}


def sidebar() -> None:
    """Clean, executive sidebar controls without toy icons."""
    st.sidebar.markdown(
        '<div class="dsh-side-title">Mining Configuration</div>',
        unsafe_allow_html=True,
    )

    # 1. Time Selection
    st.sidebar.selectbox(
        "Time Dimension",
        ["all", "T1", "T2", "T3"],
        index=0,
        format_func=lambda x: TIME_LABELS.get(x, x),
        key="wisrule_time",
    )

    # 2. Context Selection
    st.sidebar.selectbox(
        "Context Dimension",
        ["eco_gdp_growth_pct", "re_share_hydro_pct", "ov_savings_pct", "ov_sustainability_class", "none"],
        index=0,
        format_func=lambda x: CONTEXT_LABELS.get(x, x),
        key="wisrule_context",
    )

    # 3. Location Selection
    st.sidebar.selectbox(
        "Spatial Dimension",
        ["province", "sector", "both"],
        index=0,
        format_func=lambda x: LOCATION_LABELS.get(x, x),
        key="wisrule_location",
    )

    st.sidebar.markdown("---")


# =============================================================================
# 2. CORE MINING ENGINE (Cached execution of wise_final_v2.py)
# =============================================================================
@st.cache_data(show_spinner="Mining multi-dimensional association rules...", ttl=3600)
def _run_engine(time_choice: str, context_choice: str, location_choice: str) -> Dict[str, Any]:
    """Executes the exact main() mining loop from wise_final_v2.py."""
    conn = wv2.connect()
    data = wv2.load_data(conn)
    conn.close()

    time_groups = wv2.make_time_groups(*data["years"])
    chosen_tg = time_choice
    tgs = list(time_groups) if chosen_tg == "all" else [chosen_tg]

    ctx_name = None if context_choice == "none" else context_choice
    algo_name = (
        "Algorithm 1 (Categorical Context: Utility Adjustment)"
        if ctx_name in wv2.Config.CATEGORICAL_CONTEXTS
        else "Algorithm 2 (Numeric Context: Support Adjustment)"
    )

    loc_modes = ["province", "sector"] if location_choice == "both" else [location_choice]

    results = {}
    for lm in loc_modes:
        trans, item_cols = wv2.build_transactions(data, lm, time_groups, exclude_var=ctx_name)
        log, rules, evaluated = wv2.run_wisrule(trans, item_cols, tgs, ctx_name)

        # Direct execution of wise_final_v2 intersect_rules
        final, partial = wv2.intersect_rules(rules, evaluated)

        # Rules catalog grouping (preserves all mined rules across slices for display)
        groups = defaultdict(list)
        for r in rules:
            groups[r["form"]].append(r)
        out = []
        for form, g in groups.items():
            cells = {(r["time_group"], r["location"]) for r in g}
            out.append(dict(
                form=form,
                type=g[0]["type"],
                ante=g[0]["ante"],
                cons=g[0]["cons"],
                neg_a=g[0]["neg_a"],
                neg_c=g[0]["neg_c"],
                represents=max(r["represents"] for r in g),
                aliases=" | ".join(sorted({a for r in g for a in r["aliases"].split(" | ") if a})),
                time_groups=sorted({r["time_group"] for r in g}),
                locations=sorted({r["location"] for r in g}),
                coverage=len(cells) / max(len(evaluated), 1),
                n_slices=len(cells),
                n_total=len(evaluated),
                support=float(np.mean([r["support"] for r in g])),
                confidence=float(np.mean([r["confidence"] for r in g])),
                interest=float(np.mean([r["interest"] for r in g])),
                upii=float(np.mean([r["upii"] for r in g])),
                utility=float(np.mean([r["utility"] for r in g])),
                context_cases=sorted({r["context_case"] for r in g}),
            ))
        out.sort(key=lambda x: (-x["coverage"], -x["upii"], -x["support"]))

        results[lm] = dict(
            log=log,
            evaluated=evaluated,
            final=final,
            partial=partial,
            all_rules=out,
            raw_rules=rules,
            n_trans=len(trans),
            n_items=len(item_cols),
            n_locs=trans.location.nunique(),
        )

    sel = {
        "Time Group": chosen_tg.upper(),
        "Context Variable": ctx_name or "none",
        "Algorithm Strategy": algo_name,
        "Spatial Dimensions": ", ".join([l.capitalize() for l in loc_modes]),
        "Min Support (ms)": f"{wv2.Config.MIN_SUPPORT:.2f}",
        "Min Confidence (mc)": f"{wv2.Config.MIN_CONFIDENCE:.2f}",
        "Min Interest (mi)": f"{wv2.Config.MIN_INTEREST:.2f}",
        "Min UPII (mu)": f"{wv2.Config.MIN_UPII:.2f}",
        "Min Item Utility": f"{wv2.Config.MIN_UTILITY:.2f}",
        "Max Itemset Size": str(wv2.Config.MAX_ITEMSET_SIZE),
        "Year Group Width": f"{wv2.Config.YEAR_GROUP_SIZE} years",
        "Required Slice Coverage": f"{wv2.Config.MIN_COVERAGE:.0%}",
        "Detrending Method": wv2.Config.DETREND.upper(),
        "Quantile Levels": f"{wv2.Config.N_LEVELS} levels",
        "Equivalent Collapse": "Active" if wv2.Config.COLLAPSE_EQUIVALENT_ITEMS else "Inactive",
    }

    # Direct execution of wise_final_v2 scenario builder
    scenario = wv2.make_scenario(chosen_tg, ctx_name or "none", algo_name.split(" (")[0])

    # Master 35-column dataset for CSV export
    rows = []
    sc = [scenario[k] for k in wv2.RULE_COLUMNS[21:]]
    for dim, res in results.items():
        for r in res["all_rules"]:
            kind = "final" if r["coverage"] >= wv2.Config.MIN_COVERAGE - wv2.EPS else (
                "partial" if r["coverage"] >= wv2.Config.PARTIAL_COVERAGE - wv2.EPS else "candidate"
            )
            rows.append([
                dim, kind, r["type"], r["form"],
                " | ".join(r["ante"]), " | ".join(r["cons"]),
                r["neg_a"], r["neg_c"],
                round(r["coverage"], 4), r["n_slices"], r["n_total"],
                round(r["support"], 4), round(r["confidence"], 4),
                round(r["interest"], 4), round(r["upii"], 4),
                round(r["utility"], 4), r["represents"], r["aliases"],
                " | ".join(r["time_groups"]), " | ".join(r["locations"]),
                " | ".join(r["context_cases"]),
            ] + sc)

    csv_df = pd.DataFrame(rows, columns=wv2.RULE_COLUMNS)

    return {
        "results": results,
        "sel": sel,
        "scenario": scenario,
        "csv_df": csv_df,
        "years": data["years"],
        "time_groups": time_groups,
        "loc_modes": loc_modes,
        "algo_name": algo_name,
    }


def _format_table(rules: List[Dict[str, Any]]) -> pd.DataFrame:
    """Format rule objects into a clean, professional dataframe."""
    if not rules:
        return pd.DataFrame()
    records = []
    for r in rules:
        records.append({
            "Rule Expression": r["form"],
            "Polarity": "Positive" if r["type"] == "positive" else "Negative",
            "Equivalents": int(r["represents"]),
            "Coverage": f"{r['n_slices']}/{r['n_total']} ({r['coverage']:.0%})",
            "Support": round(r["support"], 3),
            "Confidence": round(r["confidence"], 3),
            "Interest": round(r["interest"], 3),
            "UPII": round(r["upii"], 3),
            "Utility": round(r["utility"], 3),
            "Context Shift": "; ".join(r["context_cases"]) if r["context_cases"] else "Normal",
            "Aliases": r.get("aliases", ""),
        })
    return pd.DataFrame(records)


# =============================================================================
# 3. EXECUTIVE DASHBOARD RENDERER
# =============================================================================
def render() -> None:
    """Renders the clean, executive WisRule analytics interface."""
    # Custom CSS for crisp, modern typography and clean dark cards
    st.markdown(
        """
        <style>
        .wisrule-metric-grid {
            display: grid !important;
            grid-template-columns: repeat(4, 1fr) !important;
            gap: 16px !important;
            margin-bottom: 20px !important;
            align-items: stretch !important;
        }
        @media (max-width: 900px) {
            .wisrule-metric-grid {
                grid-template-columns: repeat(2, 1fr) !important;
            }
        }
        .wisrule-metric-box {
            background: rgba(20, 24, 34, 0.7);
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: 8px;
            padding: 16px 18px;
            position: relative;
            overflow: hidden;
            box-sizing: border-box !important;
            display: flex !important;
            flex-direction: column !important;
            justify-content: space-between !important;
            height: 100% !important;
            min-height: 114px !important;
        }
        .wisrule-metric-box::before {
            content: "";
            position: absolute;
            top: 0; left: 0; right: 0;
            height: 2.5px;
            background: linear-gradient(90deg, #00A6FB, #10B981);
        }
        .wisrule-metric-title {
            font-size: 11px;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.8px;
            color: #8B95A7;
            margin: 0;
            line-height: 1.2;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        .wisrule-metric-value {
            font-size: 26px;
            font-weight: 700;
            color: #F8FAFC;
            letter-spacing: -0.5px;
            line-height: 1.1;
            margin: 8px 0;
        }
        .wisrule-metric-sub {
            font-size: 11.5px;
            color: #64748B;
            margin: 0;
            line-height: 1.25;
            white-space: nowrap;
            overflow: hidden;
            text-overflow: ellipsis;
        }
        .wisrule-banner {
            background: rgba(15, 23, 42, 0.65);
            border: 1px solid rgba(56, 189, 248, 0.22);
            border-left: 3px solid #00A6FB;
            border-radius: 6px;
            padding: 10px 16px;
            font-size: 13px;
            color: #CBD5E1;
            margin-bottom: 18px;
            display: flex;
            justify-content: space-between;
            align-items: center;
            flex-wrap: wrap;
            gap: 10px;
        }
        .wisrule-subhead {
            font-size: 15px;
            font-weight: 700;
            color: #F1F5F9;
            letter-spacing: -0.2px;
            margin: 16px 0 10px 0;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )

    time_choice = st.session_state.get("wisrule_time", "all")
    context_choice = st.session_state.get("wisrule_context", "eco_gdp_growth_pct")
    location_choice = st.session_state.get("wisrule_location", "province")

    output = _run_engine(time_choice, context_choice, location_choice)
    results = output["results"]
    sel = output["sel"]
    csv_df = output["csv_df"]
    loc_modes = output["loc_modes"]
    time_groups = output["time_groups"]
    years = output["years"]
    algo_name = output["algo_name"]

    # Headline status banner
    time_str = ", ".join(f"{k} ({s}–{e})" for k, (s, e) in time_groups.items())
    st.markdown(
        f"""
        <div class="wisrule-banner">
            <div>
                <span style="color:#00A6FB; font-weight:700;">Active Cohort:</span> {TIME_LABELS.get(time_choice, time_choice)}
                &nbsp;|&nbsp; <span style="color:#00A6FB; font-weight:700;">Spatial:</span> {LOCATION_LABELS.get(location_choice, location_choice)}
                &nbsp;|&nbsp; <span style="color:#00A6FB; font-weight:700;">Database Span:</span> {years[0]}–{years[1]}
            </div>
            <div style="font-size: 12px; color: #7DD3FC; background: rgba(0, 166, 251, 0.12); padding: 3px 10px; border-radius: 4px; border: 1px solid rgba(0, 166, 251, 0.3);">
                {algo_name}
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Aggregate metric counts
    total_eval = sum(len(r["evaluated"]) for r in results.values())
    total_skipped = sum(sum(1 for s in r["log"] if str(s[3]).startswith("skipped")) for r in results.values())
    total_raw = sum(len(r["raw_rules"]) for r in results.values())
    total_mined = sum(len(r["all_rules"]) for r in results.values())
    total_strict = sum(len(r["final"]) for r in results.values())
    total_partial = sum(len(r["partial"]) for r in results.values())

    # Executive KPI Metric Cards (Single unified CSS Grid for 100% equal bottom alignment)
    st.markdown(
        f"""
        <div class="wisrule-metric-grid">
            <div class="wisrule-metric-box">
                <div class="wisrule-metric-title">Slices Evaluated</div>
                <div class="wisrule-metric-value">{total_eval}</div>
                <div class="wisrule-metric-sub">{total_skipped} cohort slices skipped</div>
            </div>
            <div class="wisrule-metric-box">
                <div class="wisrule-metric-title">Slice Candidate Rules</div>
                <div class="wisrule-metric-value">{total_raw:,}</div>
                <div class="wisrule-metric-sub">Pre-intersection pool</div>
            </div>
            <div class="wisrule-metric-box">
                <div class="wisrule-metric-title">Distinct Wise Rules</div>
                <div class="wisrule-metric-value">{total_mined:,}</div>
                <div class="wisrule-metric-sub">Multi-slice aggregated pool</div>
            </div>
            <div class="wisrule-metric-box">
                <div class="wisrule-metric-title">Strict Invariant (100%)</div>
                <div class="wisrule-metric-value">{total_strict}</div>
                <div class="wisrule-metric-sub">{total_partial} partial rules (≥60%)</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # Prepare CSV dataset buffer
    csv_buf = io.StringIO()
    csv_df.to_csv(csv_buf, index=False, encoding="utf-8-sig")
    csv_data = csv_buf.getvalue()

    # Section heading
    st.markdown(
        '<div class="wisrule-subhead">Association Rules Catalog</div>',
        unsafe_allow_html=True,
    )

    # Clean, professional navigation tabs (Methodology Reference removed)
    tab_catalog, tab_strict, tab_partial, tab_log, tab_params = st.tabs([
        f"Rules Catalog ({total_mined:,})",
        f"Strict Invariant ({total_strict})",
        f"Partial Coverage ({total_partial})",
        "Slice Execution Log",
        "System Parameters",
    ])

    # ---- TAB 1: RULES CATALOG (Complete ranked rules table) ----
    with tab_catalog:
        for dim in loc_modes:
            res = results[dim]
            all_df = _format_table(res["all_rules"])
            if len(loc_modes) > 1:
                st.markdown(f"**Dimension: {dim.capitalize()}**")

            if not all_df.empty:
                st.dataframe(
                    all_df.drop(columns=["Aliases"], errors="ignore"),
                    use_container_width=True,
                    height=460,
                    column_config={
                        "Rule Expression": st.column_config.TextColumn("Rule Expression (Antecedent ⇒ Consequent)", width="large"),
                        "Polarity": st.column_config.TextColumn("Polarity", width="small"),
                        "Equivalents": st.column_config.NumberColumn("Equivalents", format="%d", help="Number of equivalent rules represented"),
                        "Coverage": st.column_config.TextColumn("Slice Coverage", width="small"),
                        "Support": st.column_config.NumberColumn("Support (ms)", format="%.3f"),
                        "Confidence": st.column_config.NumberColumn("Confidence (mc)", format="%.3f"),
                        "Interest": st.column_config.NumberColumn("Interest (mi)", format="%.3f"),
                        "UPII": st.column_config.NumberColumn("UPII (mu)", format="%.3f"),
                        "Utility": st.column_config.NumberColumn("Utility", format="%.3f"),
                        "Context Shift": st.column_config.TextColumn("Context Adjustment", width="medium"),
                    },
                )
            else:
                st.info("No association rules found under the active threshold configuration.")

        # CSV Download Button located at the bottom of the table
        st.write("")
        st.download_button(
            label=f"Export Dataset ({len(csv_df):,} Rules CSV)",
            data=csv_data,
            file_name=f"WisRule_{location_choice}_{time_choice}_{datetime.now():%Y%m%d_%H%M%S}.csv",
            mime="text/csv",
            key="dl_btn_catalog",
        )

    # ---- TAB 2: STRICT INTERSECTION (100% of slices) ----
    with tab_strict:
        for dim in loc_modes:
            res = results[dim]
            fin_df = _format_table(res["final"])
            if len(loc_modes) > 1:
                st.markdown(f"**Dimension: {dim.capitalize()}**")

            if not fin_df.empty:
                st.dataframe(
                    fin_df.drop(columns=["Aliases"], errors="ignore"),
                    use_container_width=True,
                    height=380,
                    column_config={
                        "Rule Expression": st.column_config.TextColumn("Rule Expression", width="large"),
                        "Polarity": st.column_config.TextColumn("Polarity", width="small"),
                        "Equivalents": st.column_config.NumberColumn("Equivalents", format="%d"),
                        "Coverage": st.column_config.TextColumn("Coverage", width="small"),
                        "Support": st.column_config.NumberColumn("Support", format="%.3f"),
                        "Confidence": st.column_config.NumberColumn("Confidence", format="%.3f"),
                        "Interest": st.column_config.NumberColumn("Interest", format="%.3f"),
                        "UPII": st.column_config.NumberColumn("UPII", format="%.3f"),
                        "Utility": st.column_config.NumberColumn("Utility", format="%.3f"),
                    },
                )
                st.write("")
                st.download_button(
                    label=f"Export Strict Rules ({len(fin_df):,} Rules CSV)",
                    data=csv_data,
                    file_name=f"WisRule_Strict_{location_choice}_{time_choice}_{datetime.now():%Y%m%d_%H%M%S}.csv",
                    mime="text/csv",
                    key="dl_btn_strict",
                )
            else:
                st.info(
                    "No rule satisfied the invariant simultaneously in 100% of all evaluated slices. "
                    "Review the Rules Catalog tab for strong rules valid across majority slices."
                )

    # ---- TAB 3: PARTIAL COVERAGE (≥60% of slices) ----
    with tab_partial:
        for dim in loc_modes:
            res = results[dim]
            par_df = _format_table(res["partial"])
            if len(loc_modes) > 1:
                st.markdown(f"**Dimension: {dim.capitalize()}**")

            if not par_df.empty:
                st.dataframe(
                    par_df.drop(columns=["Aliases"], errors="ignore"),
                    use_container_width=True,
                    height=380,
                    column_config={
                        "Rule Expression": st.column_config.TextColumn("Rule Expression", width="large"),
                        "Polarity": st.column_config.TextColumn("Polarity", width="small"),
                        "Equivalents": st.column_config.NumberColumn("Equivalents", format="%d"),
                        "Coverage": st.column_config.TextColumn("Coverage", width="small"),
                        "Support": st.column_config.NumberColumn("Support", format="%.3f"),
                        "Confidence": st.column_config.NumberColumn("Confidence", format="%.3f"),
                        "Interest": st.column_config.NumberColumn("Interest", format="%.3f"),
                        "UPII": st.column_config.NumberColumn("UPII", format="%.3f"),
                        "Utility": st.column_config.NumberColumn("Utility", format="%.3f"),
                    },
                )
                st.write("")
                st.download_button(
                    label=f"Export Partial Rules ({len(par_df):,} Rules CSV)",
                    data=csv_data,
                    file_name=f"WisRule_Partial_{location_choice}_{time_choice}_{datetime.now():%Y%m%d_%H%M%S}.csv",
                    mime="text/csv",
                    key="dl_btn_partial",
                )
            else:
                st.info(f"No rules in the partial coverage interval ({wv2.Config.PARTIAL_COVERAGE:.0%} to 100%).")

    # ---- TAB 4: SLICE EXECUTION LOG ----
    with tab_log:
        for dim in loc_modes:
            res = results[dim]
            log_entries = []
            for s in res["log"]:
                log_entries.append({
                    "Spatial Level": dim.capitalize(),
                    "Time Group": s[0],
                    "Location Unit": s[1],
                    "Transaction Count": s[2],
                    "Execution Outcome": s[3],
                })
            st.dataframe(pd.DataFrame(log_entries), use_container_width=True, height=360)

    # ---- TAB 5: SYSTEM PARAMETERS ----
    with tab_params:
        p_df = pd.DataFrame(list(sel.items()), columns=["Configuration Attribute", "Active Value"])
        st.dataframe(p_df, use_container_width=True, height=440, hide_index=True)
