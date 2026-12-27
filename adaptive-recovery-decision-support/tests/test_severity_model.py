"""Tests for severity_model.py's shadow-inference contract: it must never
raise, must always degrade safely, and must never be mistaken for an
authoritative decision."""

from __future__ import annotations

import importlib

import pytest

import severity_model


def _reset_module_state():
    """severity_model caches the loaded artifact at module scope - reset
    between tests that need to simulate a fresh load (e.g. 'model
    unavailable')."""
    severity_model._artifact = None
    severity_model._feature_schema = None
    severity_model._load_attempted = False
    severity_model._load_error = None


@pytest.fixture(autouse=True)
def reset_state():
    _reset_module_state()
    yield
    _reset_module_state()


VALID_FEATURES = {
    "Primary_Problem": "Water Deficit",
    "Growth_Stage": "Flowering",
    "Environmental_Stress_Class": "Heat Stress",
    "Air_Temperature_C": 34.0,
    "Relative_Humidity_pct": 45.0,
    "Light_Intensity_lux": 900.0,
    "Soil_Temperature_C": 30.0,
}


class TestModelLoading:
    def test_model_artifact_is_available_when_trained(self):
        # This assumes ml/train_severity_model.py has already been run at
        # least once (it has, as part of this phase's work) and produced
        # model_artifacts/severity_shadow_v1/. If this assertion ever
        # fails in a fresh checkout, re-run the training script first.
        assert severity_model.is_available() is True

    def test_missing_artifact_reports_unavailable_not_an_exception(self, monkeypatch):
        monkeypatch.setattr(severity_model, "ARTIFACTS_DIR", severity_model.ARTIFACTS_DIR / "nonexistent")
        result = severity_model.predict_severity_shadow(VALID_FEATURES)
        assert result["status"] == "unavailable"
        assert result["shadow_mode"] is True


class TestValidPrediction:
    def test_valid_features_return_ok_with_probabilities(self):
        result = severity_model.predict_severity_shadow(VALID_FEATURES)
        assert result["status"] == "ok"
        assert result["predicted_severity"] in {"High", "Medium", "Low"}
        assert result["model_version"] == severity_model.MODEL_VERSION
        assert result["shadow_mode"] is True

    def test_class_probabilities_sum_to_approximately_one(self):
        result = severity_model.predict_severity_shadow(VALID_FEATURES)
        if result["class_probabilities"]:
            total = sum(result["class_probabilities"].values())
            assert 0.99 <= total <= 1.01

    def test_class_probabilities_are_valid_range(self):
        result = severity_model.predict_severity_shadow(VALID_FEATURES)
        if result["class_probabilities"]:
            for prob in result["class_probabilities"].values():
                assert 0.0 <= prob <= 1.0


class TestHealthyIsSkipped:
    def test_healthy_primary_problem_is_skipped_not_predicted(self):
        features = {**VALID_FEATURES, "Primary_Problem": "Healthy"}
        result = severity_model.predict_severity_shadow(features)
        assert result["status"] == "skipped"

    def test_missing_primary_problem_is_skipped(self):
        features = {**VALID_FEATURES, "Primary_Problem": None}
        result = severity_model.predict_severity_shadow(features)
        assert result["status"] == "skipped"


class TestMissingFeatures:
    def test_missing_numeric_feature_is_skipped_not_an_exception(self):
        features = {**VALID_FEATURES, "Air_Temperature_C": None}
        result = severity_model.predict_severity_shadow(features)
        assert result["status"] == "skipped"
        assert "Air_Temperature_C" in result["reason"]

    def test_all_numeric_features_missing(self):
        features = {
            **VALID_FEATURES,
            "Air_Temperature_C": None,
            "Relative_Humidity_pct": None,
            "Light_Intensity_lux": None,
            "Soil_Temperature_C": None,
        }
        result = severity_model.predict_severity_shadow(features)
        assert result["status"] == "skipped"


class TestUnknownCategories:
    def test_unknown_growth_stage_still_predicts_with_a_warning(self):
        features = {**VALID_FEATURES, "Growth_Stage": "Dormant_Unseen_Stage"}
        result = severity_model.predict_severity_shadow(features)
        # OneHotEncoder(handle_unknown="ignore") means this must not raise -
        # it should still return a prediction, flagged via warnings.
        assert result["status"] == "ok"
        assert any("Growth_Stage" in w for w in result["warnings"])

    def test_unknown_environmental_class_still_predicts_with_a_warning(self):
        features = {**VALID_FEATURES, "Environmental_Stress_Class": "Unseen Future Class"}
        result = severity_model.predict_severity_shadow(features)
        assert result["status"] == "ok"
        assert any("Environmental_Stress_Class" in w for w in result["warnings"])


class TestInvalidInput:
    def test_empty_feature_dict_is_skipped_safely(self):
        result = severity_model.predict_severity_shadow({})
        assert result["status"] == "skipped"

    def test_garbage_types_do_not_raise(self):
        features = {**VALID_FEATURES, "Air_Temperature_C": "not_a_number"}
        result = severity_model.predict_severity_shadow(features)
        # Must never raise - either "ok" (if sklearn coerces it) or "error"
        # (if it can't), but always a dict with "status".
        assert result["status"] in {"ok", "error", "skipped"}


class TestModelUnavailable:
    def test_corrupted_artifact_reports_error_status_not_exception(self, monkeypatch, tmp_path):
        # Point at a directory that exists but has no valid model.joblib -
        # simulates a corrupted/incompatible artifact without touching the
        # real trained one.
        fake_dir = tmp_path / "severity_shadow_v1"
        fake_dir.mkdir()
        (fake_dir / "model.joblib").write_bytes(b"not a real joblib file")
        (fake_dir / "feature_schema.json").write_text("{}")
        monkeypatch.setattr(severity_model, "ARTIFACTS_DIR", fake_dir)

        result = severity_model.predict_severity_shadow(VALID_FEATURES)
        assert result["status"] == "unavailable"
