"""M4 modelling helpers shared by train_models.py and evaluate_test.py.

- Loading a split refuses the 2026 hold-out and any row that is terminal or unlabelled.
- The feature matrix is exactly `ipl_core.FEATURE_COLUMNS`; metadata never enters it.
- Both models are one scikit-learn Pipeline: preprocessing (one-hot with handle_unknown="ignore") +
  estimator, the bundle format of contract section 2.
"""

from __future__ import annotations

import hashlib
import json
import platform
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.linear_model import LogisticRegression
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, QuantileTransformer, StandardScaler
from xgboost import XGBClassifier

from ipl_core import FEATURE_COLUMNS, FEATURE_VERSION
from ipl_core.features import CATEGORICAL_FEATURES, NUMERIC_FEATURES
from ipl_core.metrics import evaluate, per_match

M4_SPLITS = ("train", "validation", "test")     # the 2026 hold-out is not used in M4
STATE, MATCH_BALANCED = "state", "match_balanced"
LIBRARIES = ("numpy", "pandas", "scikit-learn", "xgboost", "joblib")
CATEGORY_DTYPES = {c: str for c in CATEGORICAL_FEATURES}


# --------------------------------------------------------------------------------------------------
# Data
# --------------------------------------------------------------------------------------------------

def load_split(data_dir: Path, split: str) -> pd.DataFrame:
    """Training/evaluation rows of one split, checked: non-terminal, labelled, from that split only."""
    if split not in M4_SPLITS:
        raise ValueError(f"split {split!r} is not used in M4 (allowed: {M4_SPLITS}); the 2026 hold-out stays untouched")
    return _read_split(data_dir, split)


def _read_split(data_dir: Path, split: str) -> pd.DataFrame:
    """The checked rows of any split, with no split policy. Training, selection and test code call
    `load_split`, which refuses the hold-out; only the one-time ml/evaluate_holdout.py reads it here."""
    manifest = json.loads((data_dir / "manifest.json").read_text())
    if manifest["feature_version"] != FEATURE_VERSION or manifest["feature_columns"] != list(FEATURE_COLUMNS):
        raise ValueError(f"{data_dir} was built for feature version {manifest['feature_version']}, "
                         f"ipl_core is version {FEATURE_VERSION}")
    path = data_dir / f"{split}.csv"
    expected = manifest["files"][path.name]["sha256"]
    if sha256_file(path) != expected:
        raise ValueError(f"{path} does not match its manifest checksum; rebuild with ml/build_datasets.py")
    df = pd.read_csv(path, dtype={**CATEGORY_DTYPES, "match_id": str, "outcome": str}, keep_default_na=False,
                     na_values={c: [""] for c in ("delivery_seq", "required_run_rate", "label")})
    problems = []
    if (df["split"] != split).any():
        problems.append("rows from another split")
    if (df["is_terminal"] != 0).any() or (df["outcome"] != "").any():
        problems.append("terminal states")
    if df["label"].isna().any() or not df["label"].isin([0, 1]).all():
        problems.append("missing or invalid labels")
    if df[list(FEATURE_COLUMNS)].isna().any().any():
        problems.append("missing feature values")
    if problems:
        raise ValueError(f"{path}: {', '.join(problems)}")
    df["label"] = df["label"].astype(int)
    return df


def feature_frame(df: pd.DataFrame) -> pd.DataFrame:
    """The model input: exactly the nine contract features, in order. Nothing else is passed to a model."""
    return df.loc[:, list(FEATURE_COLUMNS)]


def sha256_file(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def training_weights(df: pd.DataFrame, scheme: str) -> np.ndarray:
    """State weights: all 1, or equal total weight per match (mean weight 1 in both cases)."""
    if scheme == STATE:
        return np.ones(len(df))
    if scheme == MATCH_BALANCED:
        states_per_match = df.groupby("match_id")["match_id"].transform("size").to_numpy()
        return (len(df) / df["match_id"].nunique()) / states_per_match
    raise ValueError(f"unknown weighting {scheme!r}")


def base_rate_from_training(train: pd.DataFrame) -> tuple[float, int, int]:
    """Section 7 base rate: chasing-team wins / usable training matches, one count per match."""
    match_labels = train.groupby("match_id")["label"].first()
    return float(match_labels.mean()), int(match_labels.sum()), int(len(match_labels))


# --------------------------------------------------------------------------------------------------
# Pipelines
# --------------------------------------------------------------------------------------------------

def one_hot() -> OneHotEncoder:
    return OneHotEncoder(handle_unknown="ignore")


def logistic_regression(C: float, scaler: str, seed: int, quantiles: int, max_iter: int) -> Pipeline:
    if scaler == "standard":
        numeric = StandardScaler()
    elif scaler == "quantile":
        numeric = QuantileTransformer(n_quantiles=quantiles, output_distribution="normal", subsample=None,
                                      random_state=seed)
    else:
        raise ValueError(f"unknown scaler {scaler!r}")
    pre = ColumnTransformer([("numeric", numeric, list(NUMERIC_FEATURES)),
                             ("categorical", one_hot(), list(CATEGORICAL_FEATURES))])
    return Pipeline([("preprocess", pre),
                     ("model", LogisticRegression(C=C, max_iter=max_iter, solver="lbfgs"))])


def xgboost(params: dict, seed: int) -> Pipeline:
    pre = ColumnTransformer([("numeric", "passthrough", list(NUMERIC_FEATURES)),
                             ("categorical", one_hot(), list(CATEGORICAL_FEATURES))])
    model = XGBClassifier(objective="binary:logistic", eval_metric="logloss", random_state=seed, **params)
    return Pipeline([("preprocess", pre), ("model", model)])


def fit(pipe: Pipeline, train: pd.DataFrame, weights: np.ndarray) -> Pipeline:
    pipe.fit(feature_frame(train), train["label"].to_numpy(), model__sample_weight=weights)
    if list(pipe.feature_names_in_) != list(FEATURE_COLUMNS):
        raise AssertionError("pipeline was fitted on columns other than FEATURE_COLUMNS")
    return pipe


def predict(pipe: Pipeline, df: pd.DataFrame) -> np.ndarray:
    return pipe.predict_proba(feature_frame(df))[:, 1]


# --------------------------------------------------------------------------------------------------
# Evaluation helpers
# --------------------------------------------------------------------------------------------------

def metrics(df: pd.DataFrame, probs, bins: int = 10) -> dict:
    return evaluate(df["label"].tolist(), [float(p) for p in probs], df["match_id"].tolist(), bins=bins)


def per_match_frame(df: pd.DataFrame, probs) -> pd.DataFrame:
    m = per_match(df["label"].tolist(), [float(p) for p in probs], df["match_id"].tolist())
    return pd.DataFrame.from_dict(m, orient="index").sort_index()


def paired_bootstrap(a: pd.DataFrame, b: pd.DataFrame, metric: str, resamples: int, seed: int) -> dict:
    """Match-level paired bootstrap of mean(a) - mean(b) for a per-match metric (negative: a is lower)."""
    if not a.index.equals(b.index):
        raise ValueError("per-match frames must cover the same matches")
    diff = (a[metric] - b[metric]).to_numpy()
    rng = np.random.default_rng(seed)
    means = diff[rng.integers(0, len(diff), size=(resamples, len(diff)))].mean(axis=1)
    lo, hi = np.percentile(means, [2.5, 97.5])
    return {"difference": float(diff.mean()), "ci95": [float(lo), float(hi)],
            "share_below_zero": float((means < 0).mean()), "matches": int(len(diff))}


def group_masks(df: pd.DataFrame, groups: dict) -> dict[str, list[tuple[str, pd.Series]]]:
    """Analysis slices from the config: chase stage, wickets remaining, required run rate."""
    balls_bowled = 120 - df["balls_remaining"]
    out = {
        "stage": [(label, balls_bowled.between(lo, hi)) for label, lo, hi in groups["stage"]],
        "wickets_remaining": [(label, df["wickets_remaining"].between(lo, hi))
                              for label, lo, hi in groups["wickets_remaining"]],
        "required_run_rate": [(label, (df["required_run_rate"] >= lo) &
                               ((df["required_run_rate"] < hi) if hi is not None else True))
                              for label, lo, hi in groups["required_run_rate"]],
    }
    return out


def group_metrics(df: pd.DataFrame, probs: np.ndarray, groups: dict) -> dict:
    """State-weighted metrics, counts, mean prediction and observed win rate within each group."""
    result = {}
    for family, slices in group_masks(df, groups).items():
        rows = []
        covered = np.zeros(len(df), dtype=bool)
        for label, mask in slices:
            mask = mask.to_numpy() if hasattr(mask, "to_numpy") else np.asarray(mask)
            covered |= mask
            if not mask.any():
                rows.append({"group": label, "n_states": 0})
                continue
            sub = df[mask]
            m = metrics(sub, probs[mask])
            rows.append({"group": label, "n_states": int(mask.sum()), "n_matches": m["n_matches"],
                         "mean_predicted": float(probs[mask].mean()), "observed": float(sub["label"].mean()),
                         **m["state_weighted"]})
        if not covered.all():
            raise AssertionError(f"analysis groups for {family} do not cover every state")
        result[family] = rows
    return result


def venue_metrics(df: pd.DataFrame, probs: np.ndarray, train_venues: set[str]) -> dict:
    """Metrics for each venue absent from training, all unseen venues together, and seen venues."""
    unseen_mask = ~df["venue"].isin(train_venues).to_numpy()
    out = {"unseen_venues": [], "groups": {}}
    for venue in sorted(df.loc[unseen_mask, "venue"].unique()):
        mask = (df["venue"] == venue).to_numpy()
        out["unseen_venues"].append({"venue": venue, **summary(df[mask], probs[mask])})
    for name, mask in (("unseen venues", unseen_mask), ("seen venues", ~unseen_mask)):
        if mask.any():
            out["groups"][name] = summary(df[mask], probs[mask])
    return out


def summary(df: pd.DataFrame, probs: np.ndarray) -> dict:
    m = metrics(df, probs)
    return {"n_matches": m["n_matches"], "n_states": m["n_states"],
            "match_weighted": m["match_weighted"], "state_weighted": m["state_weighted"]}


def library_versions() -> dict:
    from importlib.metadata import version
    return {"python": platform.python_version(), **{lib: version(lib) for lib in LIBRARIES},
            "matplotlib": version("matplotlib"), "ipl-core": version("ipl-core")}
