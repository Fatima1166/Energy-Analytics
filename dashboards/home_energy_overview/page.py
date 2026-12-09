"""Executive Landing Home Page for the Pakistan National Energy Analytics Platform."""

from __future__ import annotations

import html
import numpy as np
import pandas as pd
import streamlit as st

from config.database import run_query
from core.energy_overview import (
    co2_history,
    fuel_mix_latest,
    generation_history,
    headline_snapshot,
    record_counts,
    supply_demand_history,
)
from core.policy_alerts import evaluate_policy_alerts
from core.queries import (
    Q_CO2,
    Q_ECONOMIC,
    Q_ELEC_GEN,
    Q_ENERGY_OVERVIEW,
    Q_NATURAL_GAS,
    Q_PRIMARY_SUPPLY,
    Q_RENEWABLE_ENERGY,
)
from core.reporting import (
    record_chart,
    record_filters,
    record_insights,
    record_kpi,
    record_table,
    scale_frame,
)
from core.timeline import LEAD_YEARS, forecast_start, projection_year
from core.unit_slicer import get_units, render_sidebar_unit_slicer
from core.units import display_factor
from core.year_filter import filter_historical_df, get_year_filter
from dashboards.registry import DASHBOARDS

from .charts import (
    visual1_supply_demand,
    visual2_fuel_donut,
    visual3_co2_bars,
    visual4_generation_trajectory,
)
from .config import FALLBACK_RING, FUEL_COLOURS

_CHART_CONFIG = {"displayModeBar": False}

# QUESTION & TOOL METADATA ARCHITECTURE
QUESTION_METADATA = {
    "q1": {
        "pillar": "Supply & Demand",
        "pillar_id": "p1",
        "pillar_color": "#00A6FB",
        "glow_color": "rgba(0, 166, 251, 0.22)",
        "border_color": "rgba(0, 166, 251, 0.4)",
        "chip_bg": "rgba(0, 166, 251, 0.12)",
        "chip_text": "#7DD3FC",
        "code_display": "Q-01",
        "short_title": "Which Indicators Move Together",
        "strategic_question": "See which energy and economic figures rise or fall together, and how steady those links stay over time.",
        "methods": ["Correlation Map", "Strongest Links", "Rolling Stability"],
    },
    "q2": {
        "pillar": "Clean Energy",
        "pillar_id": "p2",
        "pillar_color": "#10B981",
        "glow_color": "rgba(16, 185, 129, 0.22)",
        "border_color": "rgba(16, 185, 129, 0.4)",
        "chip_bg": "rgba(16, 185, 129, 0.12)",
        "chip_text": "#6EE7B7",
        "code_display": "Q-02",
        "short_title": "Adding More Solar and Wind",
        "strategic_question": "Compare five clean-energy expansion scenarios up to 2035: power mix, CO₂ avoided, and gas import bills saved.",
        "methods": ["Scenario Compare", "CO₂ Saved", "Import Bills Saved"],
    },
    "q3": {
        "pillar": "Grid & Infrastructure",
        "pillar_id": "p3",
        "pillar_color": "#F59E0B",
        "glow_color": "rgba(245, 158, 11, 0.22)",
        "border_color": "rgba(245, 158, 11, 0.4)",
        "chip_bg": "rgba(245, 158, 11, 0.12)",
        "chip_text": "#FCD34D",
        "code_display": "Q-03",
        "short_title": "National Targets vs Reality",
        "strategic_question": "Check national energy targets against reported performance to 2035, and pinpoint where the system falls short.",
        "methods": ["Loss Scorecard", "Import Share", "Target Gap"],
    },
    "q4": {
        "pillar": "Supply & Demand",
        "pillar_id": "p1",
        "pillar_color": "#00A6FB",
        "glow_color": "rgba(0, 166, 251, 0.22)",
        "border_color": "rgba(0, 166, 251, 0.4)",
        "chip_bg": "rgba(0, 166, 251, 0.12)",
        "chip_text": "#7DD3FC",
        "code_display": "Q-04",
        "short_title": "Future Energy Demand",
        "strategic_question": "How much energy the country will need up to 2035, driven by GDP growth, population, and sector trends.",
        "methods": ["GDP Drivers", "Sector Split", "Low / Base / High"],
    },
    "q5": {
        "pillar": "Supply & Demand",
        "pillar_id": "p1",
        "pillar_color": "#00A6FB",
        "glow_color": "rgba(0, 166, 251, 0.22)",
        "border_color": "rgba(0, 166, 251, 0.4)",
        "chip_bg": "rgba(0, 166, 251, 0.12)",
        "chip_text": "#7DD3FC",
        "code_display": "Q-05",
        "short_title": "Future Energy Supply",
        "strategic_question": "Whether primary supply and electricity capacity can keep up with demand up to 2035.",
        "methods": ["Fuel Trajectory", "Generation Mix", "Spare Capacity"],
    },
    "q6": {
        "pillar": "Grid & Infrastructure",
        "pillar_id": "p3",
        "pillar_color": "#F59E0B",
        "glow_color": "rgba(245, 158, 11, 0.22)",
        "border_color": "rgba(245, 158, 11, 0.4)",
        "chip_bg": "rgba(245, 158, 11, 0.12)",
        "chip_text": "#FCD34D",
        "code_display": "Q-06",
        "short_title": "Fuel and Supply Chain Efficiency",
        "strategic_question": "Where fuel is wasted, how fast local gas is depleting, and how effectively clean plants are utilized.",
        "methods": ["Efficiency Scorecard", "Gas Depletion", "Grid Losses"],
    },
    "q7": {
        "pillar": "Cost & Dispatch",
        "pillar_id": "p4",
        "pillar_color": "#A78BFA",
        "glow_color": "rgba(167, 139, 250, 0.22)",
        "border_color": "rgba(167, 139, 250, 0.4)",
        "chip_bg": "rgba(167, 139, 250, 0.12)",
        "chip_text": "#DDD6FE",
        "code_display": "Q-07",
        "short_title": "Cost of Power Generation",
        "strategic_question": "What it costs to buy power from each technology, and how fuel price swings shift the 2035 bill.",
        "methods": ["Cost by Technology", "Fuel Price Shocks", "Tariff Impact"],
    },
    "q8": {
        "pillar": "Clean Energy",
        "pillar_id": "p2",
        "pillar_color": "#10B981",
        "glow_color": "rgba(16, 185, 129, 0.22)",
        "border_color": "rgba(16, 185, 129, 0.4)",
        "chip_bg": "rgba(16, 185, 129, 0.12)",
        "chip_text": "#6EE7B7",
        "code_display": "Q-08",
        "short_title": "Sustainable Energy Strategy",
        "strategic_question": "The highest-value mix of policies to grow cleanly within budget, compared with carrying on as usual to 2035.",
        "methods": ["4-Part Index", "Policy Package", "Budget Trade-offs"],
    },
    "q9": {
        "pillar": "Grid & Infrastructure",
        "pillar_id": "p3",
        "pillar_color": "#F59E0B",
        "glow_color": "rgba(245, 158, 11, 0.22)",
        "border_color": "rgba(245, 158, 11, 0.4)",
        "chip_bg": "rgba(245, 158, 11, 0.12)",
        "chip_text": "#FCD34D",
        "code_display": "Q-09",
        "short_title": "Day-to-Day Operating Problems",
        "strategic_question": "Power plants running below capacity, seasonal gas shortfalls, and operational bottlenecks binding supply.",
        "methods": ["Plant Utilization", "Gas Shortfall", "Binding Risks"],
    },
    "q10": {
        "pillar": "Cost & Dispatch",
        "pillar_id": "p4",
        "pillar_color": "#A78BFA",
        "glow_color": "rgba(167, 139, 250, 0.22)",
        "border_color": "rgba(167, 139, 250, 0.4)",
        "chip_bg": "rgba(167, 139, 250, 0.12)",
        "chip_text": "#DDD6FE",
        "code_display": "Q-10",
        "short_title": "Optimal Resource Allocation",
        "strategic_question": "Work out the lowest-cost, low-carbon way to meet 2035 electricity demand while balancing security limits.",
        "methods": ["Least-Cost Solver", "Dispatch Order", "Carbon Limits"],
    },
    "what_if_analysis": {
        "pillar": "Mining & Data",
        "pillar_id": "p5",
        "pillar_color": "#22D3EE",
        "glow_color": "rgba(34, 211, 238, 0.22)",
        "border_color": "rgba(34, 211, 238, 0.4)",
        "chip_bg": "rgba(34, 211, 238, 0.12)",
        "chip_text": "#A5F3FC",
        "code_display": "RULE",
        "short_title": "What-If Analysis & WisRule",
        "strategic_question": "Discover multi-dimensional association rules linking GDP, hydro share, savings, and sustainability across cohorts.",
        "methods": ["WisRule Engine", "Cohort Mining", "Context Rules"],
    },
    "data_entry": {
        "pillar": "Mining & Data",
        "pillar_id": "p5",
        "pillar_color": "#22D3EE",
        "glow_color": "rgba(34, 211, 238, 0.22)",
        "border_color": "rgba(34, 211, 238, 0.4)",
        "chip_bg": "rgba(34, 211, 238, 0.12)",
        "chip_text": "#A5F3FC",
        "code_display": "DATA",
        "short_title": "Manage & Filter Energy Data",
        "strategic_question": "Add new annual records, edit or restore years, and set the global year range that drives all live forecasts.",
        "methods": ["Add / Edit Year", "Global Year Filter", "Live Horizon Sync"],
    },
}

PILLARS = [
    {
        "id": "p1",
        "short_name": "Supply & Demand",
        "color": "#00A6FB",
        "keys": ["q1", "q4", "q5"],
    },
    {
        "id": "p2",
        "short_name": "Clean Energy",
        "color": "#10B981",
        "keys": ["q2", "q8"],
    },
    {
        "id": "p3",
        "short_name": "Grid & Infrastructure",
        "color": "#F59E0B",
        "keys": ["q3", "q6", "q9"],
    },
    {
        "id": "p4",
        "short_name": "Cost & Dispatch",
        "color": "#A78BFA",
        "keys": ["q7", "q10"],
    },
    {
        "id": "p5",
        "short_name": "Mining & Data",
        "color": "#22D3EE",
        "keys": ["what_if_analysis", "data_entry"],
    },
]

_HOME_CSS = """
<style>
/* ---------------- Equal Column Stretch ---------------- */
[data-testid="column"],
[data-testid="stColumn"],
.stColumn {
    display: flex !important;
    flex-direction: column !important;
    flex: 1 1 0 !important;
    height: 100% !important;
}

/* ---------------- Landing Hero Banner ---------------- */
.home-hero-shell {
    position: relative;
    overflow: hidden;
    border-radius: 14px;
    padding: 24px 26px;
    margin-bottom: 18px;
    background:
        radial-gradient(circle at 8% 12%, rgba(0, 166, 251, 0.22) 0%, transparent 45%),
        radial-gradient(circle at 92% 18%, rgba(16, 185, 129, 0.18) 0%, transparent 42%),
        linear-gradient(135deg, rgba(20, 27, 41, 0.98) 0%, rgba(11, 15, 23, 0.99) 100%);
    border: 1px solid rgba(56, 189, 248, 0.28);
    box-shadow: 0 14px 36px rgba(0, 0, 0, 0.45), inset 0 1px 0 rgba(255, 255, 255, 0.08);
}
.home-hero-shell::after {
    content: '';
    position: absolute;
    bottom: 0;
    left: 0;
    right: 0;
    height: 3px;
    background: linear-gradient(90deg, #10B981, #00A6FB, #22D3EE, #F59E0B, #A78BFA);
    background-size: 300% 100%;
    animation: gradientShift 8s ease infinite;
}
.home-hero-grid {
    display: grid;
    grid-template-columns: 1.55fr 1fr;
    gap: 24px;
    align-items: center;
}
@media (max-width: 980px) {
    .home-hero-grid {
        grid-template-columns: 1fr;
    }
}
.hero-kicker-row {
    display: flex;
    align-items: center;
    flex-wrap: wrap;
    gap: 10px;
    margin-bottom: 10px;
}
.hero-kicker-pill {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    font-size: 10.5px;
    font-weight: 800;
    letter-spacing: 0.9px;
    text-transform: uppercase;
    color: #7DD3FC;
    background: rgba(0, 166, 251, 0.14);
    border: 1px solid rgba(56, 189, 248, 0.35);
    padding: 4px 11px;
    border-radius: 999px;
}
.hero-live-pill {
    display: inline-flex;
    align-items: center;
    gap: 6px;
    font-size: 10.5px;
    font-weight: 700;
    color: #6EE7B7;
    background: rgba(16, 185, 129, 0.14);
    border: 1px solid rgba(16, 185, 129, 0.35);
    padding: 4px 11px;
    border-radius: 999px;
    font-family: 'JetBrains Mono', monospace;
}
.hero-live-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #10B981;
    box-shadow: 0 0 8px #10B981;
}
.hero-main-title {
    font-size: 28px;
    font-weight: 800;
    line-height: 1.2;
    letter-spacing: -0.5px;
    color: #FFFFFF;
    margin: 0 0 10px 0;
}
.hero-main-title span {
    background: linear-gradient(90deg, #38BDF8 0%, #34D399 100%);
    -webkit-background-clip: text;
    background-clip: text;
    -webkit-text-fill-color: transparent;
}
.hero-lead-copy {
    color: #CBD5E1;
    font-size: 13.5px;
    line-height: 1.65;
    margin: 0 0 16px 0;
    max-width: 760px;
}
.hero-cta-row {
    display: flex;
    flex-wrap: wrap;
    gap: 10px;
}
a.hero-cta-btn {
    display: inline-flex;
    align-items: center;
    gap: 7px;
    padding: 8px 14px;
    border-radius: 8px;
    font-size: 12px;
    font-weight: 700;
    text-decoration: none !important;
    transition: transform 0.18s ease, box-shadow 0.18s ease, border-color 0.18s ease;
}
a.hero-cta-btn:hover {
    transform: translateY(-2px);
}
a.hero-cta-primary {
    color: #06131F !important;
    background: linear-gradient(135deg, #38BDF8 0%, #34D399 100%);
    box-shadow: 0 6px 18px rgba(0, 166, 251, 0.28);
}
a.hero-cta-secondary {
    color: #E2E8F0 !important;
    background: rgba(255, 255, 255, 0.05);
    border: 1px solid rgba(255, 255, 255, 0.14);
}
a.hero-cta-secondary:hover {
    border-color: rgba(56, 189, 248, 0.45);
    background: rgba(56, 189, 248, 0.1);
}
.hero-scope-panel {
    background: rgba(9, 13, 21, 0.72);
    border: 1px solid rgba(255, 255, 255, 0.09);
    border-radius: 12px;
    padding: 14px 16px;
}
.hero-scope-head {
    font-size: 10px;
    font-weight: 800;
    letter-spacing: 0.9px;
    text-transform: uppercase;
    color: #94A3B8;
    margin-bottom: 10px;
}
.hero-scope-grid {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 10px;
}
.hero-stat-tile {
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: 9px;
    padding: 10px 11px;
}
.hero-stat-label {
    font-size: 10px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.5px;
    color: #94A3B8;
    margin-bottom: 3px;
}
.hero-stat-val {
    font-size: 15px;
    font-weight: 800;
    color: #F8FAFC;
    font-family: 'JetBrains Mono', monospace;
    line-height: 1.2;
}
.hero-stat-sub {
    font-size: 10.5px;
    color: #7DD3FC;
    margin-top: 2px;
}

/* ---------------- Platform Capabilities Strip ---------------- */
.cap-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 14px;
    margin: 4px 0 18px 0;
}
@media (max-width: 980px) {
    .cap-grid {
        grid-template-columns: 1fr;
    }
}
.cap-card {
    border-radius: 10px;
    padding: 14px 16px;
    background: linear-gradient(145deg, rgba(22, 29, 43, 0.92) 0%, rgba(12, 16, 25, 0.97) 100%);
    border: 1px solid rgba(255, 255, 255, 0.08);
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    gap: 8px;
}
.cap-top {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
}
.cap-step {
    font-size: 10px;
    font-weight: 800;
    letter-spacing: 0.8px;
    text-transform: uppercase;
    font-family: 'JetBrains Mono', monospace;
    padding: 2px 8px;
    border-radius: 5px;
}
.cap-title {
    font-size: 14px;
    font-weight: 800;
    color: #F8FAFC;
    margin: 0;
}
.cap-desc {
    font-size: 12px;
    color: #94A3B8;
    line-height: 1.5;
    margin: 0;
}
.cap-links {
    font-size: 11px;
    font-weight: 700;
    font-family: 'JetBrains Mono', monospace;
}

/* ---------------- Section Divider Title ---------------- */
.exec-sect-line {
    display: flex;
    align-items: center;
    justify-content: space-between;
    margin: 18px 0 14px 0;
    padding-bottom: 8px;
    border-bottom: 1px solid rgba(255, 255, 255, 0.08);
}
.exec-sect-line.sect-first { margin-top: 2px; }
.exec-sect-line .sect-title-left {
    display: flex;
    align-items: center;
    gap: 12px;
}
.exec-sect-line .sect-bar {
    width: 4.5px;
    height: 20px;
    border-radius: 2px;
    background: linear-gradient(180deg, #00A6FB 0%, #10B981 100%);
}
.exec-sect-line h2 {
    font-size: 17px;
    font-weight: 800;
    color: #FFFFFF;
    letter-spacing: -0.2px;
    margin: 0;
}
.exec-sect-line p {
    font-size: 12px;
    color: #8B95A7;
    margin: 0 0 0 8px;
    font-weight: 500;
}
.exec-sect-line .sect-badge {
    font-size: 10.5px;
    font-weight: 700;
    letter-spacing: 0.8px;
    text-transform: uppercase;
    color: #38BDF8;
    background: rgba(0, 166, 251, 0.1);
    border: 1px solid rgba(0, 166, 251, 0.3);
    padding: 4px 10px;
    border-radius: 6px;
}

/* ---------------- Headline KPI Cards ---------------- */
.kpi-row-card {
    position: relative;
    overflow: hidden;
    border-radius: 12px;
    padding: 14px 18px 15px 18px;
    height: 128px !important;
    min-height: 128px !important;
    max-height: 128px !important;
    box-sizing: border-box !important;
    display: flex !important;
    flex-direction: column !important;
    justify-content: space-between !important;
    background: linear-gradient(135deg, rgba(26, 32, 44, 0.95) 0%, rgba(14, 17, 23, 0.98) 100%);
    border: 1px solid rgba(255, 255, 255, 0.08);
    box-shadow: 0 8px 24px rgba(0, 0, 0, 0.35), inset 0 1px 0 rgba(255, 255, 255, 0.06);
    transition: transform 0.2s ease, box-shadow 0.2s ease, border-color 0.2s ease;
}
.kpi-row-card::after {
    content: '';
    position: absolute;
    bottom: 0;
    left: 0;
    right: 0;
    height: 2.5px;
    background: linear-gradient(90deg, var(--acc-a), var(--acc-b), var(--acc-a));
    background-size: 300% 100%;
    animation: gradientShift 6s ease infinite;
}
.kpi-row-card:hover {
    transform: translateY(-2px);
    border-color: var(--acc-a);
    box-shadow: 0 12px 30px rgba(0, 0, 0, 0.5);
}
.kpi-card-blue  { --acc-a: #00A6FB; --acc-b: #2ECC71; }
.kpi-card-amber { --acc-a: #F4A300; --acc-b: #FB7185; }
.kpi-card-green { --acc-a: #2ECC71; --acc-b: #00A6FB; }
.kpi-card-red   { --acc-a: #F43F5E; --acc-b: #F4A300; }
.kpi-card-blue  .kpi-row-val { color: #38BDF8; }
.kpi-card-amber .kpi-row-val { color: #FBBF24; }
.kpi-card-green .kpi-row-val { color: #34D399; }
.kpi-card-red   .kpi-row-val { color: #FB7185; }
.kpi-card-blue  .kpi-row-code { background: rgba(0, 166, 251, 0.14);  color: #38BDF8; border: 1px solid rgba(0, 166, 251, 0.35); }
.kpi-card-amber .kpi-row-code { background: rgba(245, 158, 11, 0.14); color: #FBBF24; border: 1px solid rgba(245, 158, 11, 0.35); }
.kpi-card-green .kpi-row-code { background: rgba(16, 185, 129, 0.14); color: #34D399; border: 1px solid rgba(16, 185, 129, 0.35); }
.kpi-card-red   .kpi-row-code { background: rgba(239, 68, 68, 0.14);  color: #FB7185; border: 1px solid rgba(239, 68, 68, 0.35); }
.kpi-row-top {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
}
.kpi-row-code {
    font-size: 10px;
    font-weight: 800;
    letter-spacing: 0.8px;
    font-family: 'JetBrains Mono', monospace;
    padding: 2px 7px;
    border-radius: 4px;
    flex-shrink: 0;
}
.kpi-row-label {
    font-size: 11px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.6px;
    color: #CBD5E1;
    flex: 1;
    min-width: 0;
    text-align: right;
    line-height: 1.25;
}
.kpi-row-val {
    font-size: 24px;
    font-weight: 800;
    font-family: 'JetBrains Mono', monospace;
    letter-spacing: -0.5px;
    line-height: 1.1;
    margin: 2px 0;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.kpi-row-val small {
    font-size: 11px;
    font-weight: 600;
    color: #94A3B8;
    margin-left: 5px;
    font-family: 'Plus Jakarta Sans', sans-serif;
}
.kpi-row-bottom {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 6px;
    font-size: 10.5px;
}
.kpi-trend-pill {
    font-size: 9px;
    font-weight: 700;
    font-family: 'JetBrains Mono', monospace;
    padding: 1px 6px;
    border-radius: 4px;
    letter-spacing: 0.2px;
    white-space: nowrap;
    flex-shrink: 0;
}
.kpi-trend-pill.good {
    color: #34D399;
    background: rgba(16, 185, 129, 0.16);
    border: 1px solid rgba(16, 185, 129, 0.35);
}
.kpi-trend-pill.bad {
    color: #F87171;
    background: rgba(239, 68, 68, 0.16);
    border: 1px solid rgba(239, 68, 68, 0.35);
}
.kpi-trend-pill.neutral {
    color: #94A3B8;
    background: rgba(148, 163, 184, 0.12);
    border: 1px solid rgba(148, 163, 184, 0.25);
}
.kpi-context-note {
    color: #CBD5E1;
    font-size: 10.5px;
    min-width: 0;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}

/* ---------------- Module Directory Grid ---------------- */
.hub-grid {
    display: grid;
    grid-template-columns: repeat(3, minmax(0, 1fr));
    gap: 14px;
    margin-top: 6px;
}
@media (max-width: 1100px) {
    .hub-grid {
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }
}
@media (max-width: 720px) {
    .hub-grid {
        grid-template-columns: 1fr;
    }
}
.hub-card {
    border-radius: 10px;
    padding: 14px 16px;
    height: 196px;
    box-sizing: border-box;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    box-shadow: 0 6px 18px rgba(0, 0, 0, 0.35);
    position: relative;
    transition: transform 0.2s ease, box-shadow 0.2s ease, border-color 0.2s ease;
}
.hub-card:hover {
    transform: translateY(-2px);
    box-shadow: 0 10px 24px rgba(0, 0, 0, 0.45);
}
.hub-arrow {
    position: absolute;
    bottom: 12px;
    right: 14px;
    width: 28px;
    height: 28px;
    border-radius: 50%;
    display: flex;
    align-items: center;
    justify-content: center;
    font-size: 14px;
    font-weight: 700;
    cursor: pointer;
    text-decoration: none !important;
    transition: transform 0.2s ease, box-shadow 0.2s ease;
    z-index: 5;
}
.hub-card:hover .hub-arrow {
    transform: scale(1.12) translateX(3px);
    box-shadow: 0 0 10px rgba(255, 255, 255, 0.2);
}
.hub-card-link {
    text-decoration: none !important;
    color: inherit !important;
    display: block !important;
}
.hub-card-link:hover {
    text-decoration: none !important;
    color: inherit !important;
}
.hub-top {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
    margin-bottom: 6px;
}
.hub-code {
    font-size: 10.5px;
    font-weight: 800;
    padding: 2.5px 8px;
    border-radius: 4px;
    font-family: 'JetBrains Mono', monospace;
    letter-spacing: 0.5px;
}
.hub-pillar-tag {
    font-size: 9.5px;
    font-weight: 700;
    text-transform: uppercase;
    letter-spacing: 0.4px;
    line-height: 1.3;
    text-align: right;
    flex-shrink: 0;
}
.hub-title {
    color: #FFFFFF;
    font-size: 14px;
    font-weight: 800;
    line-height: 1.3;
    margin-bottom: 5px;
    display: -webkit-box;
    -webkit-line-clamp: 2;
    -webkit-box-orient: vertical;
    overflow: hidden;
}
.hub-desc {
    color: #94A3B8;
    font-size: 11.5px;
    line-height: 1.45;
    display: -webkit-box;
    -webkit-line-clamp: 3;
    -webkit-box-orient: vertical;
    overflow: hidden;
    margin-bottom: 8px;
}
.hub-chips {
    display: flex;
    flex-wrap: wrap;
    gap: 5px;
    padding-right: 34px;
}
.hub-chip {
    font-size: 9.5px;
    font-weight: 600;
    padding: 2.5px 7px;
    border-radius: 4px;
    white-space: nowrap;
}

/* ---------------- Sidebar Styling ---------------- */
.sidebar-brand-card {
    background: linear-gradient(145deg, rgba(0, 166, 251, 0.12) 0%, rgba(16, 185, 129, 0.12) 50%, #0E131C 100%);
    border: 1px solid rgba(56, 189, 248, 0.3);
    border-top: 3px solid #10B981;
    border-radius: 8px;
    padding: 14px 16px;
    margin-bottom: 12px;
}
.sbc-title {
    color: #FFFFFF;
    font-size: 13px;
    font-weight: 800;
    letter-spacing: 0.5px;
    text-transform: uppercase;
}
.sbc-sub {
    color: #94A3B8;
    font-size: 11px;
    margin-top: 3px;
}
.sbc-status {
    color: #34D399;
    font-size: 10.5px;
    font-weight: 700;
    margin-top: 8px;
    letter-spacing: 0.5px;
}
.sbc-status .status-dot {
    width: 7px;
    height: 7px;
    border-radius: 50%;
    background: #10B981;
    box-shadow: 0 0 8px #10B981;
    display: inline-block;
    margin-right: 5px;
}
.sb-spec-box {
    background: rgba(255, 255, 255, 0.03);
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 8px;
    padding: 12px 14px;
    margin-bottom: 12px;
}
.sb-spec-row {
    display: flex;
    justify-content: space-between;
    font-size: 11.5px;
    padding: 4px 0;
    border-bottom: 1px solid rgba(255, 255, 255, 0.05);
}
.sb-spec-row:last-child { border-bottom: none; }
.sb-spec-row span { color: #94A3B8; }
.sb-spec-row b {
    color: #38BDF8;
    font-family: 'JetBrains Mono', monospace;
    font-size: 11px;
}

/* ---------------- Tabs ---------------- */
[data-baseweb="tab-list"] {
    gap: 8px;
    background: rgba(255, 255, 255, 0.02);
    padding: 5px;
    border-radius: 8px;
    border: 1px solid rgba(255, 255, 255, 0.08);
    margin-bottom: 14px;
}
[data-baseweb="tab"] {
    background: transparent !important;
    border: 1px solid transparent !important;
    border-radius: 6px !important;
    color: #94A3B8 !important;
    font-size: 13px !important;
    font-weight: 700 !important;
    padding: 8px 18px !important;
    transition: all 0.2s ease !important;
}
[data-baseweb="tab"]:hover {
    color: #F8FAFC !important;
    background: rgba(255, 255, 255, 0.05) !important;
}
[aria-selected="true"][data-baseweb="tab"] {
    background: linear-gradient(135deg, rgba(0, 166, 251, 0.2) 0%, rgba(16, 185, 129, 0.16) 100%) !important;
    border: 1px solid #38BDF8 !important;
    color: #FFFFFF !important;
    box-shadow: 0 4px 14px rgba(0, 166, 251, 0.25) !important;
}

/* ---------------- Colorful Takeaway Grid ---------------- */
.takeaway-grid {
    display: grid;
    grid-template-columns: repeat(4, minmax(0, 1fr));
    gap: 14px;
    margin-top: 10px;
}
@media (max-width: 1050px) {
    .takeaway-grid {
        grid-template-columns: repeat(2, minmax(0, 1fr));
    }
}
@media (max-width: 640px) {
    .takeaway-grid {
        grid-template-columns: 1fr;
    }
}
.takeaway-card {
    border-radius: 8px;
    padding: 16px;
    box-shadow: 0 6px 18px rgba(0, 0, 0, 0.35);
    transition: transform 0.2s ease;
}
.takeaway-card:hover { transform: translateY(-2px); }
.takeaway-card .lead-tag {
    font-size: 10px;
    font-weight: 800;
    letter-spacing: 0.8px;
    text-transform: uppercase;
    margin-bottom: 6px;
    font-family: 'JetBrains Mono', monospace;
}
.takeaway-card h4 {
    color: #F1F5F9;
    font-size: 13px;
    font-weight: 800;
    margin: 0 0 6px 0;
}
.takeaway-card p {
    color: #CBD5E1;
    font-size: 11.5px;
    line-height: 1.55;
    margin: 0;
}
.tcard-blue {
    background: linear-gradient(145deg, rgba(0, 166, 251, 0.14) 0%, rgba(13, 22, 36, 0.95) 55%, rgba(10, 16, 26, 0.98) 100%);
    border: 1px solid rgba(0, 166, 251, 0.35);
    border-top: 3px solid #00A6FB;
}
.tcard-blue .lead-tag { color: #38BDF8; }
.tcard-green {
    background: linear-gradient(145deg, rgba(16, 185, 129, 0.14) 0%, rgba(12, 28, 22, 0.95) 55%, rgba(8, 18, 14, 0.98) 100%);
    border: 1px solid rgba(16, 185, 129, 0.35);
    border-top: 3px solid #10B981;
}
.tcard-green .lead-tag { color: #34D399; }
.tcard-amber {
    background: linear-gradient(145deg, rgba(245, 158, 11, 0.14) 0%, rgba(32, 24, 14, 0.95) 55%, rgba(18, 14, 10, 0.98) 100%);
    border: 1px solid rgba(245, 158, 11, 0.35);
    border-top: 3px solid #F59E0B;
}
.tcard-amber .lead-tag { color: #FBBF24; }
.tcard-purple {
    background: linear-gradient(145deg, rgba(167, 139, 250, 0.14) 0%, rgba(24, 18, 36, 0.95) 55%, rgba(15, 11, 24, 0.98) 100%);
    border: 1px solid rgba(167, 139, 250, 0.35);
    border-top: 3px solid #A78BFA;
}
.tcard-purple .lead-tag { color: #C4B5FD; }

/* ---------------- Admin Policy Alert Strip & Watchlist ---------------- */
.alert-strip-shell {
    margin: 14px 0 4px;
    background: linear-gradient(145deg, rgba(20, 26, 38, 0.96), rgba(11, 15, 23, 0.98));
    border: 1px solid rgba(255, 255, 255, 0.08);
    border-radius: 10px;
    padding: 11px 14px 13px;
}
.alert-strip-shell.has-red {
    border-color: rgba(239, 68, 68, 0.35);
    box-shadow: 0 4px 20px rgba(239, 68, 68, 0.08);
}
.alert-strip-shell.has-amber { border-color: rgba(245, 158, 11, 0.35); }
.alert-strip-shell.all-clear { border-color: rgba(16, 185, 129, 0.35); }
.alert-strip-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    flex-wrap: wrap;
    gap: 8px;
    margin-bottom: 10px;
}
.alert-head-left {
    display: flex;
    align-items: center;
    gap: 9px;
}
.alert-pulse {
    width: 8px;
    height: 8px;
    border-radius: 50%;
    flex-shrink: 0;
}
.alert-strip-title {
    color: #F8FAFC;
    font-size: 12px;
    font-weight: 800;
    letter-spacing: 0.6px;
    text-transform: uppercase;
}
.alert-counts {
    display: flex;
    align-items: center;
    gap: 6px;
    flex-wrap: wrap;
}
.alert-pill {
    font-size: 10.5px;
    font-weight: 700;
    padding: 2px 8px;
    border-radius: 999px;
    white-space: nowrap;
}
.alert-pill-red   { background: rgba(239, 68, 68, 0.16);  color: #FCA5A5; border: 1px solid rgba(239, 68, 68, 0.35); }
.alert-pill-amber { background: rgba(245, 158, 11, 0.16); color: #FCD34D; border: 1px solid rgba(245, 158, 11, 0.35); }
.alert-pill-green { background: rgba(16, 185, 129, 0.16); color: #6EE7B7; border: 1px solid rgba(16, 185, 129, 0.35); }
.alert-grid {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(220px, 1fr));
    gap: 10px;
}
a.alert-card-link {
    text-decoration: none !important;
    color: inherit !important;
    display: block;
}
.alert-card {
    background: rgba(15, 23, 42, 0.72);
    border: 1px solid rgba(255, 255, 255, 0.07);
    border-radius: 8px;
    padding: 10px 12px;
    height: 100%;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    transition: transform 0.18s ease, border-color 0.18s ease;
}
.alert-card:hover {
    transform: translateY(-2px);
    border-color: rgba(255, 255, 255, 0.22);
}
.alert-card-top {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 6px;
    margin-bottom: 5px;
}
.alert-card-name {
    color: #E2E8F0;
    font-size: 11.5px;
    font-weight: 700;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
}
.alert-card-yr {
    color: #94A3B8;
    font-size: 10px;
    font-family: 'JetBrains Mono', monospace;
    flex-shrink: 0;
}
.alert-card-nums {
    display: flex;
    align-items: baseline;
    gap: 7px;
    margin-bottom: 5px;
}
.alert-card-val {
    font-size: 18px;
    font-weight: 800;
    font-family: 'JetBrains Mono', monospace;
    line-height: 1.1;
}
.alert-card-target {
    color: #94A3B8;
    font-size: 10.5px;
    font-weight: 600;
}
.alert-card-foot {
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 6px;
    margin-top: 2px;
}
.alert-sev-tag {
    font-size: 9.5px;
    font-weight: 700;
    padding: 1.5px 7px;
    border-radius: 4px;
    white-space: nowrap;
}
.alert-inspect {
    font-size: 10px;
    color: #7DD3FC;
    font-weight: 600;
    white-space: nowrap;
}
</style>
"""


def _fmt(val, dec: int = 1) -> str:
    """Format numbers safely, compacting large magnitudes."""
    if val is None or not np.isfinite(val):
        return "n/a"
    v = float(val)
    if abs(v) >= 1e9:
        return f"{v / 1e9:,.2f}B"
    if abs(v) >= 1e6:
        return f"{v / 1e6:,.2f}M"
    if abs(v) >= 1e5:
        return f"{v / 1e3:,.1f}k"
    return f"{v:,.{dec}f}"


def _delta_calc(now, then) -> tuple[str, str]:
    """Calculate 10-year percentage delta and return (label, css_class)."""
    if now is None or then is None or not np.isfinite(now) or not np.isfinite(then) or then == 0:
        return ("--", "neutral")
    pct = (now / then - 1.0) * 100.0
    arrow = "▲" if pct >= 0 else "▼"
    cls = "good" if pct >= 0 else "bad"
    return (f"{arrow} {abs(pct):.1f}% / 10y", cls)


def _year_chip(year) -> str:
    """Return the exact year a reading came from, or 'no reading'."""
    try:
        y = int(year)
    except (TypeError, ValueError):
        return "no reading"
    return str(y) if y and np.isfinite(year) else "no reading"


def _top_mix(mix, n: int = 2):
    """(text, year) for the biggest n reported sources, or (None, None)."""
    if mix is None or mix.empty:
        return None, None
    top = mix.head(n)
    text = " &bull; ".join(
        f"{html.escape(str(row.source_name))} {row.share_pct:.0f}%" for row in top.itertuples()
    )
    return text, int(mix["calendar_year"].iloc[0])


def _fuel_color(name: str, index: int) -> str:
    """Match a fuel source name to the platform palette."""
    low = str(name).lower()
    for needle, color in FUEL_COLOURS:
        if needle in low:
            return color
    return FALLBACK_RING[index % len(FALLBACK_RING)]


def _latest_paired_losses(hist_sd: pd.DataFrame) -> dict | None:
    """Return same-year primary supply, final consumption, and transformation loss."""
    if hist_sd is None or hist_sd.empty:
        return None
    paired = hist_sd.dropna(
        subset=["total_primary_supply_toe", "total_final_consumption_toe"]
    )
    paired = paired[paired["total_primary_supply_toe"] > 0]
    if paired.empty:
        return None
    row = paired.iloc[-1]
    sup = float(row["total_primary_supply_toe"])
    dem = float(row["total_final_consumption_toe"])
    gap = sup - dem
    return {
        "year": int(row["calendar_year"]),
        "supply_toe": sup,
        "demand_toe": dem,
        "gap_toe": gap,
        "loss_pct": (gap / sup) * 100.0,
    }


def sidebar() -> None:
    """Render the sidebar coverage summary and unit selector for Home."""
    st.sidebar.markdown("""
    <div class="sidebar-brand-card">
        <div class="sbc-title">Pakistan Energy Analytics</div>
        <div class="sbc-sub">National Energy Decision Hub</div>
        <div class="sbc-status"><span class="status-dot"></span> LIVE WAREHOUSE &bull; 5-YR ENGINE</div>
    </div>
    """, unsafe_allow_html=True)

    st.sidebar.markdown('<div class="dsh-side-title">Data Coverage</div>', unsafe_allow_html=True)
    s_f, e_f = get_year_filter()
    hist_label = f"{s_f}–{e_f}"
    fc_label = f"{forecast_start()}–{projection_year()}"
    st.sidebar.markdown(f"""
    <div class="sb-spec-box">
        <div class="sb-spec-row"><span>History</span><b>{hist_label}</b></div>
        <div class="sb-spec-row"><span>Forecasts</span><b>{fc_label}</b></div>
        <div class="sb-spec-row"><span>Data Sources</span><b>5 Authorities</b></div>
        <div class="sb-spec-row"><span>Modules</span><b>10 + WisRule</b></div>
    </div>
    """, unsafe_allow_html=True)

    render_sidebar_unit_slicer(["energy", "electricity", "emission"], in_expander=False)


def render() -> None:
    """Render the landing Home page introducing the platform and live national energy outlook."""
    st.markdown(_HOME_CSS, unsafe_allow_html=True)

    # 1. Data Ingestion
    ov = filter_historical_df(run_query(Q_ENERGY_OVERVIEW))
    ge = filter_historical_df(run_query(Q_ELEC_GEN))
    re = filter_historical_df(run_query(Q_RENEWABLE_ENERGY))
    ps = filter_historical_df(run_query(Q_PRIMARY_SUPPLY))
    ec = filter_historical_df(run_query(Q_ECONOMIC))
    co2 = filter_historical_df(run_query(Q_CO2))
    gas = filter_historical_df(run_query(Q_NATURAL_GAS))

    hist_sd = supply_demand_history(ov)
    hist_co2 = co2_history(ec, co2)
    hist_gen = generation_history(ge)
    mix = fuel_mix_latest(ps)
    snap = headline_snapshot(ov, ge, re, ec, co2)
    rc = record_counts(hist_sd, hist_co2, mix)
    paired_losses = _latest_paired_losses(hist_sd)

    # Units & Timeline
    units = get_units()
    u_energy = units.get("energy", "TOE")
    f_energy = display_factor("energy", u_energy)
    u_elec = units.get("electricity", "GWh")
    f_elec = display_factor("electricity", u_elec)
    u_co2 = units.get("emission", "t")
    f_co2 = display_factor("emission", u_co2)

    s_f, e_f = get_year_filter()
    first_yr = rc.get("first_year") or s_f
    last_yr = rc.get("last_year") or e_f
    n_years = rc.get("n_years") or max(1, int(last_yr) - int(first_yr) + 1)
    fc_start = forecast_start()
    proj_yr = projection_year()

    # 2. Landing Hero Banner (Clearly explains what the project does on first open)
    hero_html = (
        '<div class="home-hero-shell">'
        '<div class="home-hero-grid">'
        '<div>'
        '<div class="hero-kicker-row">'
        '<span class="hero-kicker-pill">Pakistan National Energy Analytics Platform</span>'
        f'<span class="hero-live-pill"><span class="hero-live-dot"></span>{s_f}–{e_f} History &bull; {fc_start}–{proj_yr} Forecast</span>'
        '</div>'
        f'<h1 class="hero-main-title">Pakistan Energy Outlook: <span>History, Forecasts &amp; Policy Decisions</span></h1>'
        '<p class="hero-lead-copy">'
        f'An interactive decision-support platform unifying <b>{n_years} years of national energy data ({first_yr}–{last_yr})</b> '
        f'with a live <b>{LEAD_YEARS}-year forecasting engine ({fc_start}–{proj_yr})</b>. '
        'Explore 10 strategic energy questions covering supply, demand, clean-energy transitions, grid losses, '
        'generation costs, and least-cost dispatch — plus WisRule pattern discovery and live year management.'
        '</p>'
        '<div class="hero-cta-row">'
        '<a href="?nav=q4" target="_self" class="hero-cta-btn hero-cta-primary">Explore Demand Forecast (Q4) &#x2192;</a>'
        '<a href="?nav=q2" target="_self" class="hero-cta-btn hero-cta-secondary">Renewable Scenarios (Q2)</a>'
        '<a href="?nav=q10" target="_self" class="hero-cta-btn hero-cta-secondary">Least-Cost Dispatch (Q10)</a>'
        '<a href="?nav=data_entry" target="_self" class="hero-cta-btn hero-cta-secondary">Manage &amp; Filter Data</a>'
        '</div>'
        '</div>'
        '<div class="hero-scope-panel">'
        '<div class="hero-scope-head">Platform Scope at a Glance</div>'
        '<div class="hero-scope-grid">'
        f'<div class="hero-stat-tile"><div class="hero-stat-label">Reported History</div><div class="hero-stat-val">{s_f}–{e_f}</div><div class="hero-stat-sub">{n_years} calendar years</div></div>'
        f'<div class="hero-stat-tile"><div class="hero-stat-label">{LEAD_YEARS}-Yr Projection</div><div class="hero-stat-val">{fc_start}–{proj_yr}</div><div class="hero-stat-sub">Follows active year</div></div>'
        '<div class="hero-stat-tile"><div class="hero-stat-label">Analysis Suite</div><div class="hero-stat-val">12 Modules</div><div class="hero-stat-sub">Q1–Q10 &bull; WisRule &bull; Data</div></div>'
        '<div class="hero-stat-tile"><div class="hero-stat-label">Trusted Data</div><div class="hero-stat-val">5 Sources</div><div class="hero-stat-sub">HDIP &bull; NEPRA &bull; OGRA &bull; Ember &bull; IMF</div></div>'
        '</div>'
        '</div>'
        '</div>'
        '</div>'
    )
    st.markdown(hero_html, unsafe_allow_html=True)

    # 3. Platform Capabilities Strip (3-step orientation for new visitors)
    cap_html = (
        '<div class="cap-grid">'
        '<div class="cap-card" style="border-top: 3px solid #00A6FB;">'
        '<div>'
        '<div class="cap-top"><h3 class="cap-title">1. Track History &amp; Bottlenecks</h3><span class="cap-step" style="background:rgba(0,166,251,0.14);color:#38BDF8;">Audit</span></div>'
        '<p class="cap-desc">Inspect historical energy balances, fuel dependencies, transmission losses, and operational plant constraints against national policy benchmarks.</p>'
        '</div>'
        '<div class="cap-links" style="color:#38BDF8;">Dashboards: Q1 &bull; Q3 &bull; Q6 &bull; Q9</div>'
        '</div>'
        '<div class="cap-card" style="border-top: 3px solid #10B981;">'
        '<div>'
        f'<div class="cap-top"><h3 class="cap-title">2. Forecast the Next {LEAD_YEARS} Years</h3><span class="cap-step" style="background:rgba(16,185,129,0.14);color:#34D399;">{fc_start}–{proj_yr}</span></div>'
        f'<p class="cap-desc">Model GDP-driven energy demand, electricity supply adequacy, clean-energy pathways, and producer generation bills through {proj_yr}.</p>'
        '</div>'
        '<div class="cap-links" style="color:#34D399;">Dashboards: Q2 &bull; Q4 &bull; Q5 &bull; Q7</div>'
        '</div>'
        '<div class="cap-card" style="border-top: 3px solid #A78BFA;">'
        '<div>'
        '<div class="cap-top"><h3 class="cap-title">3. Optimize, Mine &amp; Manage</h3><span class="cap-step" style="background:rgba(167,139,250,0.14);color:#C4B5FD;">Decide</span></div>'
        '<p class="cap-desc">Optimize power-plant dispatch and sustainability budgets, discover WisRule policy associations, or add and filter annual records live.</p>'
        '</div>'
        '<div class="cap-links" style="color:#C4B5FD;">Modules: Q8 &bull; Q10 &bull; WisRule &bull; Data</div>'
        '</div>'
        '</div>'
    )
    st.markdown(cap_html, unsafe_allow_html=True)

    # 4. Headline National Energy Snapshot (4 Balanced KPI Cards)
    st.markdown(f"""
    <div class="exec-sect-line sect-first">
        <div class="sect-title-left">
            <div class="sect-bar"></div>
            <div>
                <h2>National Energy Snapshot</h2>
                <p>Latest reported figures in the {s_f}–{e_f} window, compared against 10 years prior</p>
            </div>
        </div>
        <div class="sect-badge">At a Glance</div>
    </div>
    """, unsafe_allow_html=True)

    c1, c2, c3, c4 = st.columns(4)

    # Card 1: Primary Supply (TPES)
    with c1:
        sup_now = snap.get("supply_toe")
        sup_then = snap.get("supply_then")
        pill_txt, pill_cls = _delta_calc(sup_now, sup_then)
        val_str = _fmt(sup_now * f_energy if sup_now else None)
        mix_note, mix_year = _top_mix(mix)
        sup_ctx = (f"{mix_note} &bull; {mix_year}" if mix_note else "no reported mix")
        st.markdown(f"""
        <div class="kpi-row-card kpi-card-blue">
            <div class="kpi-row-top">
                <span class="kpi-row-code">[TPES]</span>
                <span class="kpi-row-label">Primary Supply &middot; {_year_chip(snap.get('supply_year'))}</span>
            </div>
            <div class="kpi-row-val">{val_str}<small>{u_energy}</small></div>
            <div class="kpi-row-bottom">
                <span class="kpi-trend-pill {pill_cls}">{pill_txt}</span>
                <span class="kpi-context-note">{sup_ctx}</span>
            </div>
        </div>
        """, unsafe_allow_html=True)

    # Card 2: Final Consumption (TFC)
    with c2:
        dem_now = snap.get("demand_toe")
        dem_then = snap.get("demand_then")
        pill_txt, pill_cls = _delta_calc(dem_now, dem_then)
        val_str = _fmt(dem_now * f_energy if dem_now else None)
        gap_txt = (
            f"Losses: {paired_losses['loss_pct']:.0f}% ({paired_losses['year']})"
            if paired_losses is not None
            else "no supply/use pair to compare"
        )
        st.markdown(f"""
        <div class="kpi-row-card kpi-card-amber">
            <div class="kpi-row-top">
                <span class="kpi-row-code">[TFC]</span>
                <span class="kpi-row-label">Final Consumption &middot; {_year_chip(snap.get('demand_year'))}</span>
            </div>
            <div class="kpi-row-val">{val_str}<small>{u_energy}</small></div>
            <div class="kpi-row-bottom">
                <span class="kpi-trend-pill {pill_cls}">{pill_txt}</span>
                <span class="kpi-context-note">{gap_txt}</span>
            </div>
        </div>
        """, unsafe_allow_html=True)

    # Card 3: Power Generation
    with c3:
        gen_now = snap.get("generation_gwh")
        gen_then = snap.get("generation_then")
        pill_txt, pill_cls = _delta_calc(gen_now, gen_then)
        val_str = _fmt(gen_now * f_elec if gen_now else None)
        re_pct = snap.get("re_share_pct")
        if re_pct is not None and np.isfinite(re_pct):
            clean_txt = f"Clean {re_pct:.0f}% &middot; {_year_chip(snap.get('re_share_year'))}"
            clean_cls = "good"
        else:
            clean_txt, clean_cls = "no clean-share reading", "neutral"
        st.markdown(f"""
        <div class="kpi-row-card kpi-card-green">
            <div class="kpi-row-top">
                <span class="kpi-row-code">[GRID]</span>
                <span class="kpi-row-label">Power Generation &middot; {_year_chip(snap.get('gen_year'))}</span>
            </div>
            <div class="kpi-row-val">{val_str}<small>{u_elec}</small></div>
            <div class="kpi-row-bottom">
                <span class="kpi-trend-pill {clean_cls}">{clean_txt}</span>
                <span class="kpi-context-note">{pill_txt}</span>
            </div>
        </div>
        """, unsafe_allow_html=True)

    # Card 4: Emissions Profile
    with c4:
        co2_now = snap.get("co2_t")
        co2_then = snap.get("co2_then")
        if co2_now and co2_then and co2_then > 0:
            diff_pct = (co2_now / co2_then - 1.0) * 100.0
            arrow = "▲" if diff_pct >= 0 else "▼"
            pill_txt = f"{arrow} {abs(diff_pct):.1f}% / 10y"
            pill_cls = "bad" if diff_pct > 0 else "good"
        else:
            pill_txt, pill_cls = ("--", "neutral")
        val_str = _fmt(co2_now * f_co2 if co2_now else None)
        co2_yr = snap.get("co2_year")
        gen_val = snap.get("generation_gwh")
        if (
            co2_now is not None
            and gen_val
            and np.isfinite(co2_now)
            and np.isfinite(gen_val)
            and gen_val > 0
            and co2_yr == snap.get("gen_year")
        ):
            int_txt = f"{co2_now / gen_val:.2f} tCO₂ per GWh &middot; {_year_chip(co2_yr)}"
        else:
            int_txt = "no same-year emissions/power pair"
        st.markdown(f"""
        <div class="kpi-row-card kpi-card-red">
            <div class="kpi-row-top">
                <span class="kpi-row-code">[CO2]</span>
                <span class="kpi-row-label">Annual Emissions &middot; {_year_chip(co2_yr)}</span>
            </div>
            <div class="kpi-row-val">{val_str}<small>{u_co2}</small></div>
            <div class="kpi-row-bottom">
                <span class="kpi-trend-pill {pill_cls}">{pill_txt}</span>
                <span class="kpi-context-note">{int_txt}</span>
            </div>
        </div>
        """, unsafe_allow_html=True)

    # 5. Policy Alert Strip & Threshold Watchlist
    watchlist = evaluate_policy_alerts(
        overview_df=ov,
        primary_df=ps,
        re_df=re,
        gas_df=gas,
        gen_df=ge,
    )
    all_alerts = watchlist.get("alerts", [])
    red_n = watchlist.get("red_count", 0)
    amber_n = watchlist.get("amber_count", 0)
    green_n = watchlist.get("green_count", 0)

    if all_alerts:
        shell_cls = "has-red" if red_n else ("has-amber" if amber_n else "all-clear")
        pulse_col = "#EF4444" if red_n else ("#F59E0B" if amber_n else "#10B981")
        shown_alerts = (watchlist.get("breached") or all_alerts)[:4]
        cards_html = []
        for al in shown_alerts:
            cards_html.append(
                f'<a href="?nav={al["nav_key"]}" target="_self" class="alert-card-link">'
                f'<div class="alert-card" style="border-left:3px solid {al["color"]};">'
                f'<div class="alert-card-top">'
                f'<span class="alert-card-name">{html.escape(str(al["title"]))}</span>'
                f'<span class="alert-card-yr">{al["year"]}</span>'
                f'</div>'
                f'<div class="alert-card-nums">'
                f'<span class="alert-card-val" style="color:{al["color"]};">{al["actual"]:.1f}%</span>'
                f'<span class="alert-card-target">Target {al["target"]:.1f}%</span>'
                f'</div>'
                f'<div class="alert-card-foot">'
                f'<span class="alert-sev-tag" style="background:{al["bg"]};color:{al["color"]};">{html.escape(str(al["severity"]))}</span>'
                f'<span class="alert-inspect">&#x2192;</span>'
                f'</div>'
                f'</div></a>'
            )

        strip_html = (
            f'<div class="alert-strip-shell {shell_cls}">'
            '<div class="alert-strip-head">'
            '<div class="alert-head-left">'
            f'<span class="alert-pulse" style="background:{pulse_col};box-shadow:0 0 8px {pulse_col};"></span>'
            '<span class="alert-strip-title">Policy Alerts</span>'
            '<div class="alert-counts">'
            f'<span class="alert-pill alert-pill-red">{red_n} Critical</span>'
            f'<span class="alert-pill alert-pill-amber">{amber_n} Watch</span>'
            f'<span class="alert-pill alert-pill-green">{green_n} On Track</span>'
            '</div></div>'
            '</div>'
            f'<div class="alert-grid">{"".join(cards_html)}</div>'
            '</div>'
        )
        st.markdown(strip_html, unsafe_allow_html=True)

    # 6. Complete Platform Directory — Explore All Dashboards
    st.markdown("""
    <div class="exec-sect-line">
        <div class="sect-title-left">
            <div class="sect-bar"></div>
            <div>
                <h2>Explore All Platform Modules</h2>
                <p>All 10 strategic questions, WisRule discovery, and data management — click any card to open</p>
            </div>
        </div>
        <div class="sect-badge">12 Modules</div>
    </div>
    """, unsafe_allow_html=True)

    pillar_labels = [f'{p["short_name"]} ({len(p["keys"])})' for p in PILLARS]
    pillar_filter = st.radio(
        "Filter modules by topic",
        pillar_labels,
        horizontal=True,
        label_visibility="collapsed",
        key="home_pillar_filter",
    )

    pillar_obj = next(p for p in PILLARS if pillar_filter.startswith(p["short_name"]))
    display_keys = pillar_obj["keys"]
    proj_str = str(proj_yr)

    hub_cards_html = []
    for q_key in display_keys:
        meta = dict(QUESTION_METADATA.get(q_key, {}))
        dash_entry = next((d for d in DASHBOARDS if d["key"] == q_key), None)
        if not meta or not dash_entry:
            continue
        desc = (meta.get("strategic_question") or "").replace("2035", proj_str)
        chips_html = "".join(
            f'<span class="hub-chip" style="background: {meta["chip_bg"]}; color: {meta["chip_text"]}; border: 1px solid {meta["border_color"]};">{html.escape(m)}</span>'
            for m in meta["methods"]
        )
        card_bg = (
            f"radial-gradient(circle at 10% 0%, {meta['glow_color']} 0%, transparent 65%), "
            "linear-gradient(150deg, rgba(22, 30, 46, 0.96) 0%, rgba(13, 17, 26, 0.98) 100%)"
        )
        hub_cards_html.append(
            f'<a href="?nav={q_key}" target="_self" class="hub-card-link" title="Open {html.escape(meta["short_title"])}">'
            f'<div class="hub-card" style="background: {card_bg}; border: 1px solid {meta["border_color"]}; border-left: 4px solid {meta["pillar_color"]}; cursor: pointer;">'
            f'<div>'
            f'<div class="hub-top">'
            f'<span class="hub-code" style="background: {meta["glow_color"]}; color: {meta["pillar_color"]}; border: 1px solid {meta["border_color"]};">{meta["code_display"]}</span>'
            f'<span class="hub-pillar-tag" style="color: {meta["pillar_color"]};">{html.escape(meta["pillar"])}</span>'
            f'</div>'
            f'<div class="hub-title">{html.escape(meta["short_title"])}</div>'
            f'<div class="hub-desc">{html.escape(desc)}</div>'
            f'</div>'
            f'<div class="hub-chips">{chips_html}</div>'
            f'<span class="hub-arrow" style="background: {meta["glow_color"]}; color: {meta["pillar_color"]}; border: 1px solid {meta["border_color"]};">&#x2192;</span>'
            f'</div>'
            f'</a>'
        )
    st.markdown(f'<div class="hub-grid">{"".join(hub_cards_html)}</div>', unsafe_allow_html=True)

    # 7. Historical Energy Trends (4 Interactive Tabs)
    st.markdown(f"""
    <div class="exec-sect-line">
        <div class="sect-title-left">
            <div class="sect-bar"></div>
            <div>
                <h2>{n_years}-Year Historical Energy Trends ({first_yr}–{last_yr})</h2>
                <p>How supply, fuel shares, CO₂ emissions, and electricity generation evolved over time</p>
            </div>
        </div>
        <div class="sect-badge">History</div>
    </div>
    """, unsafe_allow_html=True)

    t1, t2, t3, t4 = st.tabs([
        "Supply vs Use",
        "Fuel Mix",
        "Emissions",
        "Power Output",
    ])

    with t1:
        c_left, c_right = st.columns([2.3, 1])
        with c_left:
            fig_sd = visual1_supply_demand(hist_sd, u_energy, f_energy)
            record_chart(
                f"Supply vs Use ({n_years}-Year Trend)",
                fig_sd,
                f"Total primary supply vs final consumption ({u_energy})",
            )
            st.plotly_chart(fig_sd, use_container_width=True, config=_CHART_CONFIG)
        with c_right:
            if paired_losses is not None:
                loss_headline = f"{paired_losses['loss_pct']:.1f}% of supply"
                loss_yr = paired_losses["year"]
                gap_scaled = _fmt(paired_losses["gap_toe"] * f_energy)
                loss_body = (
                    f"In <b>{loss_yr}</b>, <b>{gap_scaled} {u_energy}</b> was lost between primary supply and "
                    "end-use consumption due to thermal power conversion, refining losses, and grid transmission."
                )
            else:
                loss_headline = "No paired reading"
                loss_body = (
                    "Select a wider year range containing both primary supply and final consumption readings "
                    "to measure transformation and grid losses."
                )
            st.markdown(f"""
            <div style="background: linear-gradient(145deg, rgba(0, 166, 251, 0.12) 0%, rgba(13, 22, 38, 0.95) 50%, rgba(10, 16, 26, 0.98) 100%); border: 1px solid rgba(0, 166, 251, 0.3); border-top: 3px solid #00A6FB; border-radius: 8px; padding: 16px; height: 100%; display: flex; flex-direction: column; justify-content: space-between;">
                <div>
                    <div style="font-size: 11px; font-weight: 800; color: #38BDF8; letter-spacing: 0.8px; text-transform: uppercase;">Energy Lost on the Way</div>
                    <div style="font-size: 24px; font-weight: 800; color: #F8FAFC; font-family: 'JetBrains Mono', monospace; margin: 6px 0; text-shadow: 0 0 10px rgba(0,166,251,0.3);">
                        {loss_headline}
                    </div>
                    <p style="color: #CBD5E1; font-size: 11.5px; line-height: 1.6; margin: 0;">
                        {loss_body}
                    </p>
                </div>
                <div style="font-size: 11px; color: #94A3B8; border-top: 1px solid rgba(255,255,255,0.08); padding-top: 10px;">
                    <b style="color: #38BDF8;">Inspect further:</b> Open <a href="?nav=q3" target="_self" style="color:#7DD3FC;text-decoration:none;font-weight:700;">Q3 Target Bottlenecks</a> or <a href="?nav=q6" target="_self" style="color:#7DD3FC;text-decoration:none;font-weight:700;">Q6 Supply Chain</a>.
                </div>
            </div>
            """, unsafe_allow_html=True)

    with t2:
        c_left2, c_right2 = st.columns([1.5, 1.5])
        with c_left2:
            fig_mix = visual2_fuel_donut(mix)
            record_chart("Primary Energy Fuel Mix", fig_mix, "Share of latest primary energy supply by source")
            st.plotly_chart(fig_mix, use_container_width=True, config=_CHART_CONFIG)
        with c_right2:
            if mix is not None and not mix.empty:
                mix_yr = int(mix["calendar_year"].iloc[0])
                mix_rows_html = []
                for idx_m, row in enumerate(mix.itertuples()):
                    col_hex = _fuel_color(row.source_name, idx_m)
                    val_disp = _fmt(float(row.supply_toe) * f_energy)
                    border_css = "border-bottom: 1px solid rgba(255,255,255,0.06);" if idx_m < len(mix) - 1 else ""
                    mix_rows_html.append(
                        f'<div style="display: flex; justify-content: space-between; font-size: 11.5px; {border_css} padding-bottom: 4px;">'
                        f'<span style="color: {col_hex}; font-weight: 600;">{html.escape(str(row.source_name))}</span>'
                        f'<span style="color: #F8FAFC; font-weight: 700; font-family: \'JetBrains Mono\', monospace;">{row.share_pct:.1f}% &bull; {val_disp} {u_energy}</span>'
                        f'</div>'
                    )
                mix_card_body = "".join(mix_rows_html)
                mix_head = f"Where Our Energy Comes From ({mix_yr})"
            else:
                mix_head = "Where Our Energy Comes From"
                mix_card_body = '<p style="color:#94A3B8;font-size:12px;margin:0;">No source-level primary supply rows in the active year filter.</p>'
            st.markdown(
                '<div style="background: linear-gradient(145deg, rgba(16, 185, 129, 0.12) 0%, rgba(14, 28, 22, 0.95) 50%, rgba(9, 18, 14, 0.98) 100%); border: 1px solid rgba(16, 185, 129, 0.3); border-top: 3px solid #10B981; border-radius: 8px; padding: 16px; height: 100%;">'
                f'<div style="font-size: 11px; font-weight: 800; color: #34D399; letter-spacing: 0.8px; text-transform: uppercase; margin-bottom: 10px;">{mix_head}</div>'
                f'<div style="display: flex; flex-direction: column; gap: 7px;">{mix_card_body}</div>'
                '</div>',
                unsafe_allow_html=True,
            )

    with t3:
        fig_co2 = visual3_co2_bars(hist_co2, u_co2, f_co2)
        record_chart("Annual CO2 Emissions Trajectory", fig_co2, f"Territorial CO2 emissions ({u_co2})")
        st.plotly_chart(fig_co2, use_container_width=True, config=_CHART_CONFIG)

    with t4:
        fig_gen = visual4_generation_trajectory(hist_gen, u_elec, f_elec)
        record_chart("Electricity Generation Trajectory", fig_gen, f"Annual grid power generation ({u_elec})")
        st.plotly_chart(fig_gen, use_container_width=True, config=_CHART_CONFIG)

    # Record KPIs, filtered unit-converted datasets, and executive insights for Export PDF
    record_filters({"Scope": f"National Overview ({s_f}–{e_f})"})
    record_kpi(f"Primary Supply ({_year_chip(snap.get('supply_year'))})", _fmt(sup_now * f_energy if sup_now else None), u_energy, _delta_calc(sup_now, sup_then)[0])
    record_kpi(f"Final Consumption ({_year_chip(snap.get('demand_year'))})", _fmt(dem_now * f_energy if dem_now else None), u_energy, _delta_calc(dem_now, dem_then)[0])
    record_kpi(f"Power Generation ({_year_chip(snap.get('gen_year'))})", _fmt(gen_now * f_elec if gen_now else None), u_elec, clean_txt)
    record_kpi(f"Annual Emissions ({_year_chip(co2_yr)})", _fmt(co2_now * f_co2 if co2_now else None), u_co2, int_txt)
    record_table(
        "Supply vs Demand",
        scale_frame(hist_sd, {
            "total_primary_supply_toe": (f"Primary Supply ({u_energy})", f_energy),
            "total_final_consumption_toe": (f"Final Consumption ({u_energy})", f_energy),
            "gap_toe": (f"Transformation & Losses Gap ({u_energy})", f_energy),
        }, {"calendar_year": "Year"}),
        unit_note=u_energy,
    )
    record_table(
        "Latest Fuel Mix",
        scale_frame(mix, {
            "supply_toe": (f"Supply ({u_energy})", f_energy),
            "share_pct": ("Share (%)", 1.0),
        }, {"calendar_year": "Year", "source_name": "Fuel Source"}),
        unit_note=u_energy,
    )
    record_table(
        "CO2 Emissions History",
        scale_frame(hist_co2, {
            "co2_emissions_tonnes": (f"CO2 Emissions ({u_co2})", f_co2),
        }, {"calendar_year": "Year"}),
        unit_note=u_co2,
    )
    record_table(
        "Power Generation",
        scale_frame(hist_gen, {
            "generation_gwh": (f"Generation ({u_elec})", f_elec),
        }, {"calendar_year": "Year"}),
        unit_note=u_elec,
    )
    if all_alerts:
        alerts_df = pd.DataFrame([
            {
                "Metric": a["title"],
                "Year": a["year"],
                "Actual (%)": a["actual"],
                "Benchmark (%)": a["target"],
                "Gap (pp)": a["gap"],
                "Status": a["severity"],
                "Zone": a["zone"].upper(),
                "Source": a["source"],
            }
            for a in all_alerts
        ])
        record_table("Policy Threshold Watchlist", alerts_df, unit_note="% / pp vs benchmark")

    # Compute dynamic mix/loss takeaways for report & summary cards
    gas_oil_pct = None
    solar_wind_pct = None
    if mix is not None and not mix.empty:
        src_l = mix["source_name"].astype(str).str.lower()
        gas_oil_pct = float(mix.loc[src_l.str.contains("gas|oil|petroleum"), "share_pct"].sum())
        solar_wind_pct = float(mix.loc[src_l.str.contains("solar|wind|renewable"), "share_pct"].sum())

    gas_oil_txt = f"{gas_oil_pct:.1f}%" if gas_oil_pct is not None else "most"
    sw_txt = f"{solar_wind_pct:.1f}%" if solar_wind_pct is not None else "a small share"
    loss_txt = f"{paired_losses['loss_pct']:.1f}%" if paired_losses is not None else "roughly a third"

    alert_insights = [
        f"ALERT [{a['zone'].upper()} - {a['severity']}]: {a['title']} ({a['year']}) is {a['summary']}."
        for a in all_alerts if a["zone"] in ("red", "amber")
    ]
    record_insights(alert_insights + [
        f"Gas and oil account for {gas_oil_txt} of primary energy supply; shifting toward domestic renewables reduces foreign-exchange drain.",
        f"Solar and wind represent {sw_txt} of primary supply; scaling toward the 30% clean target lowers LNG import dependency.",
        f"Transformation and T&D losses absorb {loss_txt} of primary energy before end-use, making grid upgrades a high-leverage priority.",
        f"Live 5-year forecasts project forward to {proj_yr} across Q1–Q10; least-cost merit-order dispatch lowers tariff pressure.",
    ])

    # 8. Key Takeaways (Live-grounded Strategic Briefings)
    st.markdown("""
    <div class="exec-sect-line">
        <div class="sect-title-left">
            <div class="sect-bar"></div>
            <div>
                <h2>Key Strategic Takeaways</h2>
                <p>What the national data points to for policy and planning</p>
            </div>
        </div>
        <div class="sect-badge">Summary</div>
    </div>
    """, unsafe_allow_html=True)

    st.markdown(f"""
    <div class="takeaway-grid">
        <div class="takeaway-card tcard-blue">
            <div class="lead-tag">[Risk]</div>
            <h4>Heavy Fossil Fuel Reliance</h4>
            <p>Gas and oil supply {gas_oil_txt} of primary energy. Substituting imported fuels with domestic renewables eases foreign-currency and circular-debt pressure.</p>
        </div>
        <div class="takeaway-card tcard-green">
            <div class="lead-tag">[Clean Target]</div>
            <h4>Untapped Solar &amp; Wind Potential</h4>
            <p>Solar and wind account for {sw_txt} of primary supply. Expanding clean capacity toward policy benchmarks cuts imported LNG bills and CO₂ intensity.</p>
        </div>
        <div class="takeaway-card tcard-amber">
            <div class="lead-tag">[Grid]</div>
            <h4>Losses Absorb Supply</h4>
            <p>About {loss_txt} of primary energy is lost before reaching consumers. Grid modernization and distribution loss reduction offer immediate supply gains.</p>
        </div>
        <div class="takeaway-card tcard-purple">
            <div class="lead-tag">[Horizon {proj_yr}]</div>
            <h4>Least-Cost Dispatch Wins</h4>
            <p>Scheduling plants by marginal cost rather than take-or-pay contracts reduces producer bills through {proj_yr}. Explore the solver in Q10.</p>
        </div>
    </div>
    """, unsafe_allow_html=True)
