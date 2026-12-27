"""Severity SHADOW model inference - loads the versioned artifact trained
by ml/train_severity_model.py and exposes predict_severity_shadow().

This module is intentionally lightweight to import (joblib + the trained
artifact only, no pandas/sklearn training code) since it IS imported by
the live FastAPI request path (decision_engine.py), unlike the ml/
package.

Hard safety rule, enforced structurally, not just by convention: nothing
returned from this module is ever written into knowledge_base.py's
decision fields. decision_engine.py attaches this function's return value
to the response under a clearly separate key
("ml_severity_shadow_prediction") and never reads it back into
apply_rules()'s inputs. See decision_engine.py for where that boundary is
enforced.

If the model artifact is missing, fails to load, or inference raises for
any reason, this returns a safe "unavailable" status and NEVER raises -
the existing recovery-plan generation flow must keep working exactly as
before regardless of this module's state (same fail-safe philosophy as
explanation.py's Gemini fallback).

Nothing in this module executes on import except the lazy, cached
artifact load on first call.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

MODEL_VERSION = "severity_shadow_v1"
ARTIFACTS_DIR = Path(__file__).resolve().parent / "model_artifacts" / MODEL_VERSION

_artifact = None
_feature_schema = None
_load_attempted = False
_load_error: str | None = None


def _load_artifact() -> None:
    """Lazily loads the joblib model + feature schema on first use, so
    importing this module never requires the artifact to exist (e.g. in
    environments/tests where no model has been trained yet)."""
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

        _artifact = joblib.load(model_path)
        _feature_schema = json.loads(schema_path.read_text())
    except Exception as exc:  # pragma: no cover - defensive, corrupted/incompatible artifact
        _artifact = None
        _load_error = f"Failed to load severity shadow model: {exc}"


def is_available() -> bool:
    _load_artifact()
    return _artifact is not None


def _validate_and_coerce(feature_dict: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Returns (coerced_feature_dict, warnings). Unknown categorical
    values are passed through as-is - the trained OneHotEncoder has
    handle_unknown="ignore", so an unrecognized category safely becomes
    an all-zero encoding rather than raising, but it's still flagged here
    so the caller can see it happened. Missing numeric features are
    coerced to None, which the pipeline cannot handle - those rows are
    rejected (see predict_severity_shadow)."""
    warnings: list[str] = []
    coerced = dict(feature_dict)

    known_classes = _feature_schema["known_classes"] if _feature_schema else {}
    for categorical_col, known_values in known_classes.items():
        value = coerced.get(categorical_col)
        if value is not None and value not in known_values:
            warnings.append(f"Unrecognized value for {categorical_col}: {value!r}")

    return coerced, warnings


def predict_severity_shadow(feature_dict: dict[str, Any]) -> dict[str, Any]:
    """feature_dict is expected to carry exactly the keys in
    ml.features.FEATURE_COLUMNS (Primary_Problem, Growth_Stage,
    Environmental_Stress_Class, Air_Temperature_C, Relative_Humidity_pct,
    Light_Intensity_lux, Soil_Temperature_C) - decision_engine.py is
    responsible for building this dict from the fused inputs.

    Always returns a dict with at least {"status", "model_version",
    "shadow_mode"} - never raises. status is one of:
      - "ok": prediction succeeded, "predicted_severity" and
        "class_probabilities" are populated.
      - "unavailable": model not loaded (missing artifact / load error).
      - "skipped": inputs insufficient for a prediction (e.g. no
        Primary_Problem, meaning the plant is Healthy and there is
        nothing to predict severity for - mirrors the training data,
        which has no Severity label for Healthy rows either).
      - "error": inference raised; message is captured, never propagated.
    """
    base_response = {"model_version": MODEL_VERSION, "shadow_mode": True}

    if feature_dict.get("Primary_Problem") in (None, "Healthy"):
        return {**base_response, "status": "skipped", "reason": "No primary problem (Healthy) - no severity to predict."}

    _load_artifact()
    if _artifact is None:
        return {**base_response, "status": "unavailable", "reason": _load_error or "Model not loaded."}

    try:
        from ml import features as ml_features

        coerced, warnings = _validate_and_coerce(feature_dict)
        required_numeric = ml_features.NUMERIC_FEATURES
        missing = [col for col in required_numeric if coerced.get(col) is None]
        if missing:
            return {
                **base_response,
                "status": "skipped",
                "reason": f"Missing required numeric feature(s): {missing}",
            }

        X = ml_features.feature_dict_to_frame(coerced)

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
