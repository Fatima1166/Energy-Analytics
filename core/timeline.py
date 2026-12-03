"""Live reported year and projection year.

The projection horizon sits 5 years after the active reported year
(e.g. 2026 → 2031). Saving a new year or changing the filter end year moves
that projection year to the next 5 years automatically.
"""

from __future__ import annotations

LEAD_YEARS = 5
ANCHOR_LATEST = 2024
ANCHOR_HORIZON = ANCHOR_LATEST + LEAD_YEARS  # 2029

_SYNC_KEY = "_timeline_sync"
_HORIZON_KEYS = ("q4_horizon", "q5_horizon", "q7_horizon", "q8_horizon", "q10_horizon")


def reported_latest() -> int:
    """Newest calendar year stored in the database."""
    try:
        from core.data_entry import get_latest_year
        return int(get_latest_year())
    except Exception:
        return ANCHOR_LATEST


def reported_first() -> int:
    """Oldest calendar year stored in the database."""
    try:
        from core.data_entry import get_first_year
        return int(get_first_year())
    except Exception:
        return 1999


def projection_year(latest: int | None = None) -> int:
    """Plan horizon: 5 years after the active (or given) reported year."""
    if latest is None:
        latest = history_end()
    return int(latest) + LEAD_YEARS


def history_end() -> int:
    """Last year dashboards should treat as reported (the active filter end)."""
    try:
        from core.year_filter import get_year_filter
        return int(get_year_filter()[1])
    except Exception:
        return reported_latest()


def forecast_start() -> int:
    return history_end() + 1


def horizon_slider_bounds() -> tuple[int, int]:
    """(min, max) for a 'forecast up to' slider (next 5 years)."""
    lo = forecast_start()
    hi = projection_year()
    return lo, max(lo, hi)


def apply_engine_years() -> None:
    """Point forecast engines at the current filter end and projection year.

    Module-level years are read when a dashboard runs, not when the process
    started, so a year saved in this session is visible without a restart.
    """
    hist = history_end()
    proj = projection_year()
    start = hist + 1

    import core.bottleneck_metrics as gaps
    import core.cost_forecast as cost
    import core.demand_forecast as demand
    import core.operational_bottlenecks as ops
    import core.parameter_relationships as rel
    import core.resource_allocation as alloc
    import core.supply_forecast as supply
    import core.sustainability_engine as sust

    for mod in (demand, supply, cost):
        mod.HISTORY_END = hist
        mod.FORECAST_START = start
        mod.HORIZON = proj
    demand.BACKTEST_TRAIN_END = hist - demand.DEFAULT_TEST_YEARS
    supply.BACKTEST_TRAIN_END = hist - supply.DEFAULT_TEST_YEARS
    alloc.HISTORY_END = hist
    alloc.HORIZON = proj
    rel.HISTORY_END = hist
    rel.DEFAULT_HORIZON = proj
    ops.HISTORY_END = hist
    ops.DEFAULT_BASE_YEAR = hist
    sust.HISTORY_END = hist
    gaps.HISTORY_END = hist
    gaps.DEFAULT_PROJECT_END = proj


def _filter_is_explicit() -> bool:
    try:
        import streamlit as st
        if "year_filter_start" in st.session_state and "year_filter_end" in st.session_state:
            return True
    except Exception:
        pass
    from core.year_filter import _FILTER_FILE
    return _FILTER_FILE.exists()


def include_new_year(year: int) -> None:
    """Keep a full-range filter open through a year that was just saved."""
    year = int(year)
    if not _filter_is_explicit():
        return
    from core.year_filter import get_year_filter, set_year_filter
    start, end = get_year_filter()
    if end >= year - 1 and end < year:
        set_year_filter(start, year)


def clamp_filter_to_database() -> None:
    """Drop a deleted year out of a saved filter."""
    if not _filter_is_explicit():
        return
    from core.year_filter import get_year_filter, set_year_filter
    start, end = get_year_filter()
    set_year_filter(start, end)


def _advance(current, previous, new_value: int, anchor: int) -> int:
    """Move a control that was parked on the old default, and clamp the rest."""
    try:
        current = int(current)
    except (TypeError, ValueError):
        return int(new_value)
    if previous is not None and current == int(previous):
        return int(new_value)
    if previous is None and current == int(anchor) and int(new_value) != int(anchor):
        return int(new_value)
    if current > int(new_value):
        return int(new_value)
    return current


def sync_dashboard_widgets() -> None:
    """Advance year sliders that were sitting on the previous projection year."""
    try:
        import streamlit as st
    except Exception:
        return

    hist = history_end()
    proj = projection_year()
    try:
        from core.year_filter import get_year_filter
        start, _ = get_year_filter()
    except Exception:
        start = reported_first()

    prev = st.session_state.get(_SYNC_KEY) or {}
    prev_proj = prev.get("proj")
    prev_hist = prev.get("hist")

    for key in _HORIZON_KEYS:
        if key not in st.session_state:
            st.session_state[key] = proj
            continue
        st.session_state[key] = _advance(
            st.session_state[key], prev_proj, proj, ANCHOR_HORIZON)

    if "q3_year_range" in st.session_state:
        lo, hi = st.session_state["q3_year_range"]
        hi = _advance(hi, prev_proj, proj, ANCHOR_HORIZON)
        lo = max(int(lo), int(start))
        if lo > hi:
            lo = hi
        st.session_state["q3_year_range"] = (int(lo), int(hi))

    if "q2_year_range" in st.session_state:
        lo, hi = st.session_state["q2_year_range"]
        hi = _advance(hi, prev_proj, proj, ANCHOR_HORIZON)
        lo = max(int(lo), int(start), 2000)
        if lo > hi:
            lo = hi
        st.session_state["q2_year_range"] = (int(lo), int(hi))

    if "q1_period" in st.session_state:
        lo, hi = st.session_state["q1_period"]
        hi = _advance(hi, prev_hist, hist, ANCHOR_LATEST)
        lo = max(int(lo), int(start), 1999)
        if hi > hist:
            hi = hist
        if lo > hi:
            lo = hi
        st.session_state["q1_period"] = (int(lo), int(hi))

    if "q9_base_year" in st.session_state:
        year = _advance(st.session_state["q9_base_year"], prev_hist, hist, ANCHOR_LATEST)
        if year > hist:
            year = hist
        st.session_state["q9_base_year"] = int(year)

    if "q6_years" in st.session_state:
        lo, hi = st.session_state["q6_years"]
        hi = _advance(hi, prev_hist, hist, ANCHOR_LATEST)
        lo = max(int(lo), int(start), 1999)
        if hi > hist:
            hi = hist
        if lo > hi:
            lo = hi
        st.session_state["q6_years"] = (int(lo), int(hi))

    st.session_state[_SYNC_KEY] = {"hist": int(hist), "proj": int(proj)}


def bind_horizon_slider(label: str, key: str, help: str | None = None) -> int:
    """Sidebar slider whose maximum is the live projection year."""
    import streamlit as st

    lo, hi = horizon_slider_bounds()
    if key not in st.session_state:
        st.session_state[key] = hi
    else:
        st.session_state[key] = min(max(int(st.session_state[key]), lo), hi)
    return int(st.sidebar.slider(label, min_value=lo, max_value=hi, key=key, help=help))
