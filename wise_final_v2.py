#!/usr/bin/env python3
"""
WisRule on energy.db  --  VERSION 2
==================================
Changes vs. wise_final_corrected.py (found by analysing a real run: 2,913 "rules" that were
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
  python wise_final_corrected.py                      # interactive menus
  python wise_final_corrected.py --time all --context eco_gdp_growth_pct --location province
  python wise_final_corrected.py --selftest           # checks the paper's worked example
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
    MIN_ROWS_PER_SLICE = 6       # a (time x location) slice needs >= this many rows

    # ---- Thresholds (ms, mc, mi, mu in the paper) ---------------------------
    MIN_SUPPORT        = 0.25    # ms
    MIN_SUPPORT_COUNT  = 3       # absolute floor: itemset must occur in >= 3 rows
    MIN_CONFIDENCE     = 0.75    # mc
    MIN_INTEREST       = 0.08    # mi
    MIN_UPII           = 0.30    # mu in eq. (17): threshold on UPII
    MIN_UTILITY        = 0.60    # item-level utility floor (Table 4 of the paper)
    MAX_ITEMSET_SIZE   = 3       # Apriori level-wise candidate generation up to k
    MAX_FISHER_P       = None    # e.g. 0.05: keep a rule only if a one-sided Fisher exact test of
                                 # "A and B occur together more than chance" has p <= this value.
                                 # Small slices (9 rows) otherwise produce many perfect-looking rules.
    BUCKET_WITHIN_TIME_GROUP = True   # Low/Mid/High computed inside each time interval
    DETREND = "yoy"              # "yoy"    : items describe the year-on-year change
                                 # "linear" : items describe the residual from a linear trend
                                 # "none"   : items describe the raw level (trend dominates!)
    N_LEVELS = 3                 # 3 = Low/Mid/High terciles, 2 = Low/High around the median
    COLLAPSE_EQUIVALENT_ITEMS = True   # merge items that cover identical rows in a slice
    MAX_ALIASES_SHOWN = 4
    REQUIRE_LOCATION_ITEM = True # a rule must contain >= 1 location-level item (loc_*),
                                 # otherwise national-only rules repeat identically in every
                                 # location and the location intersection means nothing

    # ---- Intersection over time x location -----------------------------------
    MIN_COVERAGE     = 1.00      # 1.0 = strict paper definition (rule in EVERY slice)
    PARTIAL_COVERAGE = 0.60      # extra table: rules valid in >= 60 % of slices
    MAX_PARTIAL_ROWS = 25

    # ---- UTILITY factor: expert weights per VARIABLE (0..1) ------------------
    # Replace with the weights your domain expert gives you.
    ITEM_UTILITY = {
        "re_capacity_mw": 0.75, "re_gen_solar_gwh": 0.80, "re_gen_wind_gwh": 0.80,
        "re_gen_hydro_gwh": 0.85, "re_gen_coal_gwh": 0.90, "re_gen_gas_gwh": 0.85,
        "re_gen_nuclear_gwh": 0.70, "re_share_hydro_pct": 0.85,
        "re_share_solar_pct": 0.80, "re_share_wind_pct": 0.80, "re_demand_gwh": 0.90,
        "ov_total_primary_supply_toe": 0.85, "ov_total_final_consumption_toe": 0.85,
        "ov_supply_consumption_gap_toe": 0.95, "ov_total_losses_toe": 0.90,
        "ov_savings_pct": 0.80, "td_losses_gwh": 0.90,
        "el_installed_capacity_mw": 0.75, "el_generation_gwh": 0.85,
        "el_imports_gwh": 0.90, "el_consumption_gwh": 0.85,
        "ng_production_bcf": 0.85, "ng_consumption_bcf": 0.85, "ng_gap_bcf": 0.95,
        "lng_imports_bcf": 0.90, "eco_gdp_growth_pct": 0.70, "co2_emissions_t": 0.80,
        "der_td_loss_pct": 0.90, "der_gas_gap_pct": 0.95, "der_elec_import_pct": 0.90,
        "loc_elec_prov_gwh": 0.80, "loc_elec_sector_gwh": 0.80, "loc_gas_sector_bcf": 0.80,
    }
    DEFAULT_UTILITY = 0.50

    # ---- CONTEXT factor -------------------------------------------------------
    # Algorithm 2 (numeric): normal range [lo, hi] per context variable.
    NUMERIC_CONTEXTS = {
        "eco_gdp_growth_pct": dict(lo=2.0,  hi=6.0),
        "re_share_hydro_pct": dict(lo=22.0, hi=32.0),
        "ov_savings_pct":     dict(lo=6.0,  hi=9.0),
    }
    # Algorithm 1 (categorical): abnormal value + utility adjustment Ua (U = Ui +/- Ua)
    CATEGORICAL_CONTEXTS = {
        "ov_sustainability_class": dict(abnormal="Unsustainable", ua=0.10, sign=+1),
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
    ("fact_renewable_energy", "capacity_mw",              "re_capacity_mw"),
    ("fact_renewable_energy", "gen_solar_gwh",            "re_gen_solar_gwh"),
    ("fact_renewable_energy", "gen_wind_gwh",             "re_gen_wind_gwh"),
    ("fact_renewable_energy", "gen_hydro_gwh",            "re_gen_hydro_gwh"),
    ("fact_renewable_energy", "gen_coal_gwh",             "re_gen_coal_gwh"),
    ("fact_renewable_energy", "gen_gas_gwh",              "re_gen_gas_gwh"),
    ("fact_renewable_energy", "gen_nuclear_gwh",          "re_gen_nuclear_gwh"),
    ("fact_renewable_energy", "share_hydro_pct",          "re_share_hydro_pct"),
    ("fact_renewable_energy", "share_solar_pct",          "re_share_solar_pct"),
    ("fact_renewable_energy", "share_wind_pct",           "re_share_wind_pct"),
    ("fact_renewable_energy", "demand_gwh",               "re_demand_gwh"),
    ("fact_energy_overview",  "total_primary_supply_toe",    "ov_total_primary_supply_toe"),
    ("fact_energy_overview",  "total_final_consumption_toe", "ov_total_final_consumption_toe"),
    ("fact_energy_overview",  "supply_consumption_gap_toe",  "ov_supply_consumption_gap_toe"),
    ("fact_energy_overview",  "total_losses_toe",            "ov_total_losses_toe"),
    ("fact_energy_overview",  "savings_pct",                 "ov_savings_pct"),
    ("fact_energy_overview",  "sustainability_class",        "ov_sustainability_class"),  # categorical
    ("fact_td_losses",        "td_losses_gwh",            "td_losses_gwh"),
    ("fact_elec_generation",  "installed_capacity_mw",    "el_installed_capacity_mw"),
    ("fact_elec_generation",  "generation_gwh",           "el_generation_gwh"),
    ("fact_elec_generation",  "imports_gwh",              "el_imports_gwh"),
    ("fact_elec_generation",  "consumption_gwh",          "el_consumption_gwh"),
    ("fact_natural_gas",      "production_bcf",           "ng_production_bcf"),
    ("fact_natural_gas",      "consumption_bcf",          "ng_consumption_bcf"),
    ("fact_natural_gas",      "gap_bcf",                  "ng_gap_bcf"),
    ("fact_lng_imports",      "imports_bcf",              "lng_imports_bcf"),
    ("fact_economic_indicators", "gdp_growth_pct",        "eco_gdp_growth_pct"),
]
CATEGORICAL_VARS = {"ov_sustainability_class"}


def connect():
    if not os.path.exists(Config.DB_PATH):
        raise FileNotFoundError(f"Cannot find {Config.DB_PATH}")
    return sqlite3.connect(Config.DB_PATH)


def load_data(conn):
    yr = pd.read_sql("SELECT year_id, calendar_year FROM dim_year", conn)

    # ---- national, year-level table ------------------------------------------
    cols = {}
    for table, col, name in NATIONAL_SPEC:
        d = pd.read_sql(f"SELECT year_id, {col} FROM {table}", conn)
        d = d.merge(yr, on="year_id").set_index("calendar_year")[col]
        cols[name] = d
    co2 = pd.read_sql("SELECT calendar_year, co2_emissions_t FROM fact_co2_emissions", conn)
    cols["co2_emissions_t"] = co2.set_index("calendar_year")["co2_emissions_t"]
    nat = pd.DataFrame(cols).sort_index()
    nat.index.name = "calendar_year"

    # derived ratios (less trend-driven than raw levels)
    nat["der_td_loss_pct"]     = nat.td_losses_gwh / nat.el_generation_gwh * 100
    nat["der_gas_gap_pct"]     = nat.ng_gap_bcf / nat.ng_consumption_bcf * 100
    nat["der_elec_import_pct"] = nat.el_imports_gwh / nat.el_consumption_gwh * 100

    # ---- location-level tables -----------------------------------------------
    prov = pd.read_sql(
        "SELECT f.year_id, p.province_name AS location, f.consumption_gwh AS loc_elec_prov_gwh "
        "FROM fact_elec_province_consumption f JOIN dim_province p USING(province_id)", conn
    ).merge(yr, on="year_id").drop(columns="year_id")

    esec = pd.read_sql(
        "SELECT f.year_id, s.sector_name AS location, f.consumption_gwh AS loc_elec_sector_gwh "
        "FROM fact_elec_sector_consumption f JOIN dim_sector s USING(sector_id)", conn
    ).merge(yr, on="year_id").drop(columns="year_id")
    gsec = pd.read_sql(
        "SELECT f.year_id, s.sector_name AS location, f.consumption_bcf AS loc_gas_sector_bcf "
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


SUFFIX = {"none": "", "yoy": ":chg", "linear": ":res"}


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
    nat_vars = [c for c in raw_nat.columns if c not in CATEGORICAL_VARS and c != exclude_var]
    nat_x = pd.DataFrame({c: detrend(raw_nat[c], Config.DETREND) for c in nat_vars})
    nat_x["time_group"] = [year_to_group(y, time_groups) for y in nat_x.index]

    loc = data[loc_mode].copy().sort_values(["location", "calendar_year"]).reset_index(drop=True)
    loc_vars = [c for c in loc.columns if c.startswith("loc_")]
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
class NoContext:
    label = "none"

    def support(self, s, is_positive, mask=None):
        return s, "no context"

    def utility(self, u):
        return u


class NumericContext:
    """Algorithm 2 -- Procedure Supp_context, eqs. (8)-(11), Table 1."""

    def __init__(self, name, value, lo, hi):
        self.label, self.value, self.lo, self.hi = name, value, lo, hi

    def _diff(self, gap, c):
        d = gap * 100.0 / max(abs(c), 1e-9)          # percentage difference
        if Config.CONTEXT_CAP_PCT is not None:
            d = min(d, Config.CONTEXT_CAP_PCT)
        return d

    def support(self, s, is_positive, mask=None):
        c = self.value
        if c is None or pd.isna(c):
            return s, "context unavailable"
        if c > self.hi:                                         # eqs. (8), (9)
            d = self._diff(c - self.hi, c)
            new = s * (1 - d / 100) if is_positive else s * (1 + d / 100)
            return float(np.clip(new, 0, 1)), f"{c:.2f} > {self.hi} -> supp {'DOWN' if is_positive else 'UP'} {d:.0f}%"
        if c < self.lo:                                         # eqs. (10), (11)
            d = self._diff(self.lo - c, c)
            new = s * (1 + d / 100) if is_positive else s * (1 - d / 100)
            return float(np.clip(new, 0, 1)), f"{c:.2f} < {self.lo} -> supp {'UP' if is_positive else 'DOWN'} {d:.0f}%"
        return s, "context normal"

    def utility(self, u):
        return u


class CategoricalContext:
    """Algorithm 1 -- Procedure adjustUtility:  U = Ui +/- Ua when context is abnormal."""

    def __init__(self, name, value, abnormal, ua, sign):
        self.label, self.value, self.abnormal, self.ua, self.sign = name, value, abnormal, ua, sign

    @property
    def is_abnormal(self):
        return self.value is not None and not pd.isna(self.value) and self.value == self.abnormal

    def support(self, s, is_positive, mask=None):
        return s, (f"context '{self.value}' abnormal -> utility {'+' if self.sign > 0 else '-'}{self.ua}"
                   if self.is_abnormal else "context normal")

    def utility(self, u):
        if not self.is_abnormal:
            return u
        return float(np.clip(u + self.sign * self.ua, 0, 1))


# =============================================================================
# SECTION 6: CORE MINING OF ONE (TIME x LOCATION) SLICE
# =============================================================================
def frequent_itemsets(masks, n, min_count):
    """Level-wise Apriori on bit-masks. Items of the same variable never co-occur."""
    var_of = {i: i.split("=")[0] for i in masks}
    freq = {}
    for it, m in masks.items():
        c = popcount(m)
        if c >= min_count:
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
            if c >= min_count:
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
    uP_, uQ_, uPQ_ = ctx.utility(uP), ctx.utility(uQ), ctx.utility(uPQ)   # Algorithm 1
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
        its.sort(key=lambda i: (not i.startswith("loc_"), -item_utility(i), i))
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
    M = sl[item_cols].to_numpy(dtype=bool)
    masks = {}
    for j, name in enumerate(item_cols):
        idx = np.flatnonzero(M[:, j])
        if len(idx) >= min_count:
            masks[name] = sum(1 << int(i) for i in idx)
    if not masks:
        return []
    aliases = {}
    if Config.COLLAPSE_EQUIVALENT_ITEMS:
        masks, aliases = _collapse(masks)
    freq = frequent_itemsets(masks, n, min_count)
    rules = []

    # ---------------- POSITIVE rules  A => B  (WisVal == 1) ------------------
    for itemset, (rule_mask, s_xy) in freq.items():
        if len(itemset) < 2:
            continue
        if Config.REQUIRE_LOCATION_ITEM and not any(i.startswith("loc_") for i in itemset):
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
    sup1 = {i: popcount(masks[i]) / n for i in singles}
    for X, Y in itertools.permutations(singles, 2):
        if X.split("=")[0] == Y.split("=")[0]:
            continue
        # skip tautologies: X's equivalence class already contains another level of Y's variable
        vx = {i.split("=")[0] for i in [X] + aliases.get(X, [])}
        vy = {i.split("=")[0] for i in [Y] + aliases.get(Y, [])}
        if vx & vy:
            continue
        if Config.REQUIRE_LOCATION_ITEM and not (X.startswith("loc_") or Y.startswith("loc_")):
            continue
        c_xy = popcount(masks[X] & masks[Y])
        if c_xy >= min_count:
            continue
        sX, sY, sXY = sup1[X], sup1[Y], c_xy / n
        uX, uY, uXY = item_utility(X), item_utility(Y), itemset_utility([X, Y])
        full = (1 << n) - 1
        mX, mY = masks[X], masks[Y]
        variants = (
            (True,  False, 1 - sX, sY,     sY - sXY,               full & ~mX & mY),
            (False, True,  sX,     1 - sY, sX - sXY,               mX & ~mY & full),
            (True,  True,  1 - sX, 1 - sY, 1 - sX - sY + sXY,      full & ~mX & ~mY),
        )
        for neg_a, neg_c, sP, sQ, sPQ, ev_mask in variants:
            m = _passes(sP, sQ, sPQ, uX, uY, uXY, ctx, False, sA=sX, sB=sY, mask=ev_mask, n=n)
            if m:
                rules.append(_decorate(dict(
                    type="negative", ante=[X], cons=[Y], neg_a=neg_a, neg_c=neg_c,
                    form=_fmt([X], [Y], neg_a, neg_c), **m), aliases))
    return rules


# ---------------- Algorithm 1 / Algorithm 2 wrappers --------------------------
def algorithm_1_categorical(sl, item_cols, ctx_name):
    """Algorithm 1: categorical context -> adjust UTILITY by Ua."""
    cfg = Config.CATEGORICAL_CONTEXTS[ctx_name]
    vals = sl[f"ctx::{ctx_name}"].dropna()
    if len(vals) == 0:
        value = None
    else:                                                    # Ck[i] for this interval:
        share = (vals == cfg["abnormal"]).mean()             # abnormal if >= X % of its years
        value = cfg["abnormal"] if share >= Config.CATEGORICAL_ABNORMAL_SHARE else "normal"
    ctx = CategoricalContext(ctx_name, value, cfg["abnormal"], cfg["ua"], cfg["sign"])
    return mine_slice(sl, item_cols, ctx)


def algorithm_2_numeric(sl, item_cols, ctx_name):
    """Algorithm 2: numeric context -> adjust SUPPORT (Supp_context)."""
    if ctx_name is None:
        return mine_slice(sl, item_cols, NoContext())
    cfg = Config.NUMERIC_CONTEXTS[ctx_name]
    value = sl[f"ctx::{ctx_name}"].mean()                     # Ck[i] for this interval
    ctx = NumericContext(ctx_name, value, cfg["lo"], cfg["hi"])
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
            rules = algo(sl, item_cols, ctx_name)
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
    out.sort(key=lambda x: (-x["coverage"], -x["upii"], -x["support"]))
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
    "Items are Low/Mid/High (or Low/High) of the year-on-year change (':chg') or of the residual from a "
    "linear trend (':res') when Config.DETREND is not 'none'; a rule such as A:chg=High ⇒ B:chg=Low means "
    "'in years when A grew unusually fast, B grew unusually slowly'. With DETREND='none' levels are used and "
    "trending indicators become interchangeable.",
    "Items that cover exactly the same rows of a slice are collapsed into one representative item; "
    "'Stands for' is the number of equivalent rules a row represents (full list in the CSV, column 'aliases').",
    "Algorithm 2 (numeric context) adjusts the support of a rule with eqs. (8)-(11); "
    "Algorithm 1 (categorical context) adjusts utility by Ua. The context value of a time interval "
    "is the mean (numeric) or the abnormal-year share (categorical) over that interval, i.e. Ck[i] in the paper.",
    "UPII follows the paper's worked example (0.553); the printed eq. (15) differs from the example by "
    "Supp(A) vs U(B)Supp(B). WisVal/iWisVal use eqs. (17)/(19).",
    "Confidence is supp(A∪B)/supp(A) (the worked example's 0.712 is not CPIR of its own inputs). "
    "Every rule must also be positively correlated (interest > 0).",
    "Negative rules are mined between single items X,Y that are frequent while X∪Y is infrequent.",
    "The percentage difference in eqs. (8)-(11) is capped at Config.CONTEXT_CAP_PCT; utilities and normal "
    "context ranges in Config are placeholders for expert-supplied values.",
    "UPII is not bounded by 1 (utility-weighted supports), so values slightly above 1 can occur.",
    "Final ruleset = intersection over all evaluated time x location slices (strict, as in the paper). "
    "Rules valid in most but not all slices are listed separately.",
]


def _rule_rows(rules):
    return [[r["form"], str(r["represents"]), f"{r['n_slices']}/{r['n_total']}", f"{r['support']:.3f}",
             f"{r['confidence']:.3f}", f"{r['interest']:.3f}", f"{r['upii']:.3f}",
             f"{r['utility']:.3f}", "; ".join(r["context_cases"])] for r in rules]


HEADERS = ["Rule", "Stands for", "Slices", "Support", "Confidence", "Interest", "UPII", "Utility", "Context case(s)"]


RULE_COLUMNS = ["dimension", "set", "type", "rule", "antecedent", "consequent", "neg_antecedent",
                "neg_consequent", "coverage", "n_slices", "n_total", "support", "confidence",
                "interest", "upii", "utility", "represents", "aliases", "time_groups",
                "locations", "context_cases",
                # --- scenario columns: which run produced the rule ---
                "run_id", "time_selection", "context", "algorithm", "detrend", "levels",
                "year_group_size", "min_support", "min_confidence", "min_interest", "min_upii",
                "min_utility", "required_coverage", "collapse_equivalent"]


def export_rules_csv(path, results, scenario):
    """One row per rule; read by wisrule_cluster.py. `scenario` = settings of this run."""
    rows = []
    sc = [scenario[k] for k in RULE_COLUMNS[21:]]
    for dim, res in results.items():
        for kind, rules in (("final", res["final"]), ("partial", res["partial"])):
            for r in rules:
                rows.append([dim, kind, r["type"], r["form"], " | ".join(r["ante"]), " | ".join(r["cons"]),
                             r["neg_a"], r["neg_c"], round(r["coverage"], 4), r["n_slices"], r["n_total"],
                             round(r["support"], 4), round(r["confidence"], 4), round(r["interest"], 4),
                             round(r["upii"], 4), round(r["utility"], 4), r["represents"], r["aliases"],
                             " | ".join(r["time_groups"]), " | ".join(r["locations"]),
                             " | ".join(r["context_cases"])] + sc)
    pd.DataFrame(rows, columns=RULE_COLUMNS).to_csv(path, index=False, encoding="utf-8-sig")
    print(f"✔ Saved rules CSV   → {path}   ({len(rows)} rules)")
    return path


def write_report(path_base, selections, results):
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
    t = doc.add_heading("WisRule Report — Wise Association Rules (energy.db)", level=0)
    t.alignment = WD_ALIGN_PARAGRAPH.CENTER
    doc.add_paragraph(f"Generated: {datetime.now():%Y-%m-%d %H:%M}")

    doc.add_heading("Selections and thresholds", level=1)
    for k, v in selections.items():
        p = doc.add_paragraph()
        p.add_run(f"{k}: ").bold = True
        p.add_run(str(v))

    def table(rules):
        tb = doc.add_table(rows=1, cols=len(HEADERS))
        tb.style = "Light Grid Accent 1"
        for i, h in enumerate(HEADERS):
            tb.rows[0].cells[i].text = h
        for row in _rule_rows(rules):
            cells = tb.add_row().cells
            for i, v in enumerate(row):
                cells[i].text = v

    for dim, res in results.items():
        doc.add_heading(f"Location dimension: {dim}", level=1)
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
                doc.add_paragraph("None met all four wisdom dimensions in every time × location slice.")
            par = [r for r in res["partial"] if r["type"] == kind][:Config.MAX_PARTIAL_ROWS]
            if par:
                doc.add_heading(
                    f"{title} rules valid in ≥ {Config.PARTIAL_COVERAGE:.0%} of slices (not in the strict "
                    f"intersection; top {Config.MAX_PARTIAL_ROWS})", level=3)
                table(par)
        doc.add_heading("Slice log", level=2)
        for s in res["log"]:
            doc.add_paragraph(f"{s[0]} × {s[1]}: {s[2]} rows — {s[3]}", style="List Bullet")

    doc.add_heading("Method notes", level=1)
    for n in NOTES:
        doc.add_paragraph(n, style="List Bullet")
    out = path_base + ".docx"
    doc.save(out)
    print(f"\n✔ Saved Word report → {out}")
    return out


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
        required_coverage=Config.MIN_COVERAGE, collapse_equivalent=Config.COLLAPSE_EQUIVALENT_ITEMS)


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
# SECTION 10: SELF-TEST (paper's worked example, Sect. 4.2.1)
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
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=Config.DB_PATH)
    ap.add_argument("--out-dir", default=Config.OUT_DIR)
    ap.add_argument("--time", help="T1, T2, ... or 'all'")
    ap.add_argument("--context", help="context variable name, or 'none'")
    ap.add_argument("--location", help="province | sector | both")
    ap.add_argument("--year-group", type=int, help="years per time interval (default Config)")
    ap.add_argument("--detrend", choices=["none", "yoy", "linear"])
    ap.add_argument("--levels", type=int, choices=[2, 3])
    ap.add_argument("--min-coverage", type=float, help="1.0 = rule in every slice (paper)")
    ap.add_argument("--no-collapse", action="store_true", help="keep equivalent items separate")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()
    if args.selftest:
        return selftest()
    Config.DB_PATH, Config.OUT_DIR = args.db, args.out_dir
    if args.year_group:
        Config.YEAR_GROUP_SIZE = args.year_group
    if args.detrend:
        Config.DETREND = args.detrend
    if args.levels:
        Config.N_LEVELS = args.levels
    if args.min_coverage is not None:
        Config.MIN_COVERAGE = args.min_coverage
    if args.no_collapse:
        Config.COLLAPSE_EQUIVALENT_ITEMS = False

    print("=" * 70)
    print(" WisRule — Wise Association Rules on the Pakistani Energy Database")
    print("=" * 70)
    conn = connect()
    data = load_data(conn)
    conn.close()
    time_groups = make_time_groups(*data["years"])
    print(f"\nYears {data['years'][0]}–{data['years'][1]}; time groups: "
          + ", ".join(f"{k}={s}–{e}" for k, (s, e) in time_groups.items()))

    # ---- 1. TIME ---------------------------------------------------------------
    if args.time is None:
        labels = [f"{k} ({s}–{e})" for k, (s, e) in time_groups.items()]
        ch = ask_choice("Select TIME group:", labels, allow_all=True)
        chosen_tg = "all" if ch == "all" else ch.split()[0]
    else:
        chosen_tg = args.time if args.time.lower() != "all" else "all"
    tgs = list(time_groups) if chosen_tg == "all" else [chosen_tg]

    # ---- 2. CONTEXT ------------------------------------------------------------
    ctx_options = list(Config.NUMERIC_CONTEXTS) + list(Config.CATEGORICAL_CONTEXTS)
    if args.context is None:
        ctx_name = ask_choice("Select CONTEXT variable (numeric → Algorithm 2, categorical → Algorithm 1):",
                              ctx_options, allow_none=True)
    else:
        ctx_name = None if args.context.lower() == "none" else args.context
        if ctx_name is not None and ctx_name not in ctx_options:
            sys.exit(f"Unknown context '{ctx_name}'. Options: {ctx_options}")
    algo_name = ("Algorithm 1 (categorical context, utility adjustment)"
                 if ctx_name in Config.CATEGORICAL_CONTEXTS
                 else "Algorithm 2 (numeric context, support adjustment)")

    # ---- 3. LOCATION -----------------------------------------------------------
    if args.location is None:
        ch = ask_choice("Select LOCATION dimension:", ["province", "sector", "both"])
    else:
        ch = args.location
    loc_modes = ["province", "sector"] if ch == "both" else [ch]

    results = {}
    for lm in loc_modes:
        print(f"\n→ Mining location dimension: {lm}   [{algo_name}]")
        trans, item_cols = build_transactions(data, lm, time_groups, exclude_var=ctx_name)
        print(f"   {len(trans)} transactions, {len(item_cols)} items, {trans.location.nunique()} locations")
        log, rules, evaluated = run_wisrule(trans, item_cols, tgs, ctx_name)
        final, partial = intersect_rules(rules, evaluated)
        results[lm] = dict(log=log, evaluated=evaluated, final=final, partial=partial)
        print(f"   slices evaluated: {len(evaluated)} | raw slice-rules: {len(rules)} | "
              f"in every slice: {len(final)} | ≥{Config.PARTIAL_COVERAGE:.0%}: {len(partial)}")

    sel = {
        "Time group": chosen_tg, "Context variable": ctx_name or "none", "Algorithm": algo_name,
        "Location dimension(s)": ", ".join(loc_modes),
        "Minimum support (ms)": Config.MIN_SUPPORT, "Min support count": Config.MIN_SUPPORT_COUNT,
        "Minimum confidence (mc)": Config.MIN_CONFIDENCE, "Minimum interest (mi)": Config.MIN_INTEREST,
        "Minimum UPII (mu)": Config.MIN_UPII, "Minimum item utility": Config.MIN_UTILITY,
        "Max itemset size": Config.MAX_ITEMSET_SIZE, "Year-group size": Config.YEAR_GROUP_SIZE,
        "Required slice coverage": Config.MIN_COVERAGE,
        "Detrending": Config.DETREND, "Levels": Config.N_LEVELS,
        "Equivalent items collapsed": Config.COLLAPSE_EQUIVALENT_ITEMS,
    }
    os.makedirs(Config.OUT_DIR, exist_ok=True)
    base = os.path.join(Config.OUT_DIR, f"WisRule_Report_{datetime.now():%Y%m%d_%H%M%S}")
    scenario = dict(
        run_id=datetime.now().strftime("%Y%m%d_%H%M%S"), time_selection=chosen_tg,
        context=ctx_name or "none", algorithm=algo_name.split(" (")[0],
        detrend=Config.DETREND, levels=Config.N_LEVELS, year_group_size=Config.YEAR_GROUP_SIZE,
        min_support=Config.MIN_SUPPORT, min_confidence=Config.MIN_CONFIDENCE,
        min_interest=Config.MIN_INTEREST, min_upii=Config.MIN_UPII, min_utility=Config.MIN_UTILITY,
        required_coverage=Config.MIN_COVERAGE, collapse_equivalent=Config.COLLAPSE_EQUIVALENT_ITEMS)
    export_rules_csv(base + "_rules.csv", results, scenario)
    write_report(base, sel, results)
    tot = sum(len(r["final"]) for r in results.values())
    print(f"\nSummary: {tot} wise rules in the strict intersection.")


if __name__ == "__main__":
    main()
