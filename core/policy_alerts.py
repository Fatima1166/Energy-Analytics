"""Automated Policy Alerts & Threshold Watchlist engine."""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import numpy as np
import pandas as pd

from core.bottleneck_metrics import build_annual_series
from core.targets import load_targets, severity, signed_gap, target_for


def _latest_valid(df: pd.DataFrame, col: str) -> Tuple[Optional[int], Optional[float]]:
    """Return (calendar_year, value) for the latest finite row of `col`."""
    if df is None or df.empty or col not in df.columns or "calendar_year" not in df.columns:
        return None, None
    sub = df[["calendar_year", col]].copy()
    sub["calendar_year"] = pd.to_numeric(sub["calendar_year"], errors="coerce")
    sub[col] = pd.to_numeric(sub[col], errors="coerce")
    sub = sub.dropna(subset=["calendar_year", col]).sort_values("calendar_year")
    if sub.empty:
        return None, None
    row = sub.iloc[-1]
    return int(row["calendar_year"]), float(row[col])


def _zone_from_severity(sev_key: str) -> str:
    if sev_key in ("critical", "severe"):
        return "red"
    if sev_key in ("watch", "offtrack"):
        return "amber"
    return "green"


def _make_benchmark_alert(
    *,
    key: str,
    title: str,
    year: int,
    actual: float,
    bench: Dict[str, Any],
    nav_key: str,
    detail: str,
) -> Dict[str, Any]:
    target = float(bench.get("target", 0.0))
    direction = str(bench.get("direction", "lower"))
    gap = signed_gap(actual, target, direction)
    sev = severity(gap, unit=str(bench.get("unit", "%")))
    zone = _zone_from_severity(sev["key"])
    dir_txt = "max" if direction == "lower" else "min"
    return {
        "key": key,
        "title": title,
        "year": year,
        "actual": round(actual, 2),
        "target": round(target, 2),
        "unit": str(bench.get("unit", "%")),
        "direction": direction,
        "gap": round(gap, 2),
        "severity": sev["label"],
        "severity_key": sev["key"],
        "severity_score": float(sev["score"]),
        "zone": zone,
        "color": sev["color"],
        "bg": sev["bg"],
        "source": str(bench.get("source", "")),
        "nav_key": nav_key,
        "summary": (
            f"{actual:.1f}% vs {dir_txt} {target:.1f}% "
            f"({gap:+.1f}pp) — {detail}"
        ),
    }


def _evaluate_supply_gap_alert(overview_df: pd.DataFrame) -> Optional[Dict[str, Any]]:
    """Flag whether the primary supply minus final consumption gap is widening."""
    if overview_df is None or overview_df.empty:
        return None
    df = overview_df.copy()
    df["calendar_year"] = pd.to_numeric(df.get("calendar_year"), errors="coerce")
    df["supply"] = pd.to_numeric(df.get("total_primary_supply_toe"), errors="coerce")
    df["cons"] = pd.to_numeric(df.get("total_final_consumption_toe"), errors="coerce")
    df = df.dropna(subset=["calendar_year", "supply", "cons"]).sort_values("calendar_year")
    if len(df) < 2:
        return None

    df["gap_toe"] = df["supply"] - df["cons"]
    df["gap_pct"] = np.where(df["supply"] > 0, df["gap_toe"] / df["supply"] * 100.0, np.nan)
    latest = df.iloc[-1]
    latest_yr = int(latest["calendar_year"])
    latest_gap_pct = float(latest["gap_pct"])
    latest_gap_toe = float(latest["gap_toe"])

    # Compare against ~3-year trailing window (or earliest available within 5 years)
    prior_df = df[df["calendar_year"] <= latest_yr - 3]
    if prior_df.empty:
        prior_df = df.iloc[:-1]
    prior = prior_df.iloc[-1]
    prior_yr = int(prior["calendar_year"])
    prior_gap_toe = float(prior["gap_toe"])
    prior_gap_pct = float(prior["gap_pct"])

    delta_pct_pts = latest_gap_pct - prior_gap_pct
    rel_change = ((latest_gap_toe - prior_gap_toe) / abs(prior_gap_toe) * 100.0) if prior_gap_toe else 0.0

    # Classify widening (> +1.5pp or > +10% expansion) vs stable/improving
    if delta_pct_pts >= 2.0 or rel_change >= 12.0:
        zone, label, color, bg, score = (
            "red", "Critical widening", "#EF4444", "rgba(239,68,68,0.12)", 4.2,
        )
    elif delta_pct_pts > 0.3 or rel_change > 3.0:
        zone, label, color, bg, score = (
            "amber", "Gap widening", "#F59E0B", "rgba(245,158,11,0.12)", 2.5,
        )
    else:
        zone, label, color, bg, score = (
            "green", "Contained", "#34D399", "rgba(52,211,153,0.12)", 1.0,
        )

    return {
        "key": "supply_gap_trend",
        "title": "Supply-Consumption Gap",
        "year": latest_yr,
        "actual": round(latest_gap_pct, 2),
        "target": round(prior_gap_pct, 2),
        "unit": "%",
        "direction": "lower",
        "gap": round(-delta_pct_pts, 2),
        "severity": label,
        "severity_key": "supply_gap",
        "severity_score": score,
        "zone": zone,
        "color": color,
        "bg": bg,
        "source": f"Energy Balance ({prior_yr}->{latest_yr})",
        "nav_key": "q3",
        "summary": (
            f"{latest_gap_pct:.1f}% of supply lost in gap ({delta_pct_pts:+.1f}pp vs {prior_yr})"
        ),
    }


def evaluate_policy_alerts(
    overview_df: pd.DataFrame,
    primary_df: pd.DataFrame,
    re_df: pd.DataFrame,
    gas_df: pd.DataFrame,
    gen_df: Optional[pd.DataFrame] = None,
    targets: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Evaluate all threshold watchlist checks and return sorted alerts + counts."""
    tmap = targets if targets is not None else load_targets()
    max_yr = 2025
    for frm in (overview_df, primary_df, re_df, gas_df, gen_df):
        if frm is not None and not frm.empty and "calendar_year" in frm.columns:
            yrs = pd.to_numeric(frm["calendar_year"], errors="coerce").dropna()
            if not yrs.empty:
                max_yr = max(max_yr, int(yrs.max()))

    series = build_annual_series(
        overview_df=overview_df,
        primary_df=primary_df,
        re_df=re_df,
        gas_df=gas_df,
        project_end=max_yr,
    )
    if not series.empty and "supply_toe" in series.columns and "td_losses_toe" in series.columns:
        sup = pd.to_numeric(series["supply_toe"], errors="coerce")
        td = pd.to_numeric(series["td_losses_toe"], errors="coerce")
        series["td_losses_pct"] = np.where(sup > 0, td / sup * 100.0, np.nan)

    alerts: List[Dict[str, Any]] = []

    checks = [
        ("td_losses_pct", "td_losses_pct", "T&D Losses % of Supply", "q6", "Grid wires loss above benchmark"),
        ("losses_pct", "losses_pct", "Total Energy Losses %", "q3", "Transformation & T&D losses"),
        ("gas_self_suff_pct", "gas_self_suff_pct", "Gas Self-Sufficiency %", "q9", "Domestic gas vs consumption"),
        ("import_pct", "import_pct", "Import Dependence %", "q3", "Imported LNG & power exposure"),
        ("re_share_pct", "re_share_pct", "Renewable Share %", "q2", "Progress toward 30% ARE policy"),
    ]

    for col, target_metric, title, nav_key, detail in checks:
        yr, val = _latest_valid(series, col)
        if yr is None or val is None:
            continue
        bench = target_for(tmap, target_metric)
        alerts.append(_make_benchmark_alert(
            key=target_metric,
            title=title,
            year=yr,
            actual=val,
            bench=bench,
            nav_key=nav_key,
            detail=detail,
        ))

    # Capacity Utilisation % from fact_elec_generation
    if gen_df is not None and not gen_df.empty:
        gdf = gen_df.copy()
        gdf["calendar_year"] = pd.to_numeric(gdf.get("calendar_year"), errors="coerce")
        gdf["gen"] = pd.to_numeric(gdf.get("generation_gwh"), errors="coerce")
        gdf["cap"] = pd.to_numeric(gdf.get("installed_capacity_mw"), errors="coerce")
        gdf["capacity_util_pct"] = np.where(
            gdf["cap"] > 0, gdf["gen"] / (gdf["cap"] * 8.76) * 100.0, np.nan
        )
        yr_u, val_u = _latest_valid(gdf, "capacity_util_pct")
        if yr_u is not None and val_u is not None:
            alerts.append(_make_benchmark_alert(
                key="capacity_util_pct",
                title="Power Capacity Utilisation %",
                year=yr_u,
                actual=val_u,
                bench=target_for(tmap, "capacity_util_pct"),
                nav_key="q9",
                detail="Fleet generation vs installed potential",
            ))

    gap_alert = _evaluate_supply_gap_alert(overview_df)
    if gap_alert is not None:
        alerts.append(gap_alert)

    # Sort worst-first: Red -> Amber -> Green, then highest severity_score
    zone_rank = {"red": 0, "amber": 1, "green": 2}
    alerts.sort(key=lambda a: (zone_rank.get(a["zone"], 3), -a["severity_score"], a["title"]))

    red = [a for a in alerts if a["zone"] == "red"]
    amber = [a for a in alerts if a["zone"] == "amber"]
    green = [a for a in alerts if a["zone"] == "green"]

    return {
        "alerts": alerts,
        "red_count": len(red),
        "amber_count": len(amber),
        "green_count": len(green),
        "breached": red + amber,
    }
