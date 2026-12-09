import streamlit as st

from config.settings import APP_TITLE, APP_SUBTITLE, APP_ICON, LOGIN_MODE
from core.auth import (
    current_user,
    is_authenticated,
    logout,
    maintain_session_cookie,
    render_login_page,
    render_user_chip,
    try_auto_login,
)
from core.styles import inject_css
from core.icons import icon
from core.reporting import begin_report, render_export_bar
from core.unit_slicer import get_units, render_sidebar_unit_slicer
from core.timeline import apply_engine_years, history_end, projection_year, sync_dashboard_widgets
from core.year_filter import get_year_filter, is_filter_active
from dashboards.registry import DASHBOARDS, load_dashboard_module

# Page Config
st.set_page_config(
    page_title=APP_TITLE,
    page_icon=APP_ICON,
    layout="wide",

    initial_sidebar_state="expanded",
    
)
inject_css()

# Login gate LOGIN_MODE = "streamlit" -> the built-in login screen below protects :8501.
if LOGIN_MODE == "streamlit":
    try_auto_login()
    if not is_authenticated():
        render_login_page()
        st.stop()

# Sidebar: signed-in user + dashboard selector
if current_user() is not None:
    if render_user_chip():
        logout()
        st.rerun()
    
    # Data Entry Button (below logout) — REMOVED for cleaner sidebar
    st.sidebar.divider()

# Sidebar: dashboard selector
st.sidebar.markdown(
    '<div style="color:#8B95A7;font-size:11px;text-transform:uppercase;'
    'letter-spacing:1px;padding:4px 12px 8px;">Dashboards</div>',
    unsafe_allow_html=True
)

labels = [d["label"] for d in DASHBOARDS]

# Check query parameters (e.g.
if "nav" in st.query_params:
    target_q = st.query_params.get("nav")
    matched_dash = next((d for d in DASHBOARDS if d["key"].lower() == str(target_q).lower() or d["label"] == target_q), None)
    if matched_dash:
        st.session_state["nav_pending"] = matched_dash["label"]
    try:
        st.query_params.clear()
    except Exception:
        pass

# The Energy Overview home tiles ask for a dashboard by st.session_state ["nav_pending"]
_pending_nav = st.session_state.pop("nav_pending", None)
if _pending_nav and _pending_nav in labels:
    st.session_state["nav_selector"] = _pending_nav
selected_label = st.sidebar.selectbox("nav", labels, label_visibility="collapsed",
                                      key="nav_selector")
selected = next(d for d in DASHBOARDS if d["label"] == selected_label)

st.sidebar.divider()

if is_filter_active():
    s_f, e_f = get_year_filter()
    st.sidebar.markdown(
        f'<div style="margin: 0 12px 10px; padding: 6px 10px; background: rgba(56, 189, 248, 0.12); '
        f'border: 1px solid rgba(56, 189, 248, 0.3); border-radius: 6px; font-size: 11px; color: #38BDF8;">'
        f'<span style="font-weight:700;">Year Filter Active:</span> {s_f} – {e_f}</div>',
        unsafe_allow_html=True
    )

apply_engine_years()
sync_dashboard_widgets()

# Header (dynamic per dashboard) One shared header card for every dashboard, Home
dash_title    = selected.get("title",    APP_TITLE)
dash_subtitle = selected.get("subtitle", APP_SUBTITLE)
dash_icon     = selected.get("icon",     "overview")
dash_subtitle = (
    dash_subtitle
    .replace("2035", str(projection_year()))
    .replace("2024", str(history_end()))
)

if selected.get("key") != "home":
    st.markdown(
        f'<div class="top-header">'
        f'<div class="header-icon">{icon(dash_icon)}</div>'
        f'<div>'
        f'<h1>{dash_title}</h1>'
        f'<p>{dash_subtitle}</p>'
        f'</div>'
        f'</div>',
        unsafe_allow_html=True
    )

dashboard_module = load_dashboard_module(selected["module"])

# 1. Dashboard's own slicers (Scenario, Growth Rate, Year Range)
sidebar_fn = getattr(dashboard_module, "sidebar", None)
if callable(sidebar_fn):
    sidebar_fn()

# 2. Global unit selection Only the unit families this dashboard actually renders
if selected.get("key") != "home" and selected.get("units"):
    render_sidebar_unit_slicer(selected.get("units"), in_expander=False)

# 3. Dashboard body
begin_report(
    selected,
    units=get_units(),
    year_filter=get_year_filter() if is_filter_active() else None,
)
dashboard_module.render()
render_export_bar()

# Footer
st.divider()
st.caption("Data Sources: Our World in Data | Ember | IMF DataMapper | Pakistan Economic Survey | NEPRA State of the Industry Reports | OGRA reports | HDIP Pakistan Energy Yearbook")

# Session cookie keeper Zero-height component: pushes the signed cookie once after
maintain_session_cookie()
