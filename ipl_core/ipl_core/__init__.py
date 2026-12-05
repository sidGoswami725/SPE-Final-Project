"""Shared Cricsheet parsing, match-state and feature engineering for the IPL Live Win Predictor.

Public interfaces follow docs/contracts.md.
"""

from ipl_core.features import FEATURE_COLUMNS, FEATURE_VERSION

__version__ = "0.0.1.dev0"
__all__ = ["FEATURE_COLUMNS", "FEATURE_VERSION", "__version__"]
