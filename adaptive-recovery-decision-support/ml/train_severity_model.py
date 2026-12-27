"""Reproducible training/evaluation script for the Severity shadow model
(see docs/MODEL_TRAINING.md for the full methodology writeup).

Run with (from adaptive-recovery-decision-support/, inside its venv):

    python -m ml.train_severity_model

What this does, in order:
  1. Loads the 500-case reference spreadsheet, keeps the 447 rows with a
     non-null Severity (see ml/features.py - Healthy rows have no severity
     to predict).
  2. Runs stratified 5-fold cross-validation for three candidate models
     (Logistic Regression, Random Forest, Gradient Boosting via XGBoost)
     AND two baselines (global majority-class, per-Primary_Problem
     majority-class), all evaluated on the exact same folds.
  3. Prints/saves a comparison report (macro-F1, weighted-F1, per-class
     precision/recall, confusion matrix per model).
  4. Only if the best-performing candidate model's mean macro-F1 across
     folds beats the stronger baseline's mean macro-F1 does it get refit
     on the full labeled dataset and saved as a versioned artifact under
     model_artifacts/ for severity_model.py to load. If no candidate beats
     the baseline, NO model is saved, and this is reported explicitly -
     per the project requirement to never force model adoption.

This script deliberately never touches knowledge_base.py, fusion.py,
decision_engine.py, or app.py - it only reads the reference dataset and
writes files under model_artifacts/ and reports/.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.ensemble import RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import classification_report, confusion_matrix, f1_score
from sklearn.model_selection import StratifiedKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.utils.class_weight import compute_sample_weight

import config
from ml import features
from ml.baselines import GlobalMajorityBaseline, PerPrimaryProblemMajorityBaseline

try:
    from xgboost import XGBClassifier

    _XGBOOST_AVAILABLE = True
except ImportError:  # pragma: no cover - environment without xgboost installed
    _XGBOOST_AVAILABLE = False

RANDOM_SEED = 42
N_FOLDS = 5
MODEL_VERSION = "severity_shadow_v1"

ARTIFACTS_DIR = Path(__file__).resolve().parent.parent / "model_artifacts" / MODEL_VERSION
REPORTS_DIR = Path(__file__).resolve().parent.parent / "reports"


def _build_preprocessor() -> ColumnTransformer:
    return ColumnTransformer(
        transformers=[
            ("categorical", OneHotEncoder(handle_unknown="ignore"), features.CATEGORICAL_FEATURES),
            ("numeric", StandardScaler(), features.NUMERIC_FEATURES),
        ]
    )


def _build_candidate_models() -> dict:
    models = {
        "logistic_regression": Pipeline(
            steps=[
                ("preprocess", _build_preprocessor()),
                (
                    "model",
                    LogisticRegression(
                        max_iter=2000, class_weight="balanced", random_state=RANDOM_SEED
                    ),
                ),
            ]
        ),
        "random_forest": Pipeline(
            steps=[
                ("preprocess", _build_preprocessor()),
                (
                    "model",
                    RandomForestClassifier(
                        n_estimators=300,
                        class_weight="balanced",
                        random_state=RANDOM_SEED,
                    ),
                ),
            ]
        ),
    }
    if _XGBOOST_AVAILABLE:
        models["gradient_boosting_xgboost"] = Pipeline(
            steps=[
                ("preprocess", _build_preprocessor()),
                (
                    "model",
                    XGBClassifier(
                        n_estimators=300,
                        max_depth=4,
                        learning_rate=0.1,
                        random_state=RANDOM_SEED,
                        eval_metric="mlogloss",
                    ),
                ),
            ]
        )
    return models


def _dataset_checksum(dataset_path: Path) -> str:
    return hashlib.sha256(dataset_path.read_bytes()).hexdigest()


def _fit_predict_fold(model_name: str, pipeline: Pipeline, X_train, y_train, X_test):
    """XGBoost has no class_weight param (unlike sklearn estimators), so
    imbalance is handled via per-sample weights for that model only. It
    also requires integer-encoded labels internally (0..n_classes-1)
    rather than the string labels every other model here accepts
    directly - encode/decode around it only, never change the string
    labels anywhere else in the pipeline."""
    if model_name == "gradient_boosting_xgboost":
        from sklearn.preprocessing import LabelEncoder

        sample_weight = compute_sample_weight("balanced", y_train)
        label_encoder = LabelEncoder().fit(y_train)
        pipeline.fit(X_train, label_encoder.transform(y_train), model__sample_weight=sample_weight)
        return label_encoder.inverse_transform(pipeline.predict(X_test))
    pipeline.fit(X_train, y_train)
    return pipeline.predict(X_test)


def run() -> dict:
    df = features.load_training_frame(config.REFERENCE_DATASET_PATH)
    X = features.build_feature_frame(df)
    y = df[features.TARGET_COLUMN]

    print(f"[train_severity_model] Loaded {len(df)} labeled rows (Severity non-null) "
          f"out of 500 total reference cases.")
    print(f"[train_severity_model] Class distribution:\n{y.value_counts()}\n")

    candidates = _build_candidate_models()
    all_contenders = {
        "global_majority_baseline": GlobalMajorityBaseline(),
        "per_primary_problem_majority_baseline": PerPrimaryProblemMajorityBaseline(),
        **candidates,
    }

    skf = StratifiedKFold(n_splits=N_FOLDS, shuffle=True, random_state=RANDOM_SEED)
    fold_macro_f1 = {name: [] for name in all_contenders}
    fold_weighted_f1 = {name: [] for name in all_contenders}
    all_true, all_pred_by_model = [], {name: [] for name in all_contenders}

    for fold_idx, (train_idx, test_idx) in enumerate(skf.split(X, y), start=1):
        X_train, X_test = X.iloc[train_idx], X.iloc[test_idx]
        y_train, y_test = y.iloc[train_idx], y.iloc[test_idx]
        all_true.extend(y_test.tolist())

        for name, model in all_contenders.items():
            if name in ("global_majority_baseline", "per_primary_problem_majority_baseline"):
                model.fit(X_train, y_train)
                preds = model.predict(X_test)
            else:
                # Each fold needs a fresh, unfit clone of the pipeline so folds don't leak state.
                from sklearn.base import clone

                pipeline = clone(model)
                preds = _fit_predict_fold(name, pipeline, X_train, y_train, X_test)

            all_pred_by_model[name].extend(list(preds))
            fold_macro_f1[name].append(f1_score(y_test, preds, average="macro", zero_division=0))
            fold_weighted_f1[name].append(f1_score(y_test, preds, average="weighted", zero_division=0))

        print(f"[train_severity_model] Completed fold {fold_idx}/{N_FOLDS}.")

    # ---- Aggregate report ----
    report = {"n_labeled_rows": len(df), "n_folds": N_FOLDS, "random_seed": RANDOM_SEED, "models": {}}
    for name in all_contenders:
        mean_macro = float(np.mean(fold_macro_f1[name]))
        mean_weighted = float(np.mean(fold_weighted_f1[name]))
        report["models"][name] = {
            "mean_macro_f1": mean_macro,
            "std_macro_f1": float(np.std(fold_macro_f1[name])),
            "mean_weighted_f1": mean_weighted,
            "per_fold_macro_f1": fold_macro_f1[name],
            "classification_report": classification_report(
                all_true, all_pred_by_model[name], zero_division=0, output_dict=True
            ),
            "confusion_matrix": confusion_matrix(
                all_true, all_pred_by_model[name], labels=sorted(y.unique())
            ).tolist(),
            "confusion_matrix_labels": sorted(y.unique()),
        }

    stronger_baseline_f1 = report["models"]["per_primary_problem_majority_baseline"]["mean_macro_f1"]
    candidate_names = list(candidates.keys())
    best_candidate = max(candidate_names, key=lambda n: report["models"][n]["mean_macro_f1"])
    best_candidate_f1 = report["models"][best_candidate]["mean_macro_f1"]
    beats_baseline = best_candidate_f1 > stronger_baseline_f1

    report["stronger_baseline_name"] = "per_primary_problem_majority_baseline"
    report["stronger_baseline_mean_macro_f1"] = stronger_baseline_f1
    report["best_candidate_name"] = best_candidate
    report["best_candidate_mean_macro_f1"] = best_candidate_f1
    report["beats_stronger_baseline"] = beats_baseline

    print("\n[train_severity_model] ==== Cross-validation summary (mean macro-F1) ====")
    for name in all_contenders:
        print(f"  {name}: {report['models'][name]['mean_macro_f1']:.4f}")
    print(f"\n[train_severity_model] Stronger baseline ({report['stronger_baseline_name']}): "
          f"{stronger_baseline_f1:.4f}")
    print(f"[train_severity_model] Best candidate model ({best_candidate}): {best_candidate_f1:.4f}")
    print(f"[train_severity_model] Best candidate beats stronger baseline: {beats_baseline}")

    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    report_path = REPORTS_DIR / "severity_model_evaluation.json"
    report_path.write_text(json.dumps(report, indent=2, default=str))
    print(f"[train_severity_model] Full evaluation report written to {report_path}")

    if not beats_baseline:
        print(
            "\n[train_severity_model] NO MODEL SAVED. The best candidate "
            f"({best_candidate}) did not beat the per-Primary_Problem majority "
            "baseline on mean macro-F1 across folds. Per project requirements, "
            "model adoption is not forced - severity_model.py will report "
            "'unavailable' until a model clears this bar."
        )
        return report

    # ---- Refit best candidate on all labeled data and save the artifact ----
    final_pipeline = candidates[best_candidate]
    final_label_encoder = None
    if best_candidate == "gradient_boosting_xgboost":
        from sklearn.preprocessing import LabelEncoder

        sample_weight = compute_sample_weight("balanced", y)
        final_label_encoder = LabelEncoder().fit(y)
        final_pipeline.fit(X, final_label_encoder.transform(y), model__sample_weight=sample_weight)
    else:
        final_pipeline.fit(X, y)

    import joblib

    ARTIFACTS_DIR.mkdir(parents=True, exist_ok=True)
    # Saved as a dict (not the bare pipeline) so severity_model.py has one
    # consistent loading path regardless of algorithm - for non-XGBoost
    # models label_encoder is None and the pipeline's own string labels
    # are used directly.
    joblib.dump({"pipeline": final_pipeline, "label_encoder": final_label_encoder}, ARTIFACTS_DIR / "model.joblib")

    feature_schema = {
        "categorical_features": features.CATEGORICAL_FEATURES,
        "numeric_features": features.NUMERIC_FEATURES,
        "feature_columns_order": features.FEATURE_COLUMNS,
        "target_column": features.TARGET_COLUMN,
        "known_classes": {
            "Primary_Problem": features.KNOWN_PRIMARY_PROBLEMS,
            "Growth_Stage": features.KNOWN_GROWTH_STAGES,
            "Environmental_Stress_Class": features.KNOWN_ENVIRONMENTAL_CLASSES,
        },
        "severity_classes": sorted(y.unique()),
    }
    (ARTIFACTS_DIR / "feature_schema.json").write_text(json.dumps(feature_schema, indent=2))

    metadata = {
        "model_version": MODEL_VERSION,
        "algorithm": best_candidate,
        "training_timestamp_utc": datetime.now(timezone.utc).isoformat(),
        "dataset_path": str(config.REFERENCE_DATASET_PATH),
        "dataset_sha256": _dataset_checksum(config.REFERENCE_DATASET_PATH),
        "n_training_rows": len(df),
        "n_folds": N_FOLDS,
        "random_seed": RANDOM_SEED,
        "cv_mean_macro_f1": best_candidate_f1,
        "cv_mean_weighted_f1": report["models"][best_candidate]["mean_weighted_f1"],
        "stronger_baseline_mean_macro_f1": stronger_baseline_f1,
        "beats_stronger_baseline": True,
        "data_provenance": (
            "Synthetic/illustrative reference dataset (500 cases), NOT measured "
            "field observations. Expert_Validation column in the source "
            "spreadsheet is 'Pending expert validation' for all rows. This model "
            "reproduces the reference dataset's expert-designed severity pattern "
            "- it is NOT validated against real-world agronomic outcomes, and "
            "must not be described as such. Shadow-mode only: predictions are "
            "logged for comparison and never override knowledge_base.py's "
            "rule-based severity/priority/action decisions."
        ),
        "shadow_mode": True,
    }
    (ARTIFACTS_DIR / "metadata.json").write_text(json.dumps(metadata, indent=2))

    print(f"[train_severity_model] Saved model artifact, feature schema, and metadata to {ARTIFACTS_DIR}")
    return report


if __name__ == "__main__":
    # Deliberately not invoked automatically - run manually with:
    #   python -m ml.train_severity_model
    run()
