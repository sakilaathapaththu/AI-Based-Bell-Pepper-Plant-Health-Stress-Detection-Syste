"""Severity SHADOW model inference for the Unified Backend - ported from
adaptive-recovery-decision-support/severity_model.py (standalone Phase 1 &
2, completed and tested there: 5-fold CV macro-F1 0.4512 for the XGBoost
model actually saved, beating the per-Primary_Problem majority baseline's
0.4217 - see adaptive-recovery-decision-support/MODEL_EVALUATION.md).

Differences from the standalone module (by design, not oversight):
  - Standalone identifies its feature schema via ml.features (a training-
    only package). This module deliberately does NOT import that package -
    it reads model_artifacts/severity_shadow_v1/feature_schema.json
    (copied verbatim alongside the model) for the same information, so the
    live API never needs the training package or its pandas/sklearn-heavy
    import graph beyond what's needed for inference itself.
  - Uses a path relative to this file (app/models/adaptive/severity_shadow_v1/),
    matching the existing convention for rgb/thermal/environmental model
    artifacts under app/models/, instead of a path relative to the
    standalone project.

The model artifact here is a byte-for-byte copy of
adaptive-recovery-decision-support/model_artifacts/severity_shadow_v1/ -
NOT retrained. See metadata.json's dataset_sha256/training_timestamp_utc
for provenance, unchanged from the standalone run.

Hard safety rule (unchanged from standalone): nothing returned from this
module is ever written into the rule engine's decision fields.
adaptive_service.py attaches this function's return value under a
separate key ("ml_severity_shadow_prediction") and never reads it back
into apply_rules()'s inputs.

If the model artifact is missing, fails to load (including a missing
native dependency such as libomp for XGBoost - see README note), or
inference raises for any reason, this returns a safe "unavailable"/
"error" status and NEVER raises - the existing recovery-plan generation
flow must keep working exactly as before regardless of this module's
state (same fail-safe philosophy as explanation.py's/verification_service.py's
Gemini fallback).

Nothing in this module executes on import except the lazy, cached
artifact load on first call.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

MODEL_VERSION = "severity_shadow_v1"
ARTIFACTS_DIR = Path(__file__).resolve().parent.parent / "models" / "adaptive" / MODEL_VERSION

_artifact = None
_feature_schema = None
_load_attempted = False
_load_error: str | None = None


def _load_artifact() -> None:
    global _artifact, _feature_schema, _load_attempted, _load_error
    if _load_attempted:
        return
    _load_attempted = True

    try:
        import joblib

        model_path = ARTIFACTS_DIR / "model.joblib"
        schema_path = ARTIFACTS_DIR / "feature_schema.json"
        if not model_path.exists() or not schema_path.exists():
            _load_error = f"Model artifact not found under {ARTIFACTS_DIR}"
            return

        _feature_schema = json.loads(schema_path.read_text())
        _artifact = joblib.load(model_path)
    except Exception as exc:  # pragma: no cover - defensive, corrupted/incompatible artifact,
        # or a missing native dependency (e.g. XGBoost's libomp.dylib on macOS without
        # Homebrew's libomp installed) - either way this must degrade to "unavailable",
        # never raise and never take down /generate-recovery-plan or /analyze.
        _artifact = None
        _load_error = f"Failed to load severity shadow model: {exc}"


def is_available() -> bool:
    _load_artifact()
    return _artifact is not None


def load_error() -> str | None:
    _load_artifact()
    return _load_error


def _validate_and_coerce(feature_dict: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    warnings: list[str] = []
    coerced = dict(feature_dict)

    known_classes = (_feature_schema or {}).get("known_classes", {})
    for categorical_col, known_values in known_classes.items():
        value = coerced.get(categorical_col)
        if value is not None and value not in known_values:
            warnings.append(f"Unrecognized value for {categorical_col}: {value!r}")

    return coerced, warnings


def predict_severity_shadow(feature_dict: dict[str, Any]) -> dict[str, Any]:
    """feature_dict is expected to carry: Primary_Problem, Growth_Stage,
    Environmental_Stress_Class, Air_Temperature_C, Relative_Humidity_pct,
    Light_Intensity_lux, Soil_Temperature_C - adaptive_service.py is
    responsible for building this dict from the fused inputs (mirrors
    standalone's decision_engine.py).

    Always returns a dict with at least {"status", "model_version",
    "shadow_mode"} - never raises. status is one of "ok"/"unavailable"/
    "skipped"/"error" - see adaptive-recovery-decision-support/severity_model.py
    for the identical contract this mirrors.
    """
    base_response = {"model_version": MODEL_VERSION, "shadow_mode": True}

    if feature_dict.get("Primary_Problem") in (None, "Healthy"):
        return {**base_response, "status": "skipped", "reason": "No primary problem (Healthy) - no severity to predict."}

    _load_artifact()
    if _artifact is None:
        return {**base_response, "status": "unavailable", "reason": _load_error or "Model not loaded."}

    try:
        import pandas as pd

        coerced, warnings = _validate_and_coerce(feature_dict)
        feature_columns = _feature_schema["feature_columns_order"]
        numeric_features = _feature_schema["numeric_features"]

        missing = [col for col in numeric_features if coerced.get(col) is None]
        if missing:
            return {
                **base_response,
                "status": "skipped",
                "reason": f"Missing required numeric feature(s): {missing}",
            }

        X = pd.DataFrame([{col: coerced.get(col) for col in feature_columns}])

        pipeline = _artifact["pipeline"]
        label_encoder = _artifact.get("label_encoder")

        raw_prediction = pipeline.predict(X)[0]
        predicted_severity = (
            label_encoder.inverse_transform([raw_prediction])[0] if label_encoder is not None else raw_prediction
        )

        class_probabilities = None
        if hasattr(pipeline, "predict_proba"):
            proba = pipeline.predict_proba(X)[0]
            class_labels = (
                label_encoder.inverse_transform(range(len(proba))) if label_encoder is not None
                else pipeline.classes_
            )
            class_probabilities = {str(label): float(prob) for label, prob in zip(class_labels, proba)}

        return {
            **base_response,
            "status": "ok",
            "predicted_severity": str(predicted_severity),
            "class_probabilities": class_probabilities,
            "warnings": warnings,
        }
    except Exception as exc:  # pragma: no cover - defensive, must never break the recovery-plan flow
        return {**base_response, "status": "error", "reason": str(exc)}
