#!/usr/bin/env python3
"""
WisRule on energy.db  --  VERSION 3.3 (wise_final_v3.py)
=========================================================================
Changes vs. version 2 (see WisRule_v3_Change_Document.docx):
  A. RECORD-LEVEL CONTEXT (Config.CONTEXT_LEVEL = "record"): every transaction is adjusted with its
     own year's context value instead of the mean of the 10-year interval, which hid abnormal years.
  B. CONTEXT BEFORE THE FREQUENT-ITEMSET STEP (Config.CONTEXT_IN_FREQUENT = True): context-adjusted
     support decides which itemsets are frequent, so a context can add rules, not only remove them.
     The raw floor MIN_SUPPORT_COUNT still applies.
  C. Categorical context per record: utility + Ua x (share of the rule's records that are abnormal);
     missing values are normal.
  D. New numeric contexts: population growth, T&D-loss %, gas-gap %, electricity-import %, with
     normal ranges estimated as mean +/- 1 SD when no expert range is given.
  E. (v3.2) Context behaviour is fixed to v3; the earlier --legacy-v2 switch was removed.

Version 2 changes vs. wise_final_corrected.py:
(found by analysing a real run: 2,913 "rules" that were
really ONE fact -- 19 trending indicators were all "High" in 2016-2018):
  1. EQUIVALENT ITEMS ARE COLLAPSED  (Config.COLLAPSE_EQUIVALENT_ITEMS): items that cover exactly
     the same rows of a slice are one item; each rule reports how many equivalent rules it stands for.
  2. DETRENDING (Config.DETREND = "yoy" | "linear" | "none"): Low/Mid/High describe the year-on-year
     CHANGE (or the residual from a linear trend) instead of the level, so "High" no longer means "late".
  3. Config.N_LEVELS = 3 (terciles) or 2 (below/above median) -- 2 is safer on ~10-row slices.
  4. All national columns (incl. der_* ratios and CO2) are now mined (the v1 loop skipped them).
  5. Report heading no longer says "in every slice" when coverage < 100 %; rules are also exported to
     a CSV that wisrule_cluster.py can cluster.
Implements the two algorithms of Khan & Shaheen (2022), "WisRule: First
cognitive algorithm of wise association rule mining" (J. Inf. Sci.):

  Algorithm 1 : CATEGORICAL context  -> context adjusts the item UTILITY
                (U = Ui +/- Ua, Procedure adjustUtility)
  Algorithm 2 : NUMERIC context      -> context adjusts the SUPPORT
                (Procedure Supp_context, eqs. 8-11 / Table 1)

Both algorithms mine POSITIVE and NEGATIVE rules, both use UPII (eq. 15),
WisVal (eq. 17) and iWisVal (eq. 19), and both finish by INTERSECTING the
rulesets of every time interval x location (the paper's definition of a
"wise rule").

Data model
----------
One transaction = one (calendar_year, location) pair.
  * location items : the location's own consumption level (province GWh, or
                     sector GWh / BCF), bucketed Low/Mid/High WITHIN that
                     location (so the item varies inside a slice).
  * national items : year-level indicators (generation mix, losses, gas gap,
                     GDP growth, CO2 ...) bucketed Low/Mid/High over all years,
                     joined to every location row of that year.
Time   = fixed-width year groups (Config.YEAR_GROUP_SIZE).
Location = province  or  sector.

Usage
-----
  python wise_final_v3.py                 # plain-language questions (Enter = default at every question)
  python wise_final_v3.py --time all --context gdp_growth_rate --province all
  python wise_final_v3.py --batch --province Punjab --context gdp_growth_rate --validate
  python wise_final_v3.py --batch --design all --context all --supports 0.10,0.20 --validate
  python wise_final_v3.py --design E --flagged AJK,Balochistan --ua 0.10 --batch --validate
  python wise_final_v3.py --selftest           # checks the paper's worked example

Version 3.3 (fixed settings + plain-language questions)
  FIXED (in Config, not asked): v3 context behaviour (record level, used in the frequent-itemset
  step), per-context item set, year-on-year change (yoy), 2 levels (Low/High), at most 3 items per
  itemset, minimum interest 0.01, minimum UPII 0.10, minimum utility 0.70, double-check off
  (use --validate to switch it on), at least 5 years per group, a rule must occur
  in at least 3 years, equivalent items not collapsed.
  ASKED (plain questions): years per period, which years, which province (Punjab, Sindh, KPK,
  Balochistan, AJK or all; sectors were removed from the menu because they give no usable rules --
  the hidden option --location sector still reproduces them), grouping (design A-F; only asked
  when all provinces are chosen, one province is grouped by time period), background
  condition (context), special cases and extra weight (design E), "How common must
  a rule be?" (support), "How reliable must the rule be?" (confidence), "Must the rule be true in every
  group?" (coverage).
  Variables carry readable names (e.g. province_electricity_consumption); Config.VARIABLE_INFO
  explains each one and the report has a glossary. Outputs: _rules.csv (with a plain-words column),
  _summary.csv (one row per run) and a Word report.
"""

import argparse
import itertools
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import datetime

import numpy as np
import pandas as pd

try:
    from docx import Document
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.section import WD_ORIENT
    from docx.shared import Cm, Pt
    HAVE_DOCX = True
except ImportError:                                  # fall back to CSV
    HAVE_DOCX = False

popcount = int.bit_count if hasattr(int, "bit_count") else (lambda x: bin(x).count("1"))
EPS = 1e-9

try:
    from scipy.stats import fisher_exact
    from functools import lru_cache

    @lru_cache(maxsize=None)
    def _fisher_p(a, b, c, d):
        return fisher_exact([[a, b], [c, d]], alternative="greater")[1]
except ImportError:                                   # scipy missing -> test disabled
    _fisher_p = None


# =============================================================================
# SECTION 1: CONFIGURATION
# =============================================================================
class Config:
    DB_PATH = "energy.db"
    OUT_DIR = "."

    # ---- TIME factor ---------------------------------------------------------
    YEAR_GROUP_SIZE = 10         # 1999-2025 -> T1=1999-2008, T2=2009-2018, T3=2019-2025
                                 # (annual data: short intervals leave very few rows per slice)
    MIN_ROWS_PER_SLICE = 5       # FIXED: a (time x location) slice needs >= this many rows

    # ---- Thresholds (ms, mc, mi, mu in the paper) ---------------------------
    MIN_SUPPORT        = 0.20    # ms  (asked: "How common must a rule be to matter?")
    MIN_SUPPORT_COUNT  = 3       # FIXED: absolute floor, itemset must occur in >= 3 rows (years)
    MIN_CONFIDENCE     = 0.75    # mc  (asked: "How reliable must the rule be?")
    MIN_INTEREST       = 0.01    # FIXED: mi
    MIN_UPII           = 0.10    # FIXED: mu in eq. (17), threshold on UPII
    MIN_UTILITY        = 0.70    # FIXED: minimum average utility (expert importance) of a rule's variables
    MAX_ITEMSET_SIZE   = 3       # FIXED: Apriori level-wise candidate generation up to k
    MAX_FISHER_P       = None    # e.g. 0.05: keep a rule only if a one-sided Fisher exact test of
                                 # "A and B occur together more than chance" has p <= this value.
                                 # Small slices (9 rows) otherwise produce many perfect-looking rules.
    BUCKET_WITHIN_TIME_GROUP = True   # Low/Mid/High computed inside each time interval
    DETREND = "yoy"              # FIXED. "yoy"    : items describe the year-on-year change
                                 # "linear" : items describe the residual from a linear trend
                                 # "none"   : items describe the raw level (trend dominates!)
    N_LEVELS = 2                 # FIXED. 2 = Low/High around the median (paper setting; 6-10-row slices)
                                 # 3 = Low/Mid/High terciles -> too few rows per item, max coverage 0.27
    COLLAPSE_EQUIVALENT_ITEMS = False  # FIXED. True merges items with identical rows in a slice, but the chosen
                                       # representative differs between slices and breaks the intersection
    MAX_ALIASES_SHOWN = 4
    REQUIRE_LOCATION_ITEM = True # a rule must contain >= 1 location-level item (LOCATION_VARS),
                                 # otherwise national-only rules repeat identically in every
                                 # location and the location intersection means nothing

    # ---- Intersection over time x location -----------------------------------
    MIN_COVERAGE     = 0.60      # asked: "Must the rule be true in every ...?" paper setting: rule valid in >= 60 % of time x location slices
                                 # (1.0 = strict "every slice" definition: 0 rules on this data)
    PARTIAL_COVERAGE = 0.60      # extra table: rules valid in >= 60 % of slices
    MAX_PARTIAL_ROWS = 25

    # ---- UTILITY factor: expert weights per VARIABLE (0..1) ------------------
    # Replace with the weights your domain expert gives you.
    ITEM_UTILITY = {
        "renewable_capacity": 0.75, "solar_generation": 0.80, "wind_generation": 0.80,
        "hydro_generation": 0.85, "coal_power_generation": 0.90, "gas_power_generation": 0.85,
        "nuclear_generation": 0.70, "hydro_share_of_generation": 0.85,
        "solar_share_of_generation": 0.80, "wind_share_of_generation": 0.80, "electricity_demand": 0.90,
        "total_energy_supply": 0.85, "total_energy_consumption": 0.85,
        "energy_supply_gap": 0.95, "total_energy_losses": 0.90,
        "energy_savings_rate": 0.80, "transmission_distribution_losses": 0.90,
        "installed_power_capacity": 0.75, "national_electricity_generation": 0.85,
        "electricity_imports": 0.90, "national_electricity_consumption": 0.85,
        "gas_production": 0.85, "gas_consumption": 0.85, "gas_shortfall": 0.95,
        "lng_imports": 0.90, "gdp_growth_rate": 0.70, "co2_emissions": 0.80,
        "grid_loss_rate": 0.90, "gas_shortfall_rate": 0.95, "electricity_import_share": 0.90,
        "province_electricity_consumption": 0.80, "sector_electricity_consumption": 0.80, "sector_gas_consumption": 0.80,
    }
    DEFAULT_UTILITY = 0.50
    ITEM_SET = "per-context"     # FIXED: only the chosen context variable is removed from the items

    # ---- Plain-language description and unit of every variable (report glossary) --------
    VARIABLE_INFO = {
        "province_electricity_consumption": ("electricity consumed in the province", "GWh"),
        "sector_electricity_consumption":   ("electricity consumed by the sector", "GWh"),
        "sector_gas_consumption":           ("natural gas consumed by the sector", "billion cubic feet"),
        "national_electricity_generation":  ("electricity generated in Pakistan", "GWh"),
        "national_electricity_consumption": ("electricity consumed in Pakistan", "GWh"),
        "electricity_imports":              ("electricity imported", "GWh"),
        "installed_power_capacity":         ("installed power-plant capacity", "MW"),
        "transmission_distribution_losses": ("electricity lost in transmission and distribution", "GWh"),
        "electricity_demand":               ("electricity demand", "GWh"),
        "hydro_generation":                 ("electricity from hydropower", "GWh"),
        "solar_generation":                 ("electricity from solar", "GWh"),
        "wind_generation":                  ("electricity from wind", "GWh"),
        "nuclear_generation":               ("electricity from nuclear plants", "GWh"),
        "coal_power_generation":            ("electricity from coal", "GWh"),
        "gas_power_generation":             ("electricity from gas", "GWh"),
        "renewable_capacity":               ("installed renewable capacity", "MW"),
        "hydro_share_of_generation":        ("hydropower share of generation", "%"),
        "solar_share_of_generation":        ("solar share of generation", "%"),
        "wind_share_of_generation":         ("wind share of generation", "%"),
        "gas_production":                   ("domestic natural gas production", "billion cubic feet"),
        "gas_consumption":                  ("natural gas consumed in Pakistan", "billion cubic feet"),
        "gas_shortfall":                    ("gas consumption minus production", "billion cubic feet"),
        "lng_imports":                      ("imported liquefied natural gas", "billion cubic feet"),
        "total_energy_supply":              ("total primary energy supply", "tonnes of oil equivalent"),
        "total_energy_consumption":         ("total final energy consumption", "tonnes of oil equivalent"),
        "energy_supply_gap":                ("energy supply minus final consumption", "tonnes of oil equivalent"),
        "total_energy_losses":              ("total energy losses", "tonnes of oil equivalent"),
        "energy_savings_rate":              ("energy savings", "%"),
        "sustainability_rating":            ("sustainability class of the year", "category"),
        "gdp_growth_rate":                  ("economic (GDP) growth", "%"),
        "population_growth_rate":           ("population growth", "%"),
        "co2_emissions":                    ("CO2 emissions", "tonnes"),
        "grid_loss_rate":                   ("grid losses as a share of generation", "%"),
        "gas_shortfall_rate":               ("gas shortfall as a share of gas consumption", "%"),
        "electricity_import_share":         ("imports as a share of electricity consumption", "%"),
    }

    # ---- CONTEXT factor -------------------------------------------------------
    # Algorithm 2 (numeric): normal range [lo, hi] per context variable.
    # lo/hi = None -> normal range estimated from the data as mean +/- CONTEXT_AUTO_SD x SD
    # over all years (a placeholder until an expert supplies the range).
    NUMERIC_CONTEXTS = {
        "gdp_growth_rate":  dict(lo=2.0,  hi=6.0),
        "hydro_share_of_generation":  dict(lo=22.0, hi=32.0),
        "energy_savings_rate":      dict(lo=6.0,  hi=9.0),
        "population_growth_rate":  dict(lo=None, hi=None),   # v3: population growth (%)
        "grid_loss_rate":     dict(lo=None, hi=None),   # v3: T&D losses / generation (%)
        "gas_shortfall_rate":     dict(lo=None, hi=None),   # v3: gas gap / gas consumption (%)
        "electricity_import_share": dict(lo=None, hi=None),   # v3: electricity imports / consumption (%)
    }
    CONTEXT_AUTO_SD = 1.0
    # variables loaded only as context (never mined as items), so the item set equals v2
    CONTEXT_ONLY_VARS = {"population_growth_rate"}
    # ---- v3 context switches ---------------------------------------------------
    # "record"  : each transaction is adjusted with ITS OWN year's context value (v3)
    # "interval": one context value per slice = mean of the interval (v2 behaviour)
    CONTEXT_LEVEL = "record"           # FIXED (v3)
    # True : context-adjusted support is used when deciding which itemsets are frequent (v3),
    #        so a favourable context can add rules as well as remove them
    # False: frequent itemsets from raw counts, context applied afterwards (v2 behaviour)
    CONTEXT_IN_FREQUENT = True         # FIXED (v3)
    # Algorithm 1 (categorical): abnormal value + utility adjustment Ua (U = Ui +/- Ua)
    CATEGORICAL_CONTEXTS = {
        "sustainability_rating": dict(abnormal="Unsustainable", ua=0.10, sign=+1),
    }
    # Safety cap on the percentage difference of eqs. (8)-(11). The paper's
    # formula is unbounded when the context value is close to 0; set to None
    # for the literal paper formula.
    CONTEXT_CAP_PCT = 50.0
    # A time interval counts as "abnormal" when at least this share of its years carry the
    # abnormal category (a plain mode would hide ties, e.g. 4 vs 4 years).
    CATEGORICAL_ABNORMAL_SHARE = 0.50


# =============================================================================
# SECTION 2: LOAD energy.db
# =============================================================================
# (table, column, variable name used in items)
NATIONAL_SPEC = [
    ("fact_renewable_energy", "capacity_mw",              "renewable_capacity"),
    ("fact_renewable_energy", "gen_solar_gwh",            "solar_generation"),
    ("fact_renewable_energy", "gen_wind_gwh",             "wind_generation"),
    ("fact_renewable_energy", "gen_hydro_gwh",            "hydro_generation"),
    ("fact_renewable_energy", "gen_coal_gwh",             "coal_power_generation"),
    ("fact_renewable_energy", "gen_gas_gwh",              "gas_power_generation"),
    ("fact_renewable_energy", "gen_nuclear_gwh",          "nuclear_generation"),
    ("fact_renewable_energy", "share_hydro_pct",          "hydro_share_of_generation"),
    ("fact_renewable_energy", "share_solar_pct",          "solar_share_of_generation"),
    ("fact_renewable_energy", "share_wind_pct",           "wind_share_of_generation"),
    ("fact_renewable_energy", "demand_gwh",               "electricity_demand"),
    ("fact_energy_overview",  "total_primary_supply_toe",    "total_energy_supply"),
    ("fact_energy_overview",  "total_final_consumption_toe", "total_energy_consumption"),
    ("fact_energy_overview",  "supply_consumption_gap_toe",  "energy_supply_gap"),
    ("fact_energy_overview",  "total_losses_toe",            "total_energy_losses"),
    ("fact_energy_overview",  "savings_pct",                 "energy_savings_rate"),
    ("fact_energy_overview",  "sustainability_class",        "sustainability_rating"),  # categorical
    ("fact_td_losses",        "td_losses_gwh",            "transmission_distribution_losses"),
    ("fact_elec_generation",  "installed_capacity_mw",    "installed_power_capacity"),
    ("fact_elec_generation",  "generation_gwh",           "national_electricity_generation"),
    ("fact_elec_generation",  "imports_gwh",              "electricity_imports"),
    ("fact_elec_generation",  "consumption_gwh",          "national_electricity_consumption"),
    ("fact_natural_gas",      "production_bcf",           "gas_production"),
    ("fact_natural_gas",      "consumption_bcf",          "gas_consumption"),
    ("fact_natural_gas",      "gap_bcf",                  "gas_shortfall"),
    ("fact_lng_imports",      "imports_bcf",              "lng_imports"),
    ("fact_economic_indicators", "gdp_growth_pct",        "gdp_growth_rate"),
]
CATEGORICAL_VARS = {"sustainability_rating"}
# location-level variables (one value per province / sector and year); every rule must contain one
LOCATION_VARS = {"province_electricity_consumption", "sector_electricity_consumption", "sector_gas_consumption"}


def item_variable(item):
    """'province_electricity_consumption:change=High' -> 'province_electricity_consumption'."""
    return item.split("=")[0].split(":")[0]


def is_location_item(item):
    return item_variable(item) in LOCATION_VARS


_LEVEL_TEXT = {
    ":change":   {"High": "grows faster than usual", "Low": "grows slower than usual (or falls)",
                  "Mid": "grows at about its usual pace"},
    ":vs_trend": {"High": "is above its long-term trend", "Low": "is below its long-term trend",
                  "Mid": "is close to its long-term trend"},
    "":          {"High": "is high", "Low": "is low", "Mid": "is medium"},
}
_NEG_TEXT = {
    ":change":   {"High": "does not grow faster than usual", "Low": "does not grow slower than usual",
                  "Mid": "does not grow at its usual pace"},
    ":vs_trend": {"High": "is not above its trend", "Low": "is not below its trend",
                  "Mid": "is not close to its trend"},
    "":          {"High": "is not high", "Low": "is not low", "Mid": "is not medium"},
}


def describe_item(item, negated=False):
    """'province_electricity_consumption:change=Low' -> 'province electricity consumption grows slower
    than usual (or falls)'. 'Usual' = the median change of that variable in the same time period."""
    head, level = item.split("=", 1)
    var = item_variable(item)
    suf = head[len(var):]
    table = (_NEG_TEXT if negated else _LEVEL_TEXT).get(suf, _LEVEL_TEXT[""])
    return f"{var.replace('_', ' ')} {table.get(level, ('is not ' if negated else 'is ') + level)}"


def describe_rule(r):
    """Plain-English sentence for a rule dict (keys ante, cons, neg_a, neg_c)."""
    if r["neg_a"]:
        a = describe_item(r["ante"][0], True) if len(r["ante"]) == 1 else \
            "not (" + " and ".join(describe_item(i) for i in r["ante"]) + ")"
    else:
        a = " and ".join(describe_item(i) for i in r["ante"])
    if r["neg_c"]:
        b = describe_item(r["cons"][0], True) if len(r["cons"]) == 1 else \
            "not (" + " and ".join(describe_item(i) for i in r["cons"]) + ")"
    else:
        b = " and ".join(describe_item(i) for i in r["cons"])
    return f"When {a}, {b}."


def connect():
    if not os.path.exists(Config.DB_PATH):
        raise FileNotFoundError(f"Cannot find {Config.DB_PATH}")
    return sqlite3.connect(Config.DB_PATH)


def resolve_context_ranges(nat):
    """Fill lo/hi = None with mean +/- CONTEXT_AUTO_SD x SD of the yearly series (v3)."""
    for name, cfg in Config.NUMERIC_CONTEXTS.items():
        if cfg.get("auto") or cfg["lo"] is None or cfg["hi"] is None:
            v = pd.to_numeric(nat.get(name), errors="coerce").dropna() if name in nat else pd.Series(dtype=float)
            if len(v) < 3:
                cfg.update(lo=-np.inf, hi=np.inf, auto=True)
                continue
            m, sd = v.mean(), v.std()
            cfg.update(lo=round(float(m - Config.CONTEXT_AUTO_SD * sd), 3),
                       hi=round(float(m + Config.CONTEXT_AUTO_SD * sd), 3), auto=True)


def load_data(conn):
    yr = pd.read_sql("SELECT year_id, calendar_year FROM dim_year", conn)

    # ---- national, year-level table ------------------------------------------
    cols = {}
    for table, col, name in NATIONAL_SPEC:
        d = pd.read_sql(f"SELECT year_id, {col} FROM {table}", conn)
        d = d.merge(yr, on="year_id").set_index("calendar_year")[col]
        cols[name] = d
    co2 = pd.read_sql("SELECT calendar_year, co2_emissions_t FROM fact_co2_emissions", conn)
    cols["co2_emissions"] = co2.set_index("calendar_year")["co2_emissions_t"]
    nat = pd.DataFrame(cols).sort_index()
    nat.index.name = "calendar_year"

    # derived ratios (less trend-driven than raw levels)
    nat["grid_loss_rate"]     = nat.transmission_distribution_losses / nat.national_electricity_generation * 100
    nat["gas_shortfall_rate"]     = nat.gas_shortfall / nat.gas_consumption * 100
    nat["electricity_import_share"] = nat.electricity_imports / nat.national_electricity_consumption * 100
    # v3: population growth (context candidate; population itself is a pure trend)
    pop = pd.read_sql("SELECT calendar_year, population FROM fact_economic_indicators", conn)
    pop = pop.drop_duplicates("calendar_year").set_index("calendar_year")["population"].sort_index()
    nat["population_growth_rate"] = pop.pct_change(fill_method=None).reindex(nat.index) * 100
    resolve_context_ranges(nat)

    # ---- location-level tables -----------------------------------------------
    prov = pd.read_sql(
        "SELECT f.year_id, p.province_name AS location, f.consumption_gwh AS province_electricity_consumption "
        "FROM fact_elec_province_consumption f JOIN dim_province p USING(province_id)", conn
    ).merge(yr, on="year_id").drop(columns="year_id")

    esec = pd.read_sql(
        "SELECT f.year_id, s.sector_name AS location, f.consumption_gwh AS sector_electricity_consumption "
        "FROM fact_elec_sector_consumption f JOIN dim_sector s USING(sector_id)", conn
    ).merge(yr, on="year_id").drop(columns="year_id")
    gsec = pd.read_sql(
        "SELECT f.year_id, s.sector_name AS location, f.consumption_bcf AS sector_gas_consumption "
        "FROM fact_gas_sector_consumption f JOIN dim_sector s USING(sector_id)", conn
    ).merge(yr, on="year_id").drop(columns="year_id")
    sector = esec.merge(gsec, on=["calendar_year", "location"], how="outer")

    return dict(nat=nat, province=prov, sector=sector,
                years=(int(yr.calendar_year.min()), int(yr.calendar_year.max())))


# =============================================================================
# SECTION 3: DISCRETISATION -> BINARY ITEMS, TIME GROUPS
# =============================================================================
def tercile(series, n_levels=None):
    """Low/Mid/High (or Low/High) by quantiles; ties collapse bins instead of being split arbitrarily."""
    n_levels = n_levels or Config.N_LEVELS
    s = pd.to_numeric(series, errors="coerce")
    v = s.dropna()
    if len(v) < 6 or v.nunique() < 2:
        return pd.Series(np.nan, index=series.index, dtype=object)
    edges = np.unique(v.quantile(np.linspace(0, 1, n_levels + 1)).values)
    k = len(edges) - 1
    labels = {3: ["Low", "Mid", "High"], 2: ["Low", "High"]}.get(k)
    if labels is None:
        return pd.Series(np.nan, index=series.index, dtype=object)
    return pd.cut(s, bins=edges, include_lowest=True, labels=labels).astype(object)


SUFFIX = {"none": "", "yoy": ":change", "linear": ":vs_trend"}


def detrend(series, how):
    """series is indexed by calendar_year. Returns a series on the same index."""
    s = pd.to_numeric(series, errors="coerce")
    if how == "none":
        return s
    if how == "yoy":                                  # growth in % (levels) or difference (rates/negatives)
        v = s.dropna()
        if len(v) and (v > 0).all():
            return s.pct_change(fill_method=None) * 100
        return s.diff()
    if how == "linear":                               # residual from a straight-line trend
        v = s.dropna()
        if len(v) < 4:
            return pd.Series(np.nan, index=s.index)
        k, b0 = np.polyfit(v.index.values.astype(float), v.values, 1)
        return s - (k * s.index.values.astype(float) + b0)
    raise ValueError(how)


def to_items(df, var, level_series):
    """Add one boolean column per level: 'var=Level'."""
    for lab in level_series.dropna().unique():
        df[f"{var}={lab}"] = (level_series == lab)


def make_time_groups(min_y, max_y):
    groups, idx, start = {}, 1, min_y
    while start <= max_y:
        end = start + Config.YEAR_GROUP_SIZE - 1
        groups[f"T{idx}"] = (start, min(end, max_y))
        idx, start = idx + 1, end + 1
    return groups


def year_to_group(y, groups):
    for lbl, (s, e) in groups.items():
        if s <= y <= e:
            return lbl
    return None


def build_transactions(data, loc_mode, time_groups, exclude_var=None):
    """Return (transactions DataFrame, item_cols). One row per (year, location).

    1. Every series is DETRENDED first (Config.DETREND) -- otherwise all trending indicators are
       "High" in the same late years and every pair of them becomes a perfect rule.
    2. Low/Mid/High levels are then computed INSIDE each time interval.
    Item names carry a suffix (":chg" / ":res") so the report shows what the level refers to.
    """
    suf = SUFFIX[Config.DETREND]
    raw_nat = data["nat"]
    nat_vars = [c for c in raw_nat.columns if c not in CATEGORICAL_VARS and c != exclude_var
                and c not in Config.CONTEXT_ONLY_VARS]
    nat_x = pd.DataFrame({c: detrend(raw_nat[c], Config.DETREND) for c in nat_vars})
    nat_x["time_group"] = [year_to_group(y, time_groups) for y in nat_x.index]

    loc = data[loc_mode].copy().sort_values(["location", "calendar_year"]).reset_index(drop=True)
    loc_vars = [c for c in loc.columns if c in LOCATION_VARS]
    for v in loc_vars:
        out = pd.Series(np.nan, index=loc.index)
        for _, g in loc.groupby("location"):
            ser = pd.Series(g[v].values, index=g.calendar_year.values)
            out.loc[g.index] = detrend(ser, Config.DETREND).values
        loc[v + "__d"] = out
    dcols = [v + "__d" for v in loc_vars]
    loc = loc.dropna(subset=dcols, how="all")
    loc["time_group"] = loc.calendar_year.apply(lambda y: year_to_group(y, time_groups))
    loc = loc.dropna(subset=["time_group"]).reset_index(drop=True)

    scope_loc = (["location", "time_group"] if Config.BUCKET_WITHIN_TIME_GROUP else ["location"])
    items = loc[["calendar_year", "location", "time_group"]].copy()
    for v in loc_vars:
        lv = loc.groupby(scope_loc)[v + "__d"].transform(tercile)
        to_items(items, v + suf, lv)

    nat_items = pd.DataFrame(index=nat_x.index)
    for name in nat_vars:
        lv = (nat_x.groupby("time_group")[name].transform(tercile)
              if Config.BUCKET_WITHIN_TIME_GROUP else tercile(nat_x[name]))
        to_items(nat_items, name + suf, lv)
    nat_items = nat_items.reset_index()

    trans = items.merge(nat_items, on="calendar_year", how="left")

    # context columns: RAW values (never detrended), kept separate from items
    ctx_cols = list(Config.NUMERIC_CONTEXTS) + list(Config.CATEGORICAL_CONTEXTS)
    ctx = raw_nat[ctx_cols].reset_index().rename(columns={c: f"ctx::{c}" for c in ctx_cols})
    trans = trans.merge(ctx, on="calendar_year", how="left")

    item_cols = [c for c in trans.columns if "=" in c and not c.startswith("ctx::")]
    trans[item_cols] = trans[item_cols].fillna(False).astype(bool)
    return trans, item_cols


# =============================================================================
# SECTION 4: MEASURES  (support, confidence, interest, utility, UPII, WisVal)
# =============================================================================
def item_utility(item):
    var = item.split("=")[0].split(":")[0]          # drop the ":chg" / ":res" suffix
    return Config.ITEM_UTILITY.get(var, Config.DEFAULT_UTILITY)


def itemset_utility(items):
    return float(np.mean([item_utility(i) for i in items]))


def upii(uP, sP, uQ, sQ, uPQ, sPQ):
    """Utility of Potentially Interesting Itemsets, eq. (15).

    Implemented as in the paper's worked example (Sect. 4.2.1), which reproduces
    UPII = 0.553:   (U(AB)S(AB) - U(A)S(A)U(B)S(B)) / (U(A)S(A)(1 - U(B)S(B))).
    The printed eq. (15) writes Supp(A) where the example uses U(B)Supp(B).
    """
    a, b = uP * sP, uQ * sQ
    den = a * (1.0 - b)
    if den <= 1e-12:
        return 0.0
    return (uPQ * sPQ - a * b) / den


def wisval(supp, conf, interest, upii_val, ms, mc, mi, mu):
    """Eq. (17).  The ratio equals 1 iff all four measures reach their thresholds."""
    num = supp + conf + interest + upii_val - (ms + mc + mi + mu) + 1.0
    den = (abs(supp - ms) + abs(conf - mc) + abs(interest - mi) + abs(upii_val - mu) + 1.0)
    return num / den


def iwisval(wv, sA, sB, ms):
    """Eq. (19).  Equals 2 iff WisVal == 1 and both antecedent/consequent items are frequent."""
    return wv + (sA + sB - 2 * ms + 1.0) / (abs(sA - ms) + abs(sB - ms) + 1.0)


# =============================================================================
# SECTION 5: CONTEXT HANDLERS
# =============================================================================
def _mask_index(mask, n):
    """Row positions (0..n-1) whose bit is set in mask."""
    return np.fromiter((i for i in range(n) if (mask >> i) & 1), dtype=int)


class NoContext:
    label = "none"
    adjusts_support = False

    def __init__(self, n=0):
        self.n = n

    def wsupport(self, mask, is_positive=True):
        return popcount(mask) / max(self.n, 1)

    def support(self, s, is_positive, mask=None):
        return s, "no context"

    def utility(self, u, mask=None):
        return u


class NumericContext:
    """Algorithm 2 -- Procedure Supp_context, eqs. (8)-(11), Table 1.

    v3: the context is a WEIGHT PER RECORD.  For a record whose context value c is above
    the normal range [lo, hi], d = (c - hi) * 100 / |c| (eq. 8/9); below it,
    d = (lo - c) * 100 / |c| (eq. 10/11); d is capped at Config.CONTEXT_CAP_PCT.
        positive rules :  w = 1 - d/100 (c > hi)   or   1 + d/100 (c < lo)
        negative rules :  w = 1 + d/100 (c > hi)   or   1 - d/100 (c < lo)
    The context-adjusted support of an itemset / rule is  sum(w over its records) / n.
      Config.CONTEXT_LEVEL = "record"   : every record uses its own year's value (v3 default)
      Config.CONTEXT_LEVEL = "interval" : every record uses the mean of the slice (v2 behaviour,
                                          gives exactly s * (1 -/+ d/100) as before)
    """
    adjusts_support = True

    def __init__(self, name, values, lo, hi):
        v = np.atleast_1d(np.asarray(values, dtype=float))
        self.label, self.lo, self.hi, self.n = name, lo, hi, len(v)
        if Config.CONTEXT_LEVEL == "interval":
            m = np.nanmean(v) if np.isfinite(v).any() else np.nan
            v = np.full(len(v), m)
        self.values = v
        safe = np.where(np.abs(v) < 1e-9, np.nan, np.abs(v))
        d_hi = np.nan_to_num(np.clip(v - hi, 0, None) * 100.0 / safe)
        d_lo = np.nan_to_num(np.clip(lo - v, 0, None) * 100.0 / safe)
        if Config.CONTEXT_CAP_PCT is not None:
            d_hi, d_lo = np.minimum(d_hi, Config.CONTEXT_CAP_PCT), np.minimum(d_lo, Config.CONTEXT_CAP_PCT)
        self.w_pos = np.clip(1 - d_hi / 100 + d_lo / 100, 0, None)
        self.w_neg = np.clip(1 + d_hi / 100 - d_lo / 100, 0, None)
        self.n_abnormal = int(np.sum((v > hi) | (v < lo)))

    def wsupport(self, mask, is_positive=True):
        w = self.w_pos if is_positive else self.w_neg
        idx = _mask_index(mask, self.n)
        return float(w[idx].sum() / max(self.n, 1)) if len(idx) else 0.0

    def support(self, s, is_positive, mask=None):
        if not np.isfinite(self.values).any():
            return s, "context unavailable"
        if mask is None:                                # no record information: slice mean weight
            w = self.w_pos if is_positive else self.w_neg
            return float(np.clip(s * w.mean(), 0, 1)), "slice mean weight"
        new = float(np.clip(self.wsupport(mask, is_positive), 0, 1))
        if self.n_abnormal == 0:
            return new, "context normal"
        if Config.CONTEXT_LEVEL == "interval":
            c = self.values[0]
            side = "> " + str(self.hi) if c > self.hi else "< " + str(self.lo)
            return new, f"{c:.2f} {side} -> supp x{new / s if s else 1:.2f}"
        return new, (f"{self.n_abnormal}/{self.n} abnormal years -> supp x{new / s if s else 1:.2f}")

    def utility(self, u, mask=None):
        return u


class CategoricalContext:
    """Algorithm 1 -- Procedure adjustUtility:  U = Ui +/- Ua when context is abnormal.

    v3: with Config.CONTEXT_LEVEL = "record" each record is abnormal or not on its own, and a
    rule's utility is raised (or lowered) by Ua x (share of the rule's records that are abnormal).
    With "interval" the whole slice is abnormal when >= CATEGORICAL_ABNORMAL_SHARE of its years
    are (v2 behaviour, share = 0 or 1).  Missing values count as normal.
    """
    adjusts_support = False

    def __init__(self, name, values, abnormal, ua, sign):
        v = pd.Series(np.atleast_1d(np.asarray(values, dtype=object)))
        self.label, self.abnormal, self.ua, self.sign, self.n = name, abnormal, ua, sign, len(v)
        flags = (v == abnormal).to_numpy(bool)
        if Config.CONTEXT_LEVEL == "interval":
            known = v.dropna()
            ab = len(known) > 0 and (known == abnormal).mean() >= Config.CATEGORICAL_ABNORMAL_SHARE
            flags = np.full(len(v), bool(ab))
            self.value = None if len(known) == 0 else (abnormal if ab else "normal")
        else:
            self.value = f"{int(flags.sum())}/{len(v)} abnormal"
        self.flags = flags

    @property
    def is_abnormal(self):
        return bool(self.flags.any())

    def share(self, mask):
        if mask is None:
            return float(self.flags.mean()) if self.n else 0.0
        idx = _mask_index(mask, self.n)
        return float(self.flags[idx].mean()) if len(idx) else 0.0

    def wsupport(self, mask, is_positive=True):
        return popcount(mask) / max(self.n, 1)

    def support(self, s, is_positive, mask=None):
        sh = self.share(mask)
        if sh == 0:
            return s, "context normal"
        return s, (f"'{self.abnormal}' in {sh:.0%} of rule records -> utility "
                   f"{'+' if self.sign > 0 else '-'}{self.ua * sh:.3f}")

    def utility(self, u, mask=None):
        return float(np.clip(u + self.sign * self.ua * self.share(mask), 0, 1))


# =============================================================================
# SECTION 6: CORE MINING OF ONE (TIME x LOCATION) SLICE
# =============================================================================
def frequent_itemsets(masks, n, min_count, is_freq=None):
    """Level-wise Apriori on bit-masks. Items of the same variable never co-occur.

    is_freq(mask) -> bool replaces the raw test "count >= min_count" (v3: context-adjusted
    support). Any non-negative record weighting keeps the Apriori property, because the
    weighted support of a superset can never exceed that of its subsets."""
    is_freq = is_freq or (lambda m: popcount(m) >= min_count)
    var_of = {i: i.split("=")[0] for i in masks}
    freq = {}
    for it, m in masks.items():
        c = popcount(m)
        if is_freq(m):
            freq[frozenset([it])] = (m, c / n)
    prev = list(freq)
    for k in range(2, Config.MAX_ITEMSET_SIZE + 1):
        cand = set()
        for a, b in itertools.combinations(prev, 2):
            u = a | b
            if len(u) != k or len({var_of[i] for i in u}) != k:
                continue
            if all(frozenset(sub) in freq for sub in itertools.combinations(u, k - 1)):
                cand.add(u)
        cur = []
        for u in cand:
            m = -1
            for i in u:
                m &= masks[i]
            c = popcount(m)
            if is_freq(m):
                freq[u] = (m, c / n)
                cur.append(u)
        if not cur:
            break
        prev = cur
    return freq


def _passes(sP, sQ, sPQ_raw, uP, uQ, uPQ, ctx, is_positive_rule, sA=None, sB=None, mask=None, n=None):
    """Evaluate one rule with WisVal (positive) or iWisVal (negative)."""
    ms, mc, mi, mu = (Config.MIN_SUPPORT, Config.MIN_CONFIDENCE,
                      Config.MIN_INTEREST, Config.MIN_UPII)
    if sP <= 0 or sPQ_raw <= 0:
        return None
    conf = sPQ_raw / sP
    inter = sPQ_raw - sP * sQ                      # positive correlation of the two events
    if inter <= 0:
        return None
    if Config.MAX_FISHER_P is not None and _fisher_p is not None and n:
        cPQ, cP, cQ = round(sPQ_raw * n), round(sP * n), round(sQ * n)
        if _fisher_p(cPQ, cP - cPQ, cQ - cPQ, n - cP - cQ + cPQ) > Config.MAX_FISHER_P:
            return None
    s_adj, case = ctx.support(sPQ_raw, is_positive_rule, mask)   # Algorithm 2
    uP_, uQ_, uPQ_ = (ctx.utility(uP, mask), ctx.utility(uQ, mask),
                       ctx.utility(uPQ, mask))                         # Algorithm 1
    if uPQ_ < Config.MIN_UTILITY:
        return None
    up = upii(uP_, sP, uQ_, sQ, uPQ_, sPQ_raw)
    wv = wisval(s_adj, conf, inter, up, ms, mc, mi, mu)
    if is_positive_rule:
        ok = wv >= 1 - EPS
    else:
        ok = iwisval(wv, sA, sB, ms) >= 2 - EPS
    if not ok:
        return None
    return dict(support=s_adj, confidence=conf, interest=inter, upii=up,
                utility=uPQ_, context_case=case)


def _fmt(ante, cons, neg_a, neg_c):
    la = " ∧ ".join(("¬" if neg_a else "") + i for i in ante)
    lc = " ∧ ".join(("¬" if neg_c else "") + i for i in cons)
    return f"{la} ⇒ {lc}"


def _collapse(masks):
    """Items covering exactly the same rows are ONE item. Representative = location item first,
    then highest utility, then name (a fixed order, so it is the same in every slice)."""
    by_mask = defaultdict(list)
    for it, m in masks.items():
        by_mask[m].append(it)
    reps, aliases = {}, {}
    for m, its in by_mask.items():
        its.sort(key=lambda i: (not is_location_item(i), -item_utility(i), i))
        reps[its[0]] = m
        aliases[its[0]] = its[1:]
    return reps, aliases


def _decorate(rule, aliases):
    items = rule["ante"] + rule["cons"]
    n = 1
    parts = []
    for i in items:
        al = aliases.get(i, [])
        n *= (1 + len(al))
        if al:
            parts.append(f"{i} ≡ {', '.join(al)}")
    rule["represents"] = n
    rule["aliases"] = " | ".join(parts)
    return rule


def mine_slice(sl, item_cols, ctx):
    """Shared body of Algorithms 1 and 2 for one time interval x one location."""
    n = len(sl)
    min_count = max(Config.MIN_SUPPORT_COUNT, int(np.ceil(Config.MIN_SUPPORT * n - EPS)))
    # v3: with CONTEXT_IN_FREQUENT the context-adjusted support decides which itemsets are
    # frequent (so a favourable context can ADD rules, not only remove them). The absolute
    # floor MIN_SUPPORT_COUNT always applies to the raw count.
    use_w = Config.CONTEXT_IN_FREQUENT and getattr(ctx, "adjusts_support", False)
    if use_w:
        def is_freq(m):
            return (popcount(m) >= Config.MIN_SUPPORT_COUNT
                    and ctx.wsupport(m, True) >= Config.MIN_SUPPORT - EPS)
    else:
        def is_freq(m):
            return popcount(m) >= min_count
    M = sl[item_cols].to_numpy(dtype=bool)
    masks = {}
    for j, name in enumerate(item_cols):
        idx = np.flatnonzero(M[:, j])
        m = sum(1 << int(i) for i in idx)
        if len(idx) and is_freq(m):
            masks[name] = m
    if not masks:
        return []
    aliases = {}
    if Config.COLLAPSE_EQUIVALENT_ITEMS:
        masks, aliases = _collapse(masks)
    freq = frequent_itemsets(masks, n, min_count, is_freq)
    rules = []

    # ---------------- POSITIVE rules  A => B  (WisVal == 1) ------------------
    for itemset, (rule_mask, s_xy) in freq.items():
        if len(itemset) < 2:
            continue
        if Config.REQUIRE_LOCATION_ITEM and not any(is_location_item(i) for i in itemset):
            continue
        for r in range(1, len(itemset)):
            for ante_t in itertools.combinations(sorted(itemset), r):
                ante = frozenset(ante_t)
                cons = itemset - ante
                sA, sB = freq[ante][1], freq[cons][1]
                m = _passes(sA, sB, s_xy, itemset_utility(ante), itemset_utility(cons),
                            itemset_utility(itemset), ctx, True, mask=rule_mask, n=n)
                if m:
                    a_, c_ = sorted(ante), sorted(cons)
                    rules.append(_decorate(dict(
                        type="positive", ante=a_, cons=c_, neg_a=False, neg_c=False,
                        form=_fmt(a_, c_, False, False), **m), aliases))

    # ---------------- NEGATIVE rules (iWisVal == 2) ---------------------------
    singles = list(masks)
    sup1 = {i: (ctx.wsupport(masks[i], True) if use_w else popcount(masks[i]) / n) for i in singles}
    for X, Y in itertools.permutations(singles, 2):
        if X.split("=")[0] == Y.split("=")[0]:
            continue
        # skip tautologies: X's equivalence class already contains another level of Y's variable
        vx = {i.split("=")[0] for i in [X] + aliases.get(X, [])}
        vy = {i.split("=")[0] for i in [Y] + aliases.get(Y, [])}
        if vx & vy:
            continue
        if Config.REQUIRE_LOCATION_ITEM and not (is_location_item(X) or is_location_item(Y)):
            continue
        c_xy = popcount(masks[X] & masks[Y])
        if is_freq(masks[X] & masks[Y]):                 # X, Y frequent, X ∪ Y infrequent
            continue
        sX, sY = popcount(masks[X]) / n, popcount(masks[Y]) / n
        sXY = c_xy / n
        uX, uY, uXY = item_utility(X), item_utility(Y), itemset_utility([X, Y])
        full = (1 << n) - 1
        mX, mY = masks[X], masks[Y]
        variants = (
            (True,  False, 1 - sX, sY,     sY - sXY,               full & ~mX & mY),
            (False, True,  sX,     1 - sY, sX - sXY,               mX & ~mY & full),
            (True,  True,  1 - sX, 1 - sY, 1 - sX - sY + sXY,      full & ~mX & ~mY),
        )
        for neg_a, neg_c, sP, sQ, sPQ, ev_mask in variants:
            m = _passes(sP, sQ, sPQ, uX, uY, uXY, ctx, False, sA=sup1[X], sB=sup1[Y],
                        mask=ev_mask, n=n)
            if m:
                rules.append(_decorate(dict(
                    type="negative", ante=[X], cons=[Y], neg_a=neg_a, neg_c=neg_c,
                    form=_fmt([X], [Y], neg_a, neg_c), **m), aliases))
    return rules


# ---------------- Algorithm 1 / Algorithm 2 wrappers --------------------------
def algorithm_1_categorical(sl, item_cols, ctx_name):
    """Algorithm 1: categorical context -> adjust UTILITY by Ua (per record in v3)."""
    cfg = Config.CATEGORICAL_CONTEXTS[ctx_name]
    ctx = CategoricalContext(ctx_name, sl[f"ctx::{ctx_name}"].to_numpy(object),
                             cfg["abnormal"], cfg["ua"], cfg["sign"])
    return mine_slice(sl, item_cols, ctx)


def algorithm_2_numeric(sl, item_cols, ctx_name):
    """Algorithm 2: numeric context -> adjust SUPPORT (Supp_context, per record in v3)."""
    if ctx_name is None:
        return mine_slice(sl, item_cols, NoContext(len(sl)))
    cfg = Config.NUMERIC_CONTEXTS[ctx_name]
    ctx = NumericContext(ctx_name, sl[f"ctx::{ctx_name}"].to_numpy(float), cfg["lo"], cfg["hi"])
    return mine_slice(sl, item_cols, ctx)


# =============================================================================
# SECTION 7: LOOP OVER TIME x LOCATION + INTERSECTION
# =============================================================================
def run_wisrule(trans, item_cols, time_groups_sel, ctx_name):
    slice_log, all_rules, evaluated = [], [], []
    algo = (algorithm_1_categorical if ctx_name in Config.CATEGORICAL_CONTEXTS
            else algorithm_2_numeric)
    for tg in time_groups_sel:
        for loc in sorted(trans.location.unique()):
            sl = trans[(trans.time_group == tg) & (trans.location == loc)]
            if len(sl) < Config.MIN_ROWS_PER_SLICE:
                slice_log.append((tg, loc, len(sl), "skipped (too few rows)"))
                continue
            rules = algo(sl.reset_index(drop=True), item_cols, ctx_name)
            for r in rules:
                r["time_group"], r["location"] = tg, loc
            evaluated.append((tg, loc))
            all_rules.extend(rules)
            slice_log.append((tg, loc, len(sl), f"{len(rules)} rules"))
    return slice_log, all_rules, evaluated


def intersect_rules(all_rules, evaluated):
    """Paper: final ruleset = rules present in EVERY evaluated time x location slice."""
    groups = defaultdict(list)
    for r in all_rules:
        groups[r["form"]].append(r)
    out = []
    for form, g in groups.items():
        cells = {(r["time_group"], r["location"]) for r in g}
        out.append(dict(
            form=form, type=g[0]["type"],
            ante=g[0]["ante"], cons=g[0]["cons"], neg_a=g[0]["neg_a"], neg_c=g[0]["neg_c"],
            represents=max(r["represents"] for r in g),
            aliases=" | ".join(sorted({a for r in g for a in r["aliases"].split(" | ") if a})),
            time_groups=sorted({r["time_group"] for r in g}),
            locations=sorted({r["location"] for r in g}),
            coverage=len(cells) / max(len(evaluated), 1), n_slices=len(cells),
            n_total=len(evaluated),
            support=float(np.mean([r["support"] for r in g])),
            confidence=float(np.mean([r["confidence"] for r in g])),
            interest=float(np.mean([r["interest"] for r in g])),
            upii=float(np.mean([r["upii"] for r in g])),
            utility=float(np.mean([r["utility"] for r in g])),
            context_cases=sorted({r["context_case"] for r in g}),
        ))
    # rule text breaks ties, so the order is the same in every run (Python's set order is not)
    out.sort(key=lambda x: (-round(x["coverage"], 9), -round(x["upii"], 9), -round(x["support"], 9), x["form"]))  # rounded: float noise must not change order
    final = [r for r in out if r["coverage"] >= Config.MIN_COVERAGE - EPS]
    partial = [r for r in out if Config.PARTIAL_COVERAGE - EPS <= r["coverage"] < Config.MIN_COVERAGE - EPS]
    return final, partial


# =============================================================================
# SECTION 8: MENUS
# =============================================================================
def ask_choice(prompt, options, allow_all=False, allow_none=False):
    print(f"\n{prompt}")
    for i, o in enumerate(options, 1):
        print(f"  [{i}] {o}")
    if allow_all:
        print("  [A] ALL")
    if allow_none:
        print("  [N] NONE")
    while True:
        raw = input("  → ").strip()
        if allow_all and raw.lower() == "a":
            return "all"
        if allow_none and raw.lower() == "n":
            return None
        try:
            k = int(raw)
            if 1 <= k <= len(options):
                return options[k - 1]
        except ValueError:
            pass
        print("  invalid choice, try again")


# =============================================================================
# SECTION 9: REPORT
# =============================================================================
NOTES = [
    "Items describe the year-on-year change of a variable (suffix ':change'), split at the median change of "
    "that variable within the same time period: High = grew faster than usual, Low = grew slower than usual "
    "or fell. A rule such as A:change=High ⇒ B:change=Low means 'in years when A grew faster than usual, "
    "B grew slower than usual'.",
    "Fixed settings: year-on-year change, 2 levels (Low/High), at most 3 items per itemset, a pattern must "
    "occur in at least 3 years, slices need at least 5 years, minimum interest 0.01, minimum UPII 0.10, minimum utility 0.70, "
    "equivalent items are not merged, record-level (v3) context used in the frequent-itemset step, and only "
    "the chosen context variable is removed from the items.",
    "Algorithm 2 (numeric context) adjusts support with eqs. (8)-(11); Algorithm 1 (categorical context) "
    "adjusts utility by Ua. With Config.CONTEXT_LEVEL='record' (v3) every record is weighted by its own "
    "year's context value and the adjusted support is the sum of the weights of the rule's records / n; "
    "a categorical context raises utility by Ua x the share of the rule's records that are abnormal. "
    "With 'interval' (v2) one value per slice (interval mean / abnormal-year share) is used.",
    "With Config.CONTEXT_IN_FREQUENT=True (v3) the context-adjusted support decides which itemsets are "
    "frequent (Apriori pruning stays valid because the weights are non-negative), so a context can add "
    "as well as remove rules; the raw floor MIN_SUPPORT_COUNT still applies.",
    "UPII follows the paper's worked example (0.553); the printed eq. (15) differs from the example by "
    "Supp(A) vs U(B)Supp(B). WisVal/iWisVal use eqs. (17)/(19).",
    "Confidence is supp(A∪B)/supp(A) (the worked example's 0.712 is not CPIR of its own inputs). "
    "Every rule must also be positively correlated (interest > 0).",
    "Negative rules are mined between single items X,Y that are frequent while X∪Y is infrequent.",
    "The percentage difference in eqs. (8)-(11) is capped at Config.CONTEXT_CAP_PCT; utilities and normal "
    "context ranges in Config are placeholders for expert-supplied values.",
    "UPII is not bounded by 1 (utility-weighted supports), so values slightly above 1 can occur.",
    "Final ruleset = rules valid in at least Config.MIN_COVERAGE of the evaluated slices (1.0 = the strict "
    "intersection of the paper). The slices depend on the design: A = time x location, B = time, "
    "C/D = location, E = time with location as categorical context, F = one slice.",
]


def _rule_rows(rules):
    return [[r["form"], describe_rule(r), str(r["represents"]), f"{r['n_slices']}/{r['n_total']}", f"{r['support']:.3f}",
             f"{r['confidence']:.3f}", f"{r['interest']:.3f}", f"{r['upii']:.3f}",
             f"{r['utility']:.3f}", "; ".join(r["context_cases"])] for r in rules]


HEADERS = ["Rule", "In plain words", "Stands for", "Slices", "Support", "Confidence", "Interest", "UPII", "Utility", "Context case(s)"]


RULE_COLUMNS = ["dimension", "set", "type", "rule", "meaning", "antecedent", "consequent", "neg_antecedent",
                "neg_consequent", "coverage", "n_slices", "n_total", "support", "confidence",
                "interest", "upii", "utility", "represents", "aliases", "time_groups",
                "locations", "context_cases", "verified"]
SCENARIO_COLUMNS = [  # --- scenario columns: which run produced the rule ---
                "run_id", "time_selection", "context", "algorithm", "detrend", "levels",
                "year_group_size", "min_support", "min_confidence", "min_interest", "min_upii",
                "min_utility", "required_coverage", "collapse_equivalent",
                "context_level", "context_in_frequent", "design", "behaviour", "items_mode",
                "flagged", "ua"]
RULE_COLUMNS = RULE_COLUMNS + SCENARIO_COLUMNS


def export_rules_csv(path, results, scenario):
    """One row per rule; read by wisrule_cluster.py. `scenario` = settings of this run."""
    rows = []
    for dim, res in results.items():
        run_sc = res.get("scenario", scenario)
        sc = [run_sc.get(k, "") for k in SCENARIO_COLUMNS]
        for kind, rules in (("final", res["final"]), ("partial", res["partial"])):
            for r in rules:
                rows.append([dim, kind, r["type"], r["form"], describe_rule(r), " | ".join(r["ante"]), " | ".join(r["cons"]),
                             r["neg_a"], r["neg_c"], round(r["coverage"], 4), r["n_slices"], r["n_total"],
                             round(r["support"], 4), round(r["confidence"], 4), round(r["interest"], 4),
                             round(r["upii"], 4), round(r["utility"], 4), r["represents"], r["aliases"],
                             " | ".join(r["time_groups"]), " | ".join(r["locations"]),
                             " | ".join(r["context_cases"]), r.get("verified", "")] + sc)
    pd.DataFrame(rows, columns=RULE_COLUMNS).to_csv(path, index=False, encoding="utf-8-sig")
    nf = sum(len(r["final"]) for r in results.values())
    print(f"✔ Saved rules CSV   → {path}   ({nf} kept rules + {len(rows) - nf} near-miss rules, column 'set')")
    return path


def write_report(path_base, selections, results, summary=None):
    if not HAVE_DOCX:
        rows = []
        for dim, res in results.items():
            for kind, rules in (("final", res["final"]), ("partial", res["partial"])):
                for row in _rule_rows(rules):
                    rows.append([dim, kind] + row)
        out = path_base + ".csv"
        pd.DataFrame(rows, columns=["dimension", "set"] + HEADERS).to_csv(out, index=False)
        print(f"\n(python-docx missing) saved CSV → {out}")
        return out

    doc = Document()
    sec = doc.sections[0]                              # landscape, narrow margins: wide tables
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = Cm(29.7), Cm(21.0)
    for m in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, m, Cm(1.5))

    def small(tb, pt=8):
        for row in tb.rows:
            for cell in row.cells:
                for par in cell.paragraphs:
                    for run in par.runs:
                        run.font.size = Pt(pt)
    t = doc.add_heading("WisRule Report — Wise Association Rules (energy.db)", level=0)
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph(f"Generated: {datetime.now():%Y-%m-%d %H:%M}")

    doc.add_heading("Selections and thresholds", level=1)
    for k, v in selections.items():
        if k.startswith("_"):
            continue
        p = doc.add_paragraph()
        p.add_run(f"{k}: ").bold = True
        p.add_run(str(v))

    if summary is not None and len(summary):
        doc.add_heading("Run summary" + (" and validation" if "verified" in summary and
                                          summary["verified"].notna().any() else ""), level=1)
        doc.add_paragraph(
            "One row per run. Max cov = highest slice coverage of any rule; +/- = rules added / removed "
            "versus the same design without context; Temporal = share of rules mined on the earlier "
            "intervals that still hold in the last interval; LOLO = leave-one-location-out persistence; "
            "Verified = rules whose coverage was reproduced by the independent re-check.")
        cols = [("design", "Design"), ("context", "Context"), ("location_dimension", "Location"),
                ("ms", "ms"), ("behaviour", "Behav."), ("slices", "Slices"), ("rules", "Rules"),
                ("positive", "Pos."), ("negative", "Neg."), ("max_coverage", "Max cov"),
                ("added_vs_no_context", "+"), ("removed_vs_no_context", "-"),
                ("temporal_persistence", "Temporal"), ("lolo_persistence", "LOLO"), ("verified", "Verified")]
        cols = [c for c in cols if c[0] in summary and summary[c[0]].notna().any()
                and not (c[0] in ("location_dimension", "behaviour", "ms") and summary[c[0]].nunique() == 1)]
        tb = doc.add_table(rows=1, cols=len(cols))
        tb.style = "Light Grid Accent 1"
        for i, (_, h) in enumerate(cols):
            tb.rows[0].cells[i].text = h
        for _, rw in summary.iterrows():
            cells = tb.add_row().cells
            for i, (c, _) in enumerate(cols):
                v = rw[c]
                cells[i].text = ("" if (isinstance(v, float) and np.isnan(v)) else
                                 f"{v:.3f}" if isinstance(v, float) and c != "ms" else str(v))
        small(tb)

    def table(rules):
        tb = doc.add_table(rows=1, cols=len(HEADERS))
        tb.style = "Light Grid Accent 1"
        for i, h in enumerate(HEADERS):
            tb.rows[0].cells[i].text = h
        for row in _rule_rows(rules):
            cells = tb.add_row().cells
            for i, v in enumerate(row):
                cells[i].text = v
        small(tb)
        widths = [Cm(6.2), Cm(6.2), Cm(1.2), Cm(1.3), Cm(1.5), Cm(1.7), Cm(1.5), Cm(1.3), Cm(1.4), Cm(4.4)]
        tb.autofit = False
        for i, w in enumerate(widths):
            tb.columns[i].width = w
        for row in tb.rows:
            for i, w in enumerate(widths):
                row.cells[i].width = w

    for dim, res in results.items():
        doc.add_heading(f"Run: {dim}" if " | " in dim else (f"Locations: all {dim}s" if dim in ("province", "sector")
                                                             else f"Province: {dim}"), level=1)
        doc.add_paragraph(
            f"Slices evaluated: {len(res['evaluated'])}; "
            f"skipped: {sum(1 for s in res['log'] if s[3].startswith('skipped'))}.")
        for kind, title in (("positive", "Positive"), ("negative", "Negative")):
            fin = [r for r in res["final"] if r["type"] == kind]
            where = ("in every slice" if Config.MIN_COVERAGE >= 1 - EPS
                     else f"valid in ≥ {Config.MIN_COVERAGE:.0%} of slices")
            eq = sum(r["represents"] for r in fin)
            doc.add_heading(f"{title} wise rules — {where} ({len(fin)} distinct; "
                            f"standing for {eq} equivalent rules)", level=2)
            if fin:
                table(fin)
            else:
                doc.add_paragraph(f"No rule met all four wisdom dimensions in {where.replace('valid ', '')}.")
            par = [r for r in res["partial"] if r["type"] == kind][:Config.MAX_PARTIAL_ROWS]
            if par:
                doc.add_heading(
                    f"{title} rules valid in ≥ {Config.PARTIAL_COVERAGE:.0%} of slices (not in the strict "
                    f"intersection; top {Config.MAX_PARTIAL_ROWS})", level=3)
                table(par)
        doc.add_heading("Slice log", level=2)
        for s in res["log"]:
            doc.add_paragraph(f"{s[0]} × {s[1]}: {s[2]} rows — {s[3]}", style="List Bullet")

    doc.add_heading("How to read the rules", level=1)
    for n in READING_GUIDE:
        doc.add_paragraph(n, style="List Bullet")
    used = sorted({item_variable(i) for res in results.values() for r in res["final"] + res["partial"]
                   for i in r["ante"] + r["cons"]})
    ctx_used = [v for v in selections.get("_contexts", []) if v]
    glossary = [v for v in Config.VARIABLE_INFO if v in used or v in ctx_used] or list(Config.VARIABLE_INFO)
    doc.add_heading("Variable names", level=1)
    gt = doc.add_table(rows=1, cols=3)
    gt.style = "Light Grid Accent 1"
    for i, h in enumerate(("Variable", "Meaning", "Unit")):
        gt.rows[0].cells[i].text = h
    for v in glossary:
        cells = gt.add_row().cells
        cells[0].text, (cells[1].text, cells[2].text) = v, Config.VARIABLE_INFO[v]
    small(gt, 9)

    doc.add_heading("Method notes", level=1)
    for n in NOTES:
        doc.add_paragraph(n, style="List Bullet")
    out = path_base + ".docx"
    doc.save(out)
    print(f"\n✔ Saved Word report → {out}")
    return out


READING_GUIDE = [
    "A rule 'A ⇒ B' says: in the years when A happens, B usually happens too. '¬' means 'not': "
    "'A ⇒ ¬B' says that in the years when A happens, B does not happen.",
    "Positive rules link things that occur together; negative rules link things that exclude each other "
    "(each is common on its own, but they rarely occur in the same year).",
    "Support = share of years in a group in which the whole rule occurs (how common it is). "
    "Confidence = when the 'if' part happens, how often the 'then' part follows (how reliable it is). "
    "Interest = how much more often the two parts occur together than chance would give. "
    "UPII = the same idea, weighted by how important the variables are. Utility = average importance "
    "rating (0-1) of the variables in the rule.",
    "Slices = the groups (time period x province or sector) in which the rule holds, out of all groups "
    "analysed; a final rule must hold in at least the share of groups chosen in the menu.",
    "Context case = how the background condition (e.g. GDP growth) changed the rule: 'context normal' means "
    "the condition was inside its normal range in the rule's years.",
]


# =============================================================================
# SECTION 9b: SHARED HELPERS FOR THE CATEGORY-COMPARISON PROGRAMS
#   (wisrule_province_context.py, wisrule_time_context.py)
# =============================================================================
def make_scenario(time_selection, context, algorithm):
    return dict(
        run_id=datetime.now().strftime("%Y%m%d_%H%M%S"), time_selection=time_selection,
        context=context, algorithm=algorithm, detrend=Config.DETREND, levels=Config.N_LEVELS,
        year_group_size=Config.YEAR_GROUP_SIZE, min_support=Config.MIN_SUPPORT,
        min_confidence=Config.MIN_CONFIDENCE, min_interest=Config.MIN_INTEREST,
        min_upii=Config.MIN_UPII, min_utility=Config.MIN_UTILITY,
        required_coverage=Config.MIN_COVERAGE, collapse_equivalent=Config.COLLAPSE_EQUIVALENT_ITEMS,
        context_level=Config.CONTEXT_LEVEL, context_in_frequent=Config.CONTEXT_IN_FREQUENT)


def build_comparison(final_a, partial_a, final_b, partial_b, name_a, name_b):
    """Rows for every rule of both categories, labelled common / only_<category>."""
    def index(final, partial):
        d = {r["form"]: dict(r, set="partial") for r in partial}
        d.update({r["form"]: dict(r, set="final") for r in final})
        return d
    A, B = index(final_a, partial_a), index(final_b, partial_b)
    rows = []
    for cat, mine, other in ((name_a, A, B), (name_b, B, A)):
        for form, r in mine.items():
            o = other.get(form)
            r = dict(r)
            r["category"] = cat
            r["comparison"] = "common" if o else f"only_{cat}"
            for k in ("coverage", "support", "confidence", "upii"):
                r["other_" + k] = o[k] if o else ""
            r["other_n_slices"] = o["n_slices"] if o else ""
            r["other_n_total"] = o["n_total"] if o else ""
            r["delta_support"] = (r["support"] - o["support"]) if o else ""
            r["delta_upii"] = (r["upii"] - o["upii"]) if o else ""
            rows.append(r)
    return rows


COMPARE_EXTRA = ["category", "comparison", "other_coverage", "other_support", "other_confidence",
                 "other_upii", "delta_support", "delta_upii"]


def export_compare_csv(path, rows, scenario):
    """Same columns as export_rules_csv (so wisrule_cluster.py works) + comparison columns.
    'dimension' holds the category name, so clustering separates the two categories."""
    sc = [scenario[k] for k in RULE_COLUMNS[21:]]
    out = []
    for r in rows:
        out.append([r["category"], r["set"], r["type"], r["form"], " | ".join(r["ante"]),
                    " | ".join(r["cons"]), r["neg_a"], r["neg_c"], round(r["coverage"], 4),
                    r["n_slices"], r["n_total"], round(r["support"], 4), round(r["confidence"], 4),
                    round(r["interest"], 4), round(r["upii"], 4), round(r["utility"], 4),
                    r["represents"], r["aliases"], " | ".join(r["time_groups"]),
                    " | ".join(r["locations"]), " | ".join(r["context_cases"])] + sc +
                   [r["category"], r["comparison"]] +
                   [round(r[k], 4) if r[k] != "" else "" for k in
                    ("other_coverage", "other_support", "other_confidence", "other_upii",
                     "delta_support", "delta_upii")])
    pd.DataFrame(out, columns=RULE_COLUMNS + COMPARE_EXTRA).to_csv(path, index=False, encoding="utf-8-sig")
    print(f"✔ Saved rules CSV   → {path}   ({len(out)} rows)")
    return path


MAX_DOCX_ROWS = 150


def write_compare_report(path_base, title, selections, rows, logs, name_a, name_b, extra_notes=()):
    if not HAVE_DOCX:
        print("(python-docx missing: Word report skipped, CSV was written)")
        return None
    doc = Document()
    doc.add_heading(title, level=0).alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph(f"Generated: {datetime.now():%Y-%m-%d %H:%M}")
    doc.add_heading("Selections and thresholds", level=1)
    for k, v in selections.items():
        p = doc.add_paragraph()
        p.add_run(f"{k}: ").bold = True
        p.add_run(str(v))

    def table(headers, body):
        tb = doc.add_table(rows=1, cols=len(headers))
        tb.style = "Light Grid Accent 1"
        for i, h in enumerate(headers):
            tb.rows[0].cells[i].text = h
        for row in body[:MAX_DOCX_ROWS]:
            cells = tb.add_row().cells
            for i, v in enumerate(row):
                cells[i].text = str(v)
        if len(body) > MAX_DOCX_ROWS:
            doc.add_paragraph(f"… {len(body) - MAX_DOCX_ROWS} more rows, see the CSV.")

    # ---- summary ---------------------------------------------------------------
    doc.add_heading("Summary", level=1)
    cats = [name_a, name_b]
    classes = ["common", f"only_{name_a}", f"only_{name_b}"]
    body = []
    for cl in classes:
        sel = [r for r in rows if r["comparison"] == cl and (cl != "common" or r["category"] == name_a)]
        body.append([cl, len(sel), sum(r["type"] == "positive" for r in sel),
                     sum(r["type"] == "negative" for r in sel), sum(r["represents"] for r in sel)])
    table(["Class", "Distinct rules", "Positive", "Negative", "Stands for (equivalent rules)"], body)

    # ---- common rules ----------------------------------------------------------
    com = sorted([r for r in rows if r["comparison"] == "common" and r["category"] == name_a],
                 key=lambda r: -abs(r["delta_support"]))
    doc.add_heading(f"Rules found in BOTH categories ({len(com)})", level=1)
    doc.add_paragraph(f"Measures are shown for {name_a} | {name_b}. Sorted by the largest support "
                      f"difference — rules that hold in both but are much stronger in one.")
    if com:
        table(["Rule", f"Cov {name_a}", f"Cov {name_b}", "Support A|B", "Confidence A|B", "UPII A|B"],
              [[r["form"], f"{r['n_slices']}/{r['n_total']}", f"{r['other_n_slices']}/{r['other_n_total']}",
                f"{r['support']:.2f} | {r['other_support']:.2f}",
                f"{r['confidence']:.2f} | {r['other_confidence']:.2f}",
                f"{r['upii']:.2f} | {r['other_upii']:.2f}"] for r in com])
    else:
        doc.add_paragraph("No rule was found in both categories.")

    # ---- category-specific rules -----------------------------------------------
    for cat in cats:
        only = sorted([r for r in rows if r["comparison"] == f"only_{cat}"],
                      key=lambda r: (r["set"] != "final", -r["upii"]))
        doc.add_heading(f"Rules only in {cat} ({len(only)})", level=1)
        if only:
            table(HEADERS + ["Set"], [rr + [r["set"]] for rr, r in zip(_rule_rows(only), only)])
        else:
            doc.add_paragraph("None.")

    doc.add_heading("Slice log", level=1)
    for cat, log in logs.items():
        doc.add_paragraph(cat, style="List Bullet")
        for s_ in log:
            doc.add_paragraph(f"{s_[0]} × {s_[1]}: {s_[2]} rows — {s_[3]}", style="List Bullet 2")
    doc.add_heading("Method notes", level=1)
    for n_ in list(extra_notes) + NOTES:
        doc.add_paragraph(n_, style="List Bullet")
    out = path_base + ".docx"
    doc.save(out)
    print(f"✔ Saved Word report → {out}")
    return out


# =============================================================================
# SECTION 10: SLICING DESIGNS (how TIME and LOCATION are used)
#   Same designs as context_designs.py. Every design only re-labels the slicing
#   columns and then calls the unchanged miner run_wisrule / intersect_rules.
# =============================================================================
DESIGNS = {
    "A": dict(slice_time=True,  slice_loc=True,
              label="time x location (e.g., punjab 2020, punjab 2021)"),
    "B": dict(slice_time=True,  slice_loc=False,
              label="time only (e.g., 2020, 2021)"),
    "C": dict(slice_time=False, slice_loc=True,
              label="location only (e.g., punjab, sindh)"),
    "D": dict(slice_time=False, slice_loc=True,
              label="Each year in a location (e.g., punjab (2019, 2020))"),
    "E": dict(slice_time=True,  slice_loc=False,
              label="Each location in an year (e.g., 2020 (punjab, sindh))"),
    "F": dict(slice_time=False, slice_loc=False,
              label="no grouping in rules"),
}
BASE_DESIGN = {"A": "A", "B": "B", "C": "C", "D": "C", "E": "B", "F": "F"}   # same slicing, no context
DEFAULT_FLAGGED = {"province": ["AJK", "Balochistan"], "sector": []}
DEFAULT_UA = 0.10
PROVINCE_ORDER = ["Punjab", "Sindh", "KPK", "Balochistan", "AJK"]   # order of the province menu


def location_context_name(loc_mode):
    return f"special_{loc_mode}"                    # "special_province" as in context_designs.py


def relabel(trans, design):
    """Copy of trans whose time_group / location columns define the slices of `design`.
    The original labels are kept in orig_tg / orig_loc for the hold-out tests."""
    spec = DESIGNS[design]
    t = trans.copy()
    t["orig_tg"], t["orig_loc"] = t.time_group, t.location
    if not spec["slice_time"]:
        t["time_group"] = "ALL"
    if not spec["slice_loc"]:
        t["location"] = "ALL"
    return t


def register_location_context(trans, loc_mode, flagged, ua):
    """Location as a categorical context (Algorithm 1): flagged locations = abnormal."""
    name = location_context_name(loc_mode)
    Config.CATEGORICAL_CONTEXTS[name] = dict(abnormal="Flagged", ua=ua, sign=+1)
    trans[f"ctx::{name}"] = np.where(trans.location.isin(flagged), "Flagged", "Other")
    return name


def mine_design(t, items, ctx):
    """Unchanged WisRule miner on relabelled transactions -> (final, partial, raw, evaluated, log)."""
    tgs = sorted(t.time_group.unique())
    log, raw, evaluated = run_wisrule(t, items, tgs, ctx)
    final, partial = intersect_rules(raw, evaluated)
    return final, partial, raw, evaluated, log


def max_coverage(raw, evaluated):
    old = Config.MIN_COVERAGE
    Config.MIN_COVERAGE = 0.0
    allr, _ = intersect_rules(raw, evaluated)
    Config.MIN_COVERAGE = old
    return max([r["coverage"] for r in allr] + [0.0])


def context_var_names():
    return set(Config.NUMERIC_CONTEXTS) | set(Config.CATEGORICAL_CONTEXTS)


def select_items(items_all, ctx, mode):
    """per-context: remove only the chosen context variable from the items (default);
    fixed: remove ALL context variables, so every context is mined on the same item set."""
    drop = context_var_names() if mode == "fixed" else {ctx}
    return [i for i in items_all if i.split("=")[0].split(":")[0] not in drop]


# =============================================================================
# SECTION 10b: VALIDATION  (independent re-check + hold-out persistence)
#   Same checker as energy_compare_algorithms.verify_wisrule, so this file is self-contained.
# =============================================================================
def rule_stats(df, r):
    """Raw support / confidence / interest / lift of rule r on df (no context)."""
    n = len(df)
    if n == 0:
        return None
    A = np.ones(n, bool)
    for it in r["ante"]:
        A &= df[it].to_numpy(bool) if it in df else np.zeros(n, bool)
    B = np.ones(n, bool)
    for it in r["cons"]:
        B &= df[it].to_numpy(bool) if it in df else np.zeros(n, bool)
    if r["neg_a"]:
        A = ~A
    if r["neg_c"]:
        B = ~B
    sP, sQ, sPQ = A.mean(), B.mean(), (A & B).mean()
    conf = sPQ / sP if sP else 0.0
    return dict(sP=sP, sQ=sQ, sPQ=sPQ, conf=conf, inter=sPQ - sP * sQ,
                lift=conf / sQ if sQ else 0.0, A=A, B=B)


def rule_holds(df, r, ms, mc):
    s = rule_stats(df, r)
    return bool(s and s["sPQ"] >= ms - EPS and s["conf"] >= mc - EPS and s["inter"] > 0)


def persistence(test, rules, ms, mc):
    """Share of rules that still hold (supp >= ms, conf >= mc, interest > 0) on unseen records,
    with their mean confidence and lift there."""
    if not rules or len(test) == 0:
        return float("nan"), float("nan"), float("nan")
    st = [rule_stats(test, r) for r in rules]
    return (float(np.mean([rule_holds(test, r, ms, mc) for r in rules])),
            float(np.mean([s["conf"] for s in st])),
            float(np.mean([s["lift"] for s in st])))


def _ctx_weights(sl, ctx_name, positive):
    """Per-record support weights of eqs. (8)-(11), written out independently of the miner."""
    n = len(sl)
    if ctx_name not in Config.NUMERIC_CONTEXTS:
        return np.ones(n)
    cfg = Config.NUMERIC_CONTEXTS[ctx_name]
    v = sl[f"ctx::{ctx_name}"].to_numpy(float)
    if Config.CONTEXT_LEVEL == "interval":
        v = np.full(n, np.nanmean(v) if np.isfinite(v).any() else np.nan)
    w = np.ones(n)
    for i, c in enumerate(v):
        if not np.isfinite(c) or abs(c) < 1e-9:
            continue
        if c > cfg["hi"]:
            d = min((c - cfg["hi"]) * 100 / abs(c), Config.CONTEXT_CAP_PCT or np.inf)
            w[i] = 1 - d / 100 if positive else 1 + d / 100
        elif c < cfg["lo"]:
            d = min((cfg["lo"] - c) * 100 / abs(c), Config.CONTEXT_CAP_PCT or np.inf)
            w[i] = 1 + d / 100 if positive else 1 - d / 100
    return np.clip(w, 0, None)


def _cat_flags(sl, ctx_name):
    n = len(sl)
    if ctx_name not in Config.CATEGORICAL_CONTEXTS:
        return np.zeros(n, bool)
    ab = Config.CATEGORICAL_CONTEXTS[ctx_name]["abnormal"]
    v = sl[f"ctx::{ctx_name}"]
    if Config.CONTEXT_LEVEL == "interval":
        k = v.dropna()
        return np.full(n, bool(len(k) and (k == ab).mean() >= Config.CATEGORICAL_ABNORMAL_SHARE))
    return (v == ab).to_numpy(bool)


def verify_wisrule(trans, final, evaluated, ctx_name):
    """Recompute every measure of every final rule in every slice from the raw rows and check that
    the recomputed coverage equals the reported coverage (and meets MIN_COVERAGE)."""
    ms, mc, mi, mu = Config.MIN_SUPPORT, Config.MIN_CONFIDENCE, Config.MIN_INTEREST, Config.MIN_UPII
    adj = Config.CONTEXT_IN_FREQUENT and ctx_name in Config.NUMERIC_CONTEXTS
    rows = []
    for r in final:
        n_ok = 0
        for tg, loc in evaluated:
            sl = trans[(trans.time_group == tg) & (trans.location == loc)].reset_index(drop=True)
            n = len(sl)
            s = rule_stats(sl, r)
            positive = r["type"] == "positive"
            wp, wn = _ctx_weights(sl, ctx_name, True), _ctx_weights(sl, ctx_name, False)
            flags = _cat_flags(sl, ctx_name)
            min_count = max(Config.MIN_SUPPORT_COUNT, int(np.ceil(ms * n - EPS)))

            def frequent(rows_mask):
                if adj:
                    return (rows_mask.sum() >= Config.MIN_SUPPORT_COUNT
                            and wp[rows_mask].sum() / n >= ms - EPS)
                return rows_mask.sum() >= min_count

            ev = s["A"] & s["B"]
            s_adj = float(np.clip((wp if positive else wn)[ev].sum() / n, 0, 1))
            share = float(flags[ev].mean()) if ev.any() else 0.0
            ua = Config.CATEGORICAL_CONTEXTS.get(ctx_name, {})
            bump = ua.get("sign", 1) * ua.get("ua", 0) * share

            def U(items):
                return float(np.clip(np.mean([item_utility(i) for i in items]) + bump, 0, 1))
            if positive:
                uP, uQ = U(r["ante"]), U(r["cons"])
            else:
                uP, uQ = U(r["ante"][:1]), U(r["cons"][:1])
            uPQ = U(r["ante"] + r["cons"])
            a_, b_ = uP * s["sP"], uQ * s["sQ"]
            up = (uPQ * s["sPQ"] - a_ * b_) / (a_ * (1 - b_)) if a_ * (1 - b_) > 1e-12 else 0.0
            wv = wisval(s_adj, s["conf"], s["inter"], up, ms, mc, mi, mu)
            ok = s["inter"] > 0 and uPQ >= Config.MIN_UTILITY - EPS
            if positive:
                ok = ok and frequent(ev) and wv >= 1 - EPS
            else:
                X, Y = sl[r["ante"][0]].to_numpy(bool), sl[r["cons"][0]].to_numpy(bool)
                ok = ok and frequent(X) and frequent(Y) and not frequent(X & Y)
                sX = wp[X].sum() / n if adj else X.mean()
                sY = wp[Y].sum() / n if adj else Y.mean()
                ok = ok and iwisval(wv, sX, sY, ms) >= 2 - EPS
            n_ok += bool(ok)
        cov = n_ok / max(len(evaluated), 1)
        rows.append(dict(rule=r["form"], type=r["type"], reported_coverage=r["coverage"],
                         recomputed_coverage=cov,
                         verified=abs(cov - r["coverage"]) < 1e-9 and cov >= Config.MIN_COVERAGE - EPS))
    return rows


def validate_run(t, items, ctx, final, evaluated):
    """Verification + temporal hold-out (mine on earlier intervals, test on the last one) +
    leave-one-location-out persistence. `t` is the relabelled transaction table."""
    ms, mc = Config.MIN_SUPPORT, Config.MIN_CONFIDENCE
    ver = verify_wisrule(t, final, evaluated, ctx)
    for r, v in zip(final, ver):
        r["verified"] = v["verified"]
    out = dict(verified=f"{sum(v['verified'] for v in ver)}/{len(ver)}")
    tgs = sorted(t.orig_tg.unique())
    if len(tgs) >= 2:
        train, test = t[t.orig_tg.isin(tgs[:-1])], t[t.orig_tg == tgs[-1]]
        tr_rules = mine_design(train, items, ctx)[0] if len(train) else []
        p, c, l = persistence(test, tr_rules, ms, mc)
        out.update(temporal_persistence=p, temporal_test_conf=c, temporal_test_lift=l,
                   train_rules=len(tr_rules))
    else:
        out.update(temporal_persistence=np.nan, temporal_test_conf=np.nan,
                   temporal_test_lift=np.nan, train_rules=np.nan)
    locs = sorted(t.orig_loc.unique())
    lolo = []
    if len(locs) >= 2:
        for loc in locs:
            rs = mine_design(t[t.orig_loc != loc], items, ctx)[0]
            lolo.append(persistence(t[t.orig_loc == loc], rs, ms, mc)[0])
    out["lolo_persistence"] = float(np.nanmean(lolo)) if lolo else np.nan
    return out


SUMMARY_COLUMNS = [
    "location_dimension", "time_selection", "design", "design_label", "context", "algorithm", "ms",
    "behaviour", "context_level", "context_in_frequent", "items_mode", "n_items", "flagged", "ua",
    "slices", "rules", "positive", "negative", "partial_rules", "raw_slice_rules", "max_coverage",
    "added_vs_no_context", "removed_vs_no_context", "temporal_persistence", "temporal_test_conf",
    "temporal_test_lift", "train_rules", "lolo_persistence", "jaccard_vs_A_none", "verified",
    "context_cases"]


# =============================================================================
# SECTION 10c: MENU HELPERS
# =============================================================================
def ask_value(prompt, default, cast=float, check=None):
    """Ask for one value; Enter keeps the default."""
    while True:
        raw = input(f"  {prompt} [{default}]: ").strip()
        if raw == "":
            return default
        try:
            v = cast(raw)
            if check is None or check(v):
                return v
        except ValueError:
            pass
        print("  invalid value, try again")


def ask_yes_no(prompt, default=True):
    d = "Y/n" if default else "y/N"
    while True:
        raw = input(f"  {prompt} [{d}]: ").strip().lower()
        if raw == "":
            return default
        if raw in ("y", "yes"):
            return True
        if raw in ("n", "no"):
            return False
        print("  please answer y or n")


def parse_floats(s):
    return [float(x) for x in str(s).split(",") if x.strip()]


def settings_line():
    return (f"ms={Config.MIN_SUPPORT} | mc={Config.MIN_CONFIDENCE} | mi={Config.MIN_INTEREST} | "
            f"mu={Config.MIN_UPII} | min utility={Config.MIN_UTILITY} | max itemset={Config.MAX_ITEMSET_SIZE} | "
            f"min count={Config.MIN_SUPPORT_COUNT} | levels={Config.N_LEVELS} | detrend={Config.DETREND} | "
            f"year group={Config.YEAR_GROUP_SIZE} | min rows/slice={Config.MIN_ROWS_PER_SLICE} | "
            f"min coverage={Config.MIN_COVERAGE:.0%} | collapse={Config.COLLAPSE_EQUIVALENT_ITEMS}")


def menu_flagged(loc_mode, names, default):
    print(f"\nWhich {loc_mode}s should be treated as special cases? (your expert judgement)")
    for i, n in enumerate(names, 1):
        print(f"  [{i}] {n}")
    dflt = ",".join(default) if default else "none"
    while True:
        raw = input(f"  numbers or names separated by commas (Enter = {dflt}): ").strip()
        if raw == "" and default:
            return list(default)
        picks = []
        for x in raw.split(","):
            x = x.strip()
            if not x:
                continue
            if x.isdigit() and 1 <= int(x) <= len(names):
                picks.append(names[int(x) - 1])
            elif x in names:
                picks.append(x)
            else:
                picks = None
                break
        if picks:
            return picks
        print("  select at least one valid location")


# =============================================================================
# SECTION 10d: SELF-TEST (paper's worked example, Sect. 4.2.1)
# =============================================================================
def selftest():
    u = upii(0.6, 0.7, 0.6, 0.6, 0.6, 0.5)
    wv = wisval(0.5, 0.712, 0.17, u, 0.3, 0.5, 0.05, 0.5)
    print(f"UPII = {u:.3f}   (paper: 0.553)")
    print(f"WisVal = {wv:.6f} (paper: 1)")
    assert abs(u - 0.553) < 0.001 and abs(wv - 1) < 1e-9
    assert wisval(0.2, 0.712, 0.17, u, 0.3, 0.5, 0.05, 0.5) < 1      # support below ms -> rejected
    print("self-test OK")


# =============================================================================
# SECTION 11: MAIN
# =============================================================================
def _pct(v):
    return f"{v * 100:g}%"


def _parse_share(raw):
    """'20', '20%' or '0.2' -> 0.2"""
    raw = raw.strip().rstrip("%").strip()
    v = float(raw)
    return v / 100 if v > 1 else v


def ask_option(question, options, default=0, hint=None, custom=None):
    """Plain-language multiple-choice question.
    options : list of (label, value); default : index chosen when the user presses Enter;
    custom  : (prompt, parser) -> adds an 'other value' choice."""
    print(f"\n{question}")
    if hint:
        print(f"   ({hint})")
    for i, (label, _) in enumerate(options, 1):
        print(f"  [{i}] {label}{'   ← default' if i - 1 == default else ''}")
    if custom:
        print(f"  [O] other value")
    while True:
        raw = input("  → ").strip()
        if raw == "":
            return options[default][1]
        if custom and raw.lower() == "o":
            while True:
                txt = input(f"  {custom[0]}: ").strip()
                try:
                    return custom[1](txt)
                except (ValueError, TypeError):
                    print("  invalid value, try again")
        if raw.isdigit() and 1 <= int(raw) <= len(options):
            return options[int(raw) - 1][1]
        print("  invalid choice, try again")


def _shares(txt):
    vals = [_parse_share(x) for x in txt.split(",") if x.strip()]
    if not vals or not all(0 < v <= 1 for v in vals):
        raise ValueError
    return vals


def _one_share(txt):
    v = _parse_share(txt)
    if not 0 < v <= 1:
        raise ValueError
    return v


def _unit(txt):
    v = float(txt)
    if not 0 <= v <= 1:
        raise ValueError
    return v


PLAIN_DESIGN = {
    "A": "Separately for each time period AND each {loc} (recommended, as in the paper)",
    "B": "By time period only — all {locs} together",
    "C": "By {loc} only — all selected years together",
    "D": "By {loc} only, with the background condition judged year by year (time as context)",
    "E": "By time period only, with chosen {locs} treated as special cases (location as context)",
    "F": "All data together — no grouping",
}


def coverage_question(designs, loc):
    """Coverage question worded for the chosen grouping."""
    locs = loc + "s"
    if designs == ["A"]:
        where = f"every time period in every {loc}"
    elif all(d in ("B", "E") for d in designs):
        where = "every time period"
    elif all(d in ("C", "D") for d in designs):
        where = f"every {loc}"
    else:
        where = "every group"
    return (f"Must the rule be true in {where} (100%), or is it enough in most of them?",
            f"share of the groups ({'time period × ' + loc if designs == ['A'] else 'as chosen above'}) "
            f"in which the rule must hold; e.g. with 15 groups, 60% = at least 9 of them")


# =============================================================================
# SECTION 10e: ONE ENGINE FOR COMMAND LINE AND DASHBOARD
#   run_analysis() is the only place where rules are mined. main() (command line) and
#   dashboard_run() (Streamlit page) both call it, so both always give the same rules.
# =============================================================================
def run_analysis(data, time_groups, chosen_tg, province, designs, contexts, supports,
                 flagged=None, ua=DEFAULT_UA, validate=False, loc_modes=("province",), verbose=True):
    """Mine every (location dimension x ms x design x context) run with the current Config.
    Returns (results, summary rows, report selections, multi)."""
    say = print if verbose else (lambda *a, **k: None)
    loc_modes = list(loc_modes)
    flagged = flagged or {}
    tgs = list(time_groups) if chosen_tg == "all" else [chosen_tg]
    one_prov = province != "all"
    loc_word = "province" if loc_modes == ["province"] else "sector" if loc_modes == ["sector"] else \
        "province/sector"
    lvl, inf = Config.CONTEXT_LEVEL, Config.CONTEXT_IN_FREQUENT
    bname = "v3" if (lvl, inf) == ("record", True) else "custom"
    items_mode = Config.ITEM_SET
    # ---- RUN ------------------------------------------------------------------------------------
    Config.MIN_SUPPORT = supports[0]
    say(f"\n   Settings: {settings_line()}")
    say(f"   how common (ms): {', '.join(_pct(s) for s in supports)} | groupings: {','.join(designs)} | "
          f"context: v3 record-level | items: {items_mode} | double-check: {validate}")
    results, summary = {}, []
    multi = not (len(loc_modes) == 1 and len(supports) == 1 and len(designs) == 1 and len(contexts) == 1)
    for lm in loc_modes:
        trans_lm, items_all = build_transactions(data, lm, time_groups)
        trans_lm = trans_lm[trans_lm.time_group.isin(tgs)]
        if one_prov and lm == "province":
            trans_lm = trans_lm[trans_lm.location == province]
        trans_lm = trans_lm.reset_index(drop=True)
        loc_ctx = register_location_context(trans_lm, lm, flagged[lm], ua) if "E" in designs else None
        say(f"\n→ {province}: {len(trans_lm)} records (years)" if one_prov else
              f"\n→ {lm}s: {len(trans_lm)} records (year × {lm}), {trans_lm.location.nunique()} {lm}s"
              + (f"; special cases: {flagged[lm]} (+{ua})" if loc_ctx else ""))
        for ms in supports:
            Config.MIN_SUPPORT = ms
            base_cache = {}
            for d in designs:
                if d == "E":
                    ctx_list = [loc_ctx]
                elif d == "D":
                    ctx_list = [c for c in contexts if c in Config.NUMERIC_CONTEXTS]
                    if not ctx_list:
                        say("   grouping D skipped: it needs a numeric background condition")
                else:
                    ctx_list = contexts
                for ctx in ctx_list:
                    items = select_items(items_all, ctx, items_mode)
                    t = relabel(trans_lm, d)
                    final, partial, raw, evaluated, log = mine_design(t, items, ctx)
                    algo = ("Algorithm 1 (categorical context, utility adjustment)"
                            if ctx in Config.CATEGORICAL_CONTEXTS
                            else "Algorithm 2 (numeric context, support adjustment)")
                    row = dict(location_dimension=province if one_prov else lm, time_selection=chosen_tg, design=d,
                               design_label=DESIGNS[d]["label"], context=ctx or "none",
                               algorithm=algo.split(" (")[0], ms=ms, behaviour=bname,
                               context_level=lvl, context_in_frequent=inf, items_mode=items_mode,
                               n_items=len(items), flagged=",".join(flagged.get(lm, [])) if d == "E" else "",
                               ua=ua if d == "E" else "", slices=len(evaluated), rules=len(final),
                               positive=sum(r["type"] == "positive" for r in final),
                               negative=sum(r["type"] == "negative" for r in final),
                               partial_rules=len(partial), raw_slice_rules=len(raw),
                               max_coverage=max_coverage(raw, evaluated))
                    if validate:
                        forms = {r["form"] for r in final}
                        for key in ((BASE_DESIGN[d], tuple(items)), ("A", tuple(items))):
                            if key not in base_cache:
                                base_cache[key] = {r["form"] for r in
                                                   mine_design(relabel(trans_lm, key[0]), items, None)[0]}
                        base = base_cache[(BASE_DESIGN[d], tuple(items))]
                        ref = base_cache[("A", tuple(items))]
                        row.update(added_vs_no_context=len(forms - base),
                                   removed_vs_no_context=len(base - forms),
                                   jaccard_vs_A_none=(len(forms & ref) / len(forms | ref)
                                                      if (forms | ref) else np.nan))
                        row.update(validate_run(t, items, ctx, final, evaluated))
                    cases = sorted({c for r in final for c in r["context_cases"]}
                                   - {"context normal", "no context"})
                    row["context_cases"] = " | ".join(cases)[:300]
                    summary.append(row)
                    lname = province if one_prov else lm
                    key = lname if not multi else f"{lname} | grouping {d} | {ctx or 'no context'} | ms={_pct(ms)}"
                    sc = dict(run_id=datetime.now().strftime("%Y%m%d_%H%M%S"), time_selection=chosen_tg,
                              context=ctx or "none", algorithm=algo.split(" (")[0],
                              detrend=Config.DETREND, levels=Config.N_LEVELS,
                              year_group_size=Config.YEAR_GROUP_SIZE, min_support=ms,
                              min_confidence=Config.MIN_CONFIDENCE, min_interest=Config.MIN_INTEREST,
                              min_upii=Config.MIN_UPII, min_utility=Config.MIN_UTILITY,
                              required_coverage=Config.MIN_COVERAGE,
                              collapse_equivalent=Config.COLLAPSE_EQUIVALENT_ITEMS,
                              context_level=lvl, context_in_frequent=inf, design=d,
                              behaviour=bname, items_mode=items_mode, flagged=row["flagged"], ua=row["ua"])
                    results[key] = dict(log=log, evaluated=evaluated, final=final, partial=partial,
                                        scenario=sc, algo=algo)
                    msg = (f"   [{d}] {ctx or 'no context':<28} common ≥ {_pct(ms):>4} | groups {len(evaluated):>2}"
                           f" | rules kept (in ≥ {Config.MIN_COVERAGE:.0%} of groups): {len(final):>4} "
                           f"({row['positive']} positive, {row['negative']} negative)")
                    if validate:
                        msg += (f" | re-checked {row['verified']} | hold in later years "
                                f"{row['temporal_persistence']:.0%}")
                        if not one_prov:
                            msg += f" | hold in left-out {lm} {row['lolo_persistence']:.0%}"
                    say(msg, flush=True)
    Config.MIN_SUPPORT = supports[0]
    if not results:
        raise ValueError("nothing was mined (check the grouping / background-condition combination)")

    # ---- OUTPUT ------------------------------------------------------------------------------------
    first = next(iter(results.values()))
    sel = {
        "Years analysed": chosen_tg if chosen_tg == "all" else
        f"{chosen_tg} ({time_groups[chosen_tg][0]}–{time_groups[chosen_tg][1]})",
        "Years per time period": Config.YEAR_GROUP_SIZE,
        "Province(s)": (province if one_prov else "all provinces") if loc_modes == ["province"]
        else ", ".join(loc_modes),
        "Grouping": f"by time period within {province}" if one_prov else "; ".join(f"{d} = {PLAIN_DESIGN[d].format(loc=loc_word, locs=loc_word + 's')}"
                              for d in designs),
        "Background condition (context)": ", ".join(c or "none" for c in contexts) if designs != ["E"]
        else location_context_name(loc_modes[0]),
        "Algorithm": first["algo"] if not multi else
        "Algorithm 2 (numeric context) / Algorithm 1 (categorical context), per run",
        "How common (minimum support)": ", ".join(_pct(s) for s in supports)
                                        + f", and at least {Config.MIN_SUPPORT_COUNT} years",
        "How reliable (minimum confidence)": _pct(Config.MIN_CONFIDENCE),
        "Fixed: minimum average utility (importance)": Config.MIN_UTILITY,
        "How widespread (minimum share of groups)": _pct(Config.MIN_COVERAGE),
        "Fixed: minimum interest / UPII": f"{Config.MIN_INTEREST} / {Config.MIN_UPII}",
        "Fixed: items": f"year-on-year change, {Config.N_LEVELS} levels (Low/High), at most "
                        f"{Config.MAX_ITEMSET_SIZE} items per itemset, {items_mode} item set",
        "Fixed: minimum years per group": Config.MIN_ROWS_PER_SLICE,
        "Fixed: context handling": f"v3 (record level = {lvl}, used in frequent-itemset step = {inf})",
        "_contexts": contexts,
    }
    if "E" in designs:
        sel["Grouping E special cases"] = "; ".join(f"{k}: {', '.join(v)}" for k, v in flagged.items())
        sel["Grouping E extra importance (Ua)"] = ua
    num_ctx = [c for c in contexts if c in Config.NUMERIC_CONTEXTS]
    if num_ctx:
        sel["Normal range of the background condition"] = "; ".join(
            f"{c} {Config.NUMERIC_CONTEXTS[c]['lo']:.3g} to {Config.NUMERIC_CONTEXTS[c]['hi']:.3g}"
            for c in num_ctx)
    sel["Double-check"] = ("every rule re-computed from the raw data; tested on the last period after "
                           "mining earlier periods" + ("" if one_prov else "; tested on each left-out location")
                           if validate else "not run")

    return results, summary, sel, multi


# ---- dashboard entry point ------------------------------------------------------------------
import copy as _copy
import tempfile as _tempfile
import threading as _threading

_CONFIG_DEFAULTS = {k: _copy.deepcopy(v) for k, v in vars(Config).items()
                    if not k.startswith("__") and not callable(v)}
_ENGINE_LOCK = _threading.Lock()           # Config is module-global: one run at a time


def reset_config():
    """Put every Config value back to the value written in this file (dashboard reruns must not
    inherit settings, normal ranges or the design-E context of a previous run)."""
    for k, v in _CONFIG_DEFAULTS.items():
        setattr(Config, k, _copy.deepcopy(v))


DASHBOARD_OPTIONS = dict(
    year_group=[5, 7, 10],
    support=[0.05, 0.10, 0.20, 0.25],
    confidence=[0.50, 0.75, 0.90],
    coverage=[1.0, 0.80, 0.60],
    ua=[0.05, 0.10, 0.20],
)


def dashboard_run(db_path, year_group=10, time="all", province="all", design="A", context=None,
                  support=0.20, confidence=0.75, coverage=0.60, flagged=None, ua=DEFAULT_UA,
                  validate=False, make_report=True):
    """Same pipeline as the command line, for one run chosen in the dashboard's drop-downs.
    Returns a dict with the results, run summary, report selections, the rules CSV exactly as the
    command line writes it, and (optionally) the Word report as bytes."""
    with _ENGINE_LOCK:
        reset_config()
        Config.DB_PATH = str(db_path)
        Config.YEAR_GROUP_SIZE = int(year_group)
        Config.MIN_CONFIDENCE = float(confidence)
        Config.MIN_COVERAGE = float(coverage)
        conn = connect()
        try:
            data = load_data(conn)
        finally:
            conn.close()
        time_groups = make_time_groups(*data["years"])
        if time != "all" and time not in time_groups:
            raise ValueError(f"Unknown time period {time}; options: {list(time_groups)} or all")
        if province != "all":
            names = sorted(data["province"].location.dropna().unique())
            match = [p for p in names if p.lower() == str(province).lower()]
            if not match:
                raise ValueError(f"Unknown province {province}; options: {names} or all")
            province = match[0]
        designs = ["A"] if province != "all" else [design]
        if designs == ["D"] and context not in Config.NUMERIC_CONTEXTS:
            raise ValueError("Grouping D needs a numeric background condition")
        fl = {}
        if "E" in designs:
            names = sorted(data["province"].location.dropna().unique())
            fl = {"province": [p for p in (flagged or DEFAULT_FLAGGED["province"]) if p in names]}
            if not fl["province"]:
                raise ValueError("Grouping E needs at least one special-case province")
        results, summary, sel, multi = run_analysis(
            data, time_groups, time, province, designs, [context], [float(support)], flagged=fl, ua=ua,
            validate=validate, verbose=False)
        first = next(iter(results.values()))
        sm = pd.DataFrame(summary).reindex(columns=SUMMARY_COLUMNS)
        with _tempfile.TemporaryDirectory() as tmp:
            base = os.path.join(tmp, "WisRule_Report")
            import contextlib, io as _io
            with contextlib.redirect_stdout(_io.StringIO()):
                export_rules_csv(base + "_rules.csv", results, first["scenario"])
                rules_csv = open(base + "_rules.csv", "rb").read()
                report = None
                if make_report and HAVE_DOCX:
                    write_report(base, sel, results, summary=sm if multi or validate else None)
                    if os.path.exists(base + ".docx"):
                        report = open(base + ".docx", "rb").read()
        return dict(results=results, summary=sm, selections=sel, time_groups=time_groups,
                    years=data["years"], province=province, design=designs[0], rules_csv=rules_csv,
                    report_docx=report, settings=settings_line())


def main():
    ap = argparse.ArgumentParser(
        description="WisRule v3 on energy.db. Without arguments every choice is asked as a plain-language "
                    "question; choices given on the command line are not asked again. Fixed settings are "
                    "listed in Config (marked FIXED).")
    ap.add_argument("--db", default=Config.DB_PATH)
    ap.add_argument("--out-dir", default=Config.OUT_DIR)
    ap.add_argument("--year-group", type=int, help="years per time period (default 10)")
    ap.add_argument("--time", help="T1, T2, ... or 'all'")
    ap.add_argument("--province", help="Punjab | Sindh | KPK | Balochistan | AJK | all (default all)")
    ap.add_argument("--location", help=argparse.SUPPRESS)   # hidden: 'sector' / 'both' only to reproduce
                                                            # earlier results; sectors give no usable rules
    ap.add_argument("--design", help="grouping A-F (default A), comma list or 'all'")
    ap.add_argument("--context", help="background condition: variable name, 'none', 'all' or a comma list")
    ap.add_argument("--flagged", help="grouping E: special-case locations, comma-separated "
                                      "(default for provinces: AJK,Balochistan)")
    ap.add_argument("--ua", type=float, help=f"grouping E: extra importance Ua (default {DEFAULT_UA})")
    ap.add_argument("--supports", help="how common: minimum support, e.g. 0.2 or 10,20 (percent)")
    ap.add_argument("--mc", type=float, help="how reliable: minimum confidence, e.g. 0.75")
    ap.add_argument("--min-coverage", type=float, help="share of groups the rule must hold in, e.g. 0.6")
    ap.add_argument("--validate", dest="validate", action="store_true", default=False,
                    help="double-check every rule and test it on unseen years / locations")
    ap.add_argument("--no-validate", dest="validate", action="store_false")
    ap.add_argument("--report", choices=["full", "summary"])
    ap.add_argument("--batch", action="store_true", help="never ask; use defaults for everything not given")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()

    Config.DB_PATH, Config.OUT_DIR = args.db, args.out_dir
    for attr, val in (("YEAR_GROUP_SIZE", args.year_group), ("MIN_COVERAGE", args.min_coverage),
                      ("MIN_CONFIDENCE", args.mc)):
        if val is not None:
            setattr(Config, attr, val)
    supports = _shares(args.supports) if args.supports else [Config.MIN_SUPPORT]
    lvl, inf = Config.CONTEXT_LEVEL, Config.CONTEXT_IN_FREQUENT
    bname = "v3" if (lvl, inf) == ("record", True) else "custom"
    items_mode = Config.ITEM_SET
    ask = not args.batch and not (args.time and args.context and (args.location or args.province))

    print("=" * 70)
    print(" WisRule — Wise Association Rules on the Pakistani Energy Database")
    print("=" * 70)
    conn = connect()
    data = load_data(conn)
    conn.close()
    y0, y1 = data["years"]
    print(f"\nData: {y0}–{y1}. Press Enter at any question to accept the default.")

    # ---- 1. YEARS PER PERIOD -----------------------------------------------------------
    if args.year_group is None and ask:
        Config.YEAR_GROUP_SIZE = ask_option(
            "How many years should one time period cover?",
            [("5 years", 5), ("7 years", 7), ("10 years", 10)], default=2,
            #hint="shorter periods show changes over time but leave fewer years per group",
            custom=("number of years (at least 5)", lambda t: int(t) if int(t) >= 5 else int("x")))
    time_groups = make_time_groups(y0, y1)
    print("   time periods: " + ", ".join(f"{k} = {s}–{e}" for k, (s, e) in time_groups.items()))

    # ---- 2. YEARS TO ANALYSE ---------------------------------------------------------------
    if args.time is None and ask:
        opts = [(f"{k} only ({s}–{e})", k) for k, (s, e) in time_groups.items()] + [("All years", "all")]
        chosen_tg = ask_option("Which time period do you want to analyze?", opts, default=len(opts) - 1)
    else:
        chosen_tg = "all" if (args.time or "all").lower() == "all" else args.time
        if chosen_tg != "all" and chosen_tg not in time_groups:
            sys.exit(f"Unknown time period '{chosen_tg}'. Options: {list(time_groups)} or all")
    tgs = list(time_groups) if chosen_tg == "all" else [chosen_tg]

    # ---- 3. WHICH PROVINCE --------------------------------------------------------------------
    # Sectors were removed from the menu: with each sector as its own group no rule survives, and the
    # pooled sector rules are mostly artefacts of missing values (electricity-only / gas-only sectors).
    ch = args.location or "province"
    if ch not in ("province", "sector", "both"):
        sys.exit("--location must be province, sector or both")
    loc_modes = ["province", "sector"] if ch == "both" else [ch]
    province = "all"
    if loc_modes == ["province"]:
        names = sorted(data["province"].location.dropna().unique())
        order = [p for p in PROVINCE_ORDER if p in names] + [p for p in names if p not in PROVINCE_ORDER]
        if args.province is None and ask:
            province = ask_option("Which province do you want to analyse?",
                                  [(p, p) for p in order] + [("All provinces (recommended for the paper)", "all")],
                                  default=len(order))
                                  #hint="all provinces: a rule must hold across provinces and periods; one "
                                  #     "province: the rule must hold across that province's time periods"
        elif args.province and args.province.lower() != "all":
            match = [p for p in names if p.lower() == args.province.strip().lower()]
            if not match:
                sys.exit(f"Unknown province '{args.province}'. Options: {order} or all")
            province = match[0]
    one_prov = province != "all"
    loc_word = "province" if loc_modes == ["province"] else "sector" if loc_modes == ["sector"] else \
        "province/sector"
    if one_prov and len(tgs) == 1:
        print(f"   note: one province and one time period make a single group, so every rule found in "
              f"{province} {chosen_tg} is kept")

    # ---- 4. GROUPING (design) ---------------------------------------------------------------
    if one_prov:
        designs = ["A"]
        if args.design and args.design.upper() != "A":
            print(f"   note: with one province only grouping by time period is used (design A)")
        print(f"   grouping: by time period within {province}")
    elif args.design is None and ask:
        opts = [(f"{DESIGNS[k]['label']}  [{k}]", [k]) for k in DESIGNS]
        opts.append(("Try every grouping and compare them  [A–F]", list(DESIGNS)))
        designs = ask_option("Do you want to evaluate across time, location, or both?", opts, default=0)
                             #hint="a rule is first found inside each group, then kept if it holds in "
                             #     "enough groups"
    else:
        designs = list(DESIGNS) if (args.design or "A").lower() == "all" else \
            [d.strip().upper() for d in (args.design or "A").split(",") if d.strip()]
        bad = [d for d in designs if d not in DESIGNS]
        if bad:
            sys.exit(f"Unknown design(s) {bad}; options: {list(DESIGNS)}")

    # ---- 5. BACKGROUND CONDITION (context) -----------------------------------------------------
    ctx_options = list(Config.NUMERIC_CONTEXTS) + list(Config.CATEGORICAL_CONTEXTS)
    if args.context is None and ask and designs != ["E"]:
        allowed = list(Config.NUMERIC_CONTEXTS) if designs == ["D"] else ctx_options
        opts = [] if designs == ["D"] else [("No background condition", [None])]
        for c in allowed:
            info = Config.VARIABLE_INFO.get(c, (c, ""))[0]
            if c in Config.NUMERIC_CONTEXTS:
                cfg = Config.NUMERIC_CONTEXTS[c]
                rng = f"normal range {cfg['lo']:.3g} to {cfg['hi']:.3g}"
            else:
                rng = f"special value: {Config.CATEGORICAL_CONTEXTS[c]['abnormal']}"
            opts.append((f"{c} — {info} ({rng})", [c]))
        opts.append(("Try each one and compare", ([] if designs == ["D"] else [None]) + allowed))
        contexts = ask_option("Which value do you want to use as the economic/environmental context?", opts, default=0)
                              #hint="in years when the condition is outside its normal range, rules "
                              #     "are weighted up or down"
    else:
        raw = (args.context or "none").strip()
        if raw.lower() == "all":
            contexts = [None] + ctx_options
        else:
            contexts = [None if c.strip().lower() == "none" else c.strip() for c in raw.split(",") if c.strip()]
            bad = [c for c in contexts if c is not None and c not in ctx_options]
            if bad:
                sys.exit(f"Unknown context(s) {bad}. Options: {ctx_options}")

    # ---- 6. GROUPING E: special-case locations ------------------------------------------------
    flagged = {}
    ua = args.ua if args.ua is not None else DEFAULT_UA
    if "E" in designs:
        for lm in loc_modes:
            names = sorted(data[lm].location.dropna().unique())
            if args.flagged:
                fl = [x.strip() for x in args.flagged.split(",") if x.strip() in names]
            elif ask:
                fl = menu_flagged(lm, names, [n for n in DEFAULT_FLAGGED.get(lm, []) if n in names])
            else:
                fl = [n for n in DEFAULT_FLAGGED.get(lm, []) if n in names]
            if not fl:
                sys.exit(f"grouping E needs special-case {lm}s (--flagged); options: {names}")
            flagged[lm] = fl
        if args.ua is None and ask:
            ua = ask_option("How much extra importance should rules about these special cases get?",
                            [("A little (+0.05)", 0.05), ("Some (+0.10)", 0.10), ("A lot (+0.20)", 0.20)],
                            default=1, hint="added to the importance rating (0–1) of the rule's variables, "
                                            "in proportion to the rule's years that come from these cases",
                            custom=("value between 0 and 1", _unit))

    # ---- 7. HOW COMMON (minimum support) -------------------------------------------------------
    if args.supports is None and ask:
        supports = ask_option(
            "How common must a rule be to matter?",
            [("5% of the years in a group", [0.05]), ("10%", [0.10]), ("20%", [0.20]), ("25%", [0.25]),
             ("Compare several values", "several")],
            default=2, #hint="share of years in a group in which the whole rule occurs; "
                       #     "it must also occur in at least 3 years",
            custom=("percent, e.g. 15", lambda t: [_one_share(t)]))
        if supports == "several":
            while True:
                try:
                    supports = _shares(input("  percents separated by commas, e.g. 10,20,25: "))
                    break
                except ValueError:
                    print("  invalid value, try again")

    # ---- 8. HOW RELIABLE (minimum confidence) -----------------------------------------------------
    if args.mc is None and ask:
        Config.MIN_CONFIDENCE = ask_option(
            "How reliable must the rule be?",
            [("50% — the 'then' part follows at least half the time", 0.50),
             ("75% — three times out of four", 0.75), ("90% — almost always", 0.90)],
            default=1, #hint="when the 'if' part happens, how often must the 'then' part happen too",
            custom=("percent, e.g. 80", _one_share))

    # ---- 10. HOW WIDESPREAD (minimum coverage) ------------------------------------------------------
    if args.min_coverage is None and ask and designs != ["F"]:
        q, h = coverage_question(designs, loc_word)
        if one_prov:
            q = f"Must the rule be true in every province and time period (100%), or is it enough in most of them?"
            h = f"share of {province}'s {len(tgs)} time period(s) in which the rule must hold; 60% = 2 of 3"
        Config.MIN_COVERAGE = ask_option(q, [("Every one (100%)", 1.0), ("Most of them (80%)", 0.80),
                                             ("60% is okay", 0.60)],
                                         default=2, hint=h, custom=("percent, e.g. 70", _one_share))

    # ---- DOUBLE-CHECK: not asked; off unless --validate is given -----------------------------------
    validate = bool(args.validate)

    try:
        results, summary, sel, multi = run_analysis(
            data, time_groups, chosen_tg, province, designs, contexts, supports, flagged=flagged, ua=ua,
            validate=validate, loc_modes=loc_modes)
    except ValueError as e:
        sys.exit(str(e))
    first = next(iter(results.values()))
    os.makedirs(Config.OUT_DIR, exist_ok=True)
    base = os.path.join(Config.OUT_DIR, f"WisRule_Report_{datetime.now():%Y%m%d_%H%M%S}")
    export_rules_csv(base + "_rules.csv", results, first["scenario"])
    sm = pd.DataFrame(summary).reindex(columns=SUMMARY_COLUMNS)
    sm.to_csv(base + "_summary.csv", index=False, encoding="utf-8-sig")
    print(f"✔ Saved run summary → {base}_summary.csv   ({len(sm)} runs)")
    report = args.report or ("full" if len(results) <= 12 else "summary")
    if ask and args.report is None and len(results) > 1:
        report = ask_option(f"The Word report covers {len(results)} runs. What should it contain?",
                            [("Summary table and the rules of every run", "full"),
                             ("Summary table only", "summary")], default=0 if len(results) <= 12 else 1)
    write_report(base, sel, results if report == "full" else {}, summary=sm if multi or validate else None)
    tot = sum(len(r["final"]) for r in results.values())
    print(f"\nSummary: {tot} rules kept over {len(results)} run(s) "
          f"(each holds in ≥ {Config.MIN_COVERAGE:.0%} of its groups).")


if __name__ == "__main__":
    main()
