"""Forecasted Energy Demand dashboard (Question 4)."""

from __future__ import annotations

import math

import pandas as pd
import streamlit as st

from config.database import run_query
from core.components import conclusion_card, section_title
from core.demand_forecast import (
    DEFAULT_BASE_GDP_GROWTH,
    DEFAULT_CALIB_START,
    DEFAULT_SCENARIO_SPREAD,
    SCENARIO_COLORS,
    SCENARIO_ORDER,
    build_dashboard_data,
)
from core.queries import (
    Q_ECONOMIC,
    Q_ELEC_PROVINCE_CONSUMPTION,
    Q_ELEC_SECTOR_CONSUMPTION,
    Q_FINAL_ENERGY_BY_SOURCE,
    Q_RENEWABLE_ENERGY,
)
from core.unit_slicer import get_units
from core.units import display_factor, fmt, normalise
from core.reporting import record_chart, record_filters, record_kpi, record_table, scale_frame
from core.timeline import bind_horizon_slider, history_end, projection_year
from core.year_filter import get_year_filter, filter_predicted_df

from .charts import (
    visual1_history_trends,
    visual2_scenario_fans,
    visual3_sector_mix,
    visual4_reliability,
    visual5_province_trends,
)

VIEW_START = 2000
HISTORY_SERIES_FOR_CHARTS = ["total_final", "electricity_final", "gas_final"]
FILTERS_KEY = "q4_filters"

_CHART_CONFIG = {"displayModeBar": False}


# Sidebar controls

def _recent_gdp_growth(econ_df: pd.DataFrame) -> float:
    """Median real GDP growth of the last ten reported years, as a %."""
    try:
        series = (pd.to_numeric(econ_df["gdp_growth_pct"], errors="coerce")
                  .dropna().tail(10))
        if not series.empty:
            value = float(series.median())
            if math.isfinite(value):
                return float(min(max(round(value, 1), 1.0), 8.0))
    except Exception:
        pass
    return DEFAULT_BASE_GDP_GROWTH


def sidebar() -> None:
    """Called by app.py before the global unit slicer."""
    st.sidebar.markdown('<div class="dsh-side-title">Forecast</div>',
                        unsafe_allow_html=True)

    scenarios = st.sidebar.multiselect(
        "Scenarios to show", SCENARIO_ORDER, default=SCENARIO_ORDER,
        key="q4_scenarios",
        help=("Which paths to draw: a slow-growing economy, the planned one, "
              "or a fast-growing one."),
    )
    if not scenarios:
        scenarios = ["Base"]

    horizon = bind_horizon_slider(
        "Forecast up to", "q4_horizon",
        help="The last year the model looks ahead to. It moves forward when a new year is saved.",
    )

    st.session_state[FILTERS_KEY] = {
        "scenarios": list(scenarios),
        "horizon": int(horizon),
    }
    st.sidebar.divider()


# UI helpers

# The shared card sheet in core/styles.py pins every .kpi-balance card to a fixed
_CARD_CSS = """
<style>
  .kpi-balance.q4-kpi {
      height: auto !important;
      min-height: 0 !important;
      max-height: none !important;
      justify-content: flex-start !important;
      padding: 13px 14px 12px !important;
  }
  .kpi-balance.q4-kpi .kpi-balance-details { margin-top: 0 !important; }
</style>
"""


def _kpi_card(code: str, title: str, value: str, unit: str, rows: list,
              accent: str = "#00A6FB", icon_name: str = "demand",
              badge: str = "", badge_colour: str = "#00A6FB") -> str:
    """Compact KPI card: one big number, a unit, and up to three detail rows."""
    from core.icons import icon

    detail = "".join(
        f'<div style="display:flex;justify-content:space-between;gap:8px;'
        f'font-size:10.5px;color:#94A3B8;padding:2px 0;">'
        f'<span>{label}</span><span style="color:{colour};font-weight:700;">{text}</span>'
        f'</div>'
        for label, text, colour in rows
    )
    badge_html = (f'<span style="background:{badge_colour}22;color:{badge_colour};'
                  f'font-size:9px;font-weight:700;padding:2px 8px;border-radius:20px;'
                  f'border:1px solid {badge_colour}55;white-space:nowrap;">{badge}</span>'
                  if badge else "")
    return f"""
<div class="kpi-balance q4-kpi" style="border: 1px solid {accent}44;">
  <div style="position:absolute;top:0;left:0;right:0;height:2.5px;
              background:linear-gradient(90deg,{accent}00,{accent},{accent}00);"></div>
  <div style="display:flex;justify-content:space-between;align-items:flex-start;margin-bottom:8px;">
    <div style="display:flex;align-items:center;gap:8px;">
      <div style="width:30px;height:30px;background:{accent}22;border:1px solid {accent}44;
                  border-radius:8px;display:flex;align-items:center;justify-content:center;
                  color:{accent};font-size:12px;">{icon(icon_name)}</div>
      <div style="color:#94A3B8;font-size:9.5px;font-weight:700;text-transform:uppercase;
                  letter-spacing:0.7px;">{code}</div>
    </div>
    {badge_html}
  </div>
  <div style="color:#E2E8F0;font-size:11px;font-weight:600;line-height:1.3;
              margin-bottom:6px;min-height:28px;">{title}</div>
  <div style="display:flex;align-items:baseline;gap:6px;margin-bottom:8px;">
    <span style="color:{accent};font-size:23px;font-weight:800;line-height:1;
                 font-family:'JetBrains Mono','Courier New',monospace;">{value}</span>
    <span style="color:#64748B;font-size:10px;font-weight:600;">{unit}</span>
  </div>
  <div class="kpi-balance-details">{detail}</div>
</div>
"""


def _num(value, default: float = 0.0) -> float:
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return default if not math.isfinite(out) else out


def _pct_change(first: float, last: float) -> float:
    if not math.isfinite(first) or not math.isfinite(last) or first == 0:
        return float("nan")
    return (last / first - 1.0) * 100.0


# Main Dashboard Render

def render() -> None:
    units = get_units()
    filters = st.session_state.get(FILTERS_KEY) or {}
    scenarios = filters.get("scenarios") or ["Base"]
    horizon = int(filters.get("horizon", projection_year()))
    base_scenario = "Base" if "Base" in scenarios else scenarios[0]

    start_year, _ = get_year_filter()
    view_start = max(2000, start_year)

    energy_unit = normalise(units.get("energy", "TOE"))
    elec_unit = normalise(units.get("electricity", "GWh"))
    e_factor = display_factor("energy", energy_unit)
    g_factor = display_factor("electricity", elec_unit)

    # Fetch data.
    try:
        econ_df = filter_predicted_df(run_query(Q_ECONOMIC))
        data = build_dashboard_data(
            fuel_df=filter_predicted_df(run_query(Q_FINAL_ENERGY_BY_SOURCE)),
            re_df=filter_predicted_df(run_query(Q_RENEWABLE_ENERGY)),
            econ_df=econ_df,
            primary_df=pd.DataFrame(),
            gen_df=pd.DataFrame(),
            gas_df=pd.DataFrame(),
            sector_df=filter_predicted_df(run_query(Q_ELEC_SECTOR_CONSUMPTION)),
            province_df=filter_predicted_df(run_query(Q_ELEC_PROVINCE_CONSUMPTION)),
            scenarios=scenarios,
            calib_start=DEFAULT_CALIB_START,
            horizon=horizon,
            base_gdp_growth=_recent_gdp_growth(econ_df),
            spread=DEFAULT_SCENARIO_SPREAD,
            model_choice="Driver",
        )
    except Exception as exc:
        st.error(f"Could not load demand data: {exc}")
        st.stop()

    hist = data["history"]
    hist_end = history_end()
    kpis = data["kpis"]
    breaks = data.get("breaks", {})
    total_break = breaks.get("total_final")

    # KPI cards -- the three numbers the question asks for plus provincial leader
    total = kpis.get("total_final", {})
    grid = kpis.get("elec_grid", {})
    cagr = kpis.get("demand_cagr", {})

    total_now = _num(total.get("value")) * e_factor
    total_horizon = _num(total.get("horizon_value")) * e_factor
    total_change = _pct_change(total_now, total_horizon)
    grid_now = _num(grid.get("value")) * g_factor
    grid_horizon = _num(grid.get("horizon_value")) * g_factor
    grid_change = _pct_change(grid_now, grid_horizon)

    prov_data = data.get("provinces", {})
    prov_hist = prov_data.get("history")
    prov_proj = prov_data.get("projection")
    prov_base_year = prov_data.get("base_year", history_end())
    top_prov_name = "Punjab"
    top_prov_val = 0.0
    top_prov_horizon = 0.0
    top_prov_share = 0.0

    if prov_hist is not None and not prov_hist.empty and prov_base_year is not None:
        sub_base = prov_hist[prov_hist["calendar_year"] == prov_base_year]
        if not sub_base.empty:
            top_row = sub_base.sort_values("value", ascending=False).iloc[0]
            top_prov_name = str(top_row["key"])
            top_prov_val = _num(top_row["value"]) * g_factor
            top_prov_share = _num(top_row.get("share", 0.0)) * 100.0

    if prov_proj is not None and not prov_proj.empty:
        sub_fut = prov_proj[(prov_proj["key"] == top_prov_name)
                            & (prov_proj["scenario"] == base_scenario)
                            & (prov_proj["calendar_year"] == int(horizon))]
        if not sub_fut.empty:
            top_prov_horizon = _num(sub_fut.iloc[0]["value"]) * g_factor

    cards = [
        _kpi_card(
            "K1", f"Total energy demand, {total.get('year', hist_end)}",
            fmt(total_now), energy_unit,
            [(f"By {horizon}", fmt(total_horizon), "#E2E8F0"),
             ("Change", f"{total_change:+.1f}%", "#10B981" if total_change >= 0 else "#EF4444"),
             ("Scenario", base_scenario, SCENARIO_COLORS.get(base_scenario, "#00A6FB"))],
            accent="#00A6FB", icon_name="primary_energy",
            badge=f"{base_scenario} case to {horizon}", badge_colour="#00A6FB",
        ),
        _kpi_card(
            "K2", f"Electricity demand, {grid.get('year', hist_end)}",
            fmt(grid_now), elec_unit,
            [(f"By {horizon}", fmt(grid_horizon), "#E2E8F0"),
             ("Change", f"{grid_change:+.1f}%", "#10B981" if grid_change >= 0 else "#EF4444"),
             ("Scenario", base_scenario, SCENARIO_COLORS.get(base_scenario, "#00A6FB"))],
            accent="#10B981", icon_name="generation",
            badge=f"grows {_num(grid.get('growth_pct')):+.1f}% a year",
            badge_colour="#10B981",
        ),
        _kpi_card(
            "K3", "How fast demand grows",
            f"{_num(cagr.get('forecast_cagr_pct')):+.2f}", "% a year",
            [("Seen in the data", f"{_num(cagr.get('observed_cagr_pct')):+.2f}% a year", "#94A3B8"),
             ("Fitted on", f"{int(_num(cagr.get('calib_start')))}–{int(_num(cagr.get('calib_end')))}", "#94A3B8"),
             ("Years ahead", f"{_num(cagr.get('forecast_years')):.0f}", "#E2E8F0")],
            accent="#A78BFA", icon_name="scenario",
            badge=f"to {horizon}", badge_colour="#A78BFA",
        ),
        _kpi_card(
            "K4", f"Top province demand ({top_prov_name}), {prov_base_year}",
            fmt(top_prov_val), elec_unit,
            [(f"By {horizon}", fmt(top_prov_horizon), "#E2E8F0"),
             ("National share", f"{top_prov_share:.1f}%", "#10B981"),
             ("Scenario", base_scenario, SCENARIO_COLORS.get(base_scenario, "#00A6FB"))],
            accent="#F59E0B", icon_name="demand",
            badge=f"{top_prov_name} leading to {horizon}", badge_colour="#F59E0B",
        ),
    ]

    st.markdown(_CARD_CSS, unsafe_allow_html=True)
    for column, card in zip(st.columns(4), cards):
        column.markdown(card, unsafe_allow_html=True)

    st.markdown("<div style='height:16px;'></div>", unsafe_allow_html=True)

    # Visual 1: what demand has actually done
    st.markdown(
        section_title("Visual 1 – Demand so far", "chart",
                      badge=f"{view_start}–{hist_end} · {energy_unit}"),
        unsafe_allow_html=True)
    st.caption(f"How much energy the country has used each year — all energy, electricity and gas — and how each one has grown since {view_start}.")
    fig1 = visual1_history_trends(hist, HISTORY_SERIES_FOR_CHARTS, (view_start, hist_end),
                                  unit_energy=energy_unit, break_year=total_break,
                                  factor=e_factor)
    record_chart("Historical Demand Trends", fig1, f"All energy, electricity and gas demand ({view_start}-{hist_end}, {energy_unit})")
    st.plotly_chart(fig1, use_container_width=True, config=_CHART_CONFIG)

    # Visual 2: the forecast itself
    st.markdown(
        section_title(f"Visual 2 – Three ways demand can go", "scenario",
                      badge=f"{hist_end + 1}–{horizon} · {', '.join(scenarios)}"),
        unsafe_allow_html=True)
    st.caption(f"Where demand has been, and the three paths it can take to {horizon}: a slow-growing economy, the planned one, and a fast-growing one. Dashed lines are the model's guess, not a measurement.")
    fig2 = visual2_scenario_fans(data["bands"], hist, HISTORY_SERIES_FOR_CHARTS,
                                 scenarios, unit_energy=energy_unit, factor=e_factor,
                                 break_year=hist_end)
    record_chart(f"Demand Forecast Scenarios to {horizon}", fig2, f"Low / Base / High demand trajectories ({energy_unit})")
    st.plotly_chart(fig2, use_container_width=True, config=_CHART_CONFIG)

    # Visuals 3 and 4: who uses it, and how far to trust the guess
    tests = data["backtest"]
    metrics = tests.get("metrics")
    train_end = int(tests.get("train_end", hist_end - 4))

    use_col, trust_col = st.columns(2)
    with use_col:
        st.markdown(
            section_title("Visual 3 – Who uses the electricity", "demand",
                          badge=f"{elec_unit} · {base_scenario} to {horizon}"),
            unsafe_allow_html=True)
        st.caption(f"Electricity used by each sector in the last measured year, and what the same sectors use in {horizon}.")
        fig3 = visual3_sector_mix(data["sectors"], horizon, unit_elec=elec_unit,
                                  factor=g_factor, scenario=base_scenario)
        record_chart("Electricity Demand by Sector", fig3, f"Latest vs {horizon} ({elec_unit})")
        st.plotly_chart(fig3, use_container_width=True, config=_CHART_CONFIG)

    with trust_col:
        st.markdown(
            section_title("Visual 4 – How far to trust the forecast", "intensity",
                          badge=f"tested on {train_end + 1}–{hist_end}"),
            unsafe_allow_html=True)
        st.caption("The models were asked to predict the last four years without having seen them. Each bar is how far off that guess was on average — a shorter bar is a better forecast.")
        fig4 = visual4_reliability(metrics, train_end, hist_end)
        record_chart("Demand Forecast Backtest Reliability", fig4, f"Hold-out error tested on {train_end + 1}-{hist_end}")
        st.plotly_chart(fig4, use_container_width=True, config=_CHART_CONFIG)

    # Visual 5: Provincial electricity demand trajectory
    st.markdown(
        section_title("Visual 5 – Provincial demand trajectory", "chart",
                      badge=f"{view_start}–{horizon} · {elec_unit}"),
        unsafe_allow_html=True)
    st.caption(f"Historical electricity consumption per province and projected growth paths to {horizon}. Solid lines are measured; dashed lines are forecasts.")
    fig5 = visual5_province_trends(data["provinces"], horizon, (view_start, hist_end),
                                   unit_elec=elec_unit, factor=g_factor, scenario=base_scenario)
    record_chart("Provincial Electricity Demand Trajectory", fig5, f"{view_start}-{horizon} ({elec_unit})")
    st.plotly_chart(fig5, use_container_width=True, config=_CHART_CONFIG)

    # Bottom line
    line1 = (f"In the {base_scenario} case, total energy demand grows "
             f"{total_change:+.1f}% to {fmt(total_horizon)} {energy_unit} by "
             f"{horizon}.")
    line2 = (f"Electricity demand moves {grid_change:+.1f}% to "
             f"{fmt(grid_horizon)} {elec_unit} — new plants should be planned "
             "around that bigger number.")
    line3 = (f"At the provincial level, {top_prov_name} accounts for {top_prov_share:.1f}% of national demand, "
             f"projected to consume {fmt(top_prov_horizon)} {elec_unit} by {horizon}.")
    st.markdown(conclusion_card([line1, line2, line3]), unsafe_allow_html=True)

    # Record filters, KPIs, and unit-converted export datasets
    record_filters({"Scenarios": ", ".join(scenarios), "Forecast Horizon": str(horizon), "View Start": str(view_start)})
    record_kpi(f"Total Energy Demand ({total.get('year', hist_end)})", fmt(total_now), energy_unit, f"{horizon}: {fmt(total_horizon)} ({total_change:+.1f}%)")
    record_kpi(f"Electricity Demand ({grid.get('year', hist_end)})", fmt(grid_now), elec_unit, f"{horizon}: {fmt(grid_horizon)} ({grid_change:+.1f}%)")
    record_kpi("Forecast Demand Growth", f"{_num(cagr.get('forecast_cagr_pct')):+.2f}", "% / yr", f"Observed: {_num(cagr.get('observed_cagr_pct')):+.2f}%/yr")
    record_kpi(f"Top Province ({top_prov_name})", fmt(top_prov_val), elec_unit, f"{horizon}: {fmt(top_prov_horizon)} | Share {top_prov_share:.1f}%")

    hist_win = hist[hist["calendar_year"] >= view_start]
    record_table(
        "Demand History",
        scale_frame(hist_win, {
            "total_final_toe": (f"Total Final Demand ({energy_unit})", e_factor),
            "electricity_toe": (f"Electricity Final ({energy_unit})", e_factor),
            "gas_toe": (f"Gas Final ({energy_unit})", e_factor),
            "oil_toe": (f"Oil Final ({energy_unit})", e_factor),
            "coal_toe": (f"Coal Final ({energy_unit})", e_factor),
            "elec_grid_gwh": (f"Grid Electricity ({elec_unit})", g_factor),
            "gdp_growth_pct": ("GDP Growth (%)", 1.0),
        }, {"calendar_year": "Year"}),
        unit_note=f"{energy_unit}, {elec_unit}",
    )
    band_total = data.get("bands", {}).get("total_final")
    if band_total is not None and not band_total.empty:
        sc_cols = {sc: (f"{sc} ({energy_unit})", e_factor) for sc in scenarios if sc in band_total.columns}
        record_table(
            "Demand Forecast Bands",
            scale_frame(band_total[band_total["calendar_year"] <= horizon], sc_cols, {"calendar_year": "Year"}),
            unit_note=energy_unit,
        )
    if prov_proj is not None and not prov_proj.empty:
        p_sub = prov_proj[(prov_proj["scenario"] == base_scenario) & (prov_proj["calendar_year"] <= horizon)]
        record_table(
            "Provincial Forecast",
            scale_frame(p_sub, {"value": (f"Demand ({elec_unit})", g_factor)}, {"calendar_year": "Year", "key": "Province", "scenario": "Scenario"}),
            unit_note=elec_unit,
        )
    sec_proj = data.get("sectors", {}).get("projection")
    if sec_proj is not None and not sec_proj.empty:
        s_sub = sec_proj[(sec_proj["scenario"] == base_scenario) & (sec_proj["calendar_year"] <= horizon)]
        record_table(
            "Sector Demand Forecast",
            scale_frame(s_sub, {"value": (f"Demand ({elec_unit})", g_factor)}, {"calendar_year": "Year", "key": "Sector", "scenario": "Scenario"}),
            unit_note=elec_unit,
        )
