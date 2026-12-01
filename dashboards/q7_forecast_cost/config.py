# Configuration for the Forecasted Producer Cost dashboard (Question 7).

from core.cost_forecast import COST_TECHS

# The three build-out cases the engine prices.
CASE_WORDS = {
    "Minimum RE": "Little clean power",
    "Reference": "The planned build-out",
    "RE 50%": "Half clean power",
}

DEFAULT_CASE = "Reference"

# Technologies shown.
TECHS_SHOWN = [t for t in COST_TECHS if t != "Other RE"]

# Palette matched to the platform design system
GREEN = "#10B981"
BLUE = "#00A6FB"
AMBER = "#F59E0B"
RED = "#EF4444"
PURPLE = "#A78BFA"
TEAL = "#14B8A6"
CYAN = "#22D3EE"
SLATE = "#94A3B8"
LIGHT = "#CBD5E1"
TEXT = "#E2E8F0"
