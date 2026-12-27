"""Baselines the Severity shadow model must beat before being considered
useful (see train_severity_model.py). Both baselines are fit/predicted
per-fold inside the same cross-validation loop as the real models, so they
see exactly the same train/test splits - a fair comparison, not a
precomputed constant.

Nothing in this module executes on import.
"""

from __future__ import annotations

import pandas as pd


class GlobalMajorityBaseline:
    """Predicts the single most frequent Severity in the training fold,
    regardless of input - the weakest sensible baseline."""

    def fit(self, X: pd.DataFrame, y: pd.Series) -> "GlobalMajorityBaseline":
        self._majority_class = y.value_counts().idxmax()
        return self

    def predict(self, X: pd.DataFrame) -> list[str]:
        return [self._majority_class] * len(X)


class PerPrimaryProblemMajorityBaseline:
    """Predicts the most frequent Severity for that row's Primary_Problem,
    learned from the training fold - this is the STRONGER baseline (see
    the dataset audit: e.g. Water Deficit rows are ~92% High), and is the
    one a real model must beat, not just the global baseline."""

    def fit(self, X: pd.DataFrame, y: pd.Series) -> "PerPrimaryProblemMajorityBaseline":
        frame = X.copy()
        frame["_y"] = y.values
        self._lookup = frame.groupby("Primary_Problem")["_y"].agg(lambda s: s.value_counts().idxmax()).to_dict()
        self._fallback = y.value_counts().idxmax()
        return self

    def predict(self, X: pd.DataFrame) -> list[str]:
        return [self._lookup.get(problem, self._fallback) for problem in X["Primary_Problem"]]
