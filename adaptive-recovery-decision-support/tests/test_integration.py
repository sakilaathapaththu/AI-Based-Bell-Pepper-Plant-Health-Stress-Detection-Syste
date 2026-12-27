"""End-to-end integration tests for the standalone Adaptive Recovery
service: confirm the new Severity shadow model and Gemini verification
layer are purely additive and never change the rule-engine's decision,
and that failures in either new layer never break recovery-plan
generation. Gemini is always mocked/forced-unavailable here - no network
or API key required.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

import app
import decision_engine
import explanation
import severity_model
import verification


RGB_STRESSED = {"plant_condition": "Stressed", "stress_type": "Water_Deficit", "severity": "Severe", "confidence": 0.9}
ENV_WITH_SENSORS = {
    "stress_type": "Heat Stress",
    "growth_stage": "Flowering",
    "risk_60m": {"level": "High"},
    "current_environment": {
        "air_temperature_c": 35.0,
        "relative_humidity_pct": 40.0,
        "light_intensity_lux": 900.0,
        "soil_temperature_c": 30.0,
    },
}


def _force_gemini_unavailable(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)


def _original_decision_only(rgb_result=None, thermal_result=None, environmental_result=None):
    """Reproduces exactly what decision_engine produced BEFORE this
    phase's additions, for comparison - calls fusion+knowledge_base
    directly, bypassing the new severity_model/verification calls."""
    import fusion
    import knowledge_base

    fused = fusion.fuse_inputs(rgb_result, thermal_result, environmental_result)
    return knowledge_base.apply_rules(
        flags=fused["flags"], severities=fused["severities"], growth_stage=fused["growth_stage"],
        environmental_stress_class=fused["environmental_stress_class"], risk_60m_level=fused["risk_60m_level"],
    )


class TestDecisionUnchangedByNewLayers:
    def test_same_request_produces_same_original_decision_fields(self, monkeypatch):
        _force_gemini_unavailable(monkeypatch)
        baseline = _original_decision_only(rgb_result=RGB_STRESSED, environmental_result=ENV_WITH_SENSORS)
        full = decision_engine.generate_recovery_plan(
            plant_id="p1", rgb_result=RGB_STRESSED, environmental_result=ENV_WITH_SENSORS
        )

        for key in ("primary_problem", "severity", "priority", "recommended_action", "secondary_action", "why_this_action"):
            assert full[key] == baseline[key], f"{key} changed by the new pipeline additions"

    def test_shadow_prediction_present_but_separate_key(self, monkeypatch):
        _force_gemini_unavailable(monkeypatch)
        full = decision_engine.generate_recovery_plan(
            plant_id="p1", rgb_result=RGB_STRESSED, environmental_result=ENV_WITH_SENSORS
        )
        assert "ml_severity_shadow_prediction" in full
        # Must never silently overwrite the authoritative severity field.
        assert full["severity"] in ("High", "Medium", "Low", "None")


class TestVerificationDoesNotChangeDecision:
    def test_inconsistent_gemini_flag_still_returns_original_decision(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
        mock_client = MagicMock()
        mock_response = MagicMock()
        mock_response.text = '{"consistency_flag": "inconsistent", "confidence": 0.9, "notes": "test"}'
        mock_client.models.generate_content.return_value = mock_response

        request = app.RecoveryPlanRequest(plant_id="p1", rgb_result=RGB_STRESSED, environmental_result=ENV_WITH_SENSORS)
        with patch.object(verification, "_get_client", return_value=mock_client), \
             patch.object(explanation, "_get_client", return_value=None):
            result = app.generate_recovery_plan(request)

        assert result["details"]["primary_problem"] == "Water Deficit"
        assert result["verification"]["consistency_flag"] == "inconsistent"
        # Priority/action must be exactly the rule-engine's, unaffected by the flag.
        assert result["priority"] == "High"


class TestApiResponseBackwardCompatibility:
    def test_all_original_fields_still_present(self, monkeypatch):
        _force_gemini_unavailable(monkeypatch)
        request = app.RecoveryPlanRequest(plant_id="p1", rgb_result=RGB_STRESSED, environmental_result=ENV_WITH_SENSORS)
        result = app.generate_recovery_plan(request)

        for key in ("plant_id", "recommended_action", "priority", "why_this_action", "why_this_action_source", "supporting_evidence", "details"):
            assert key in result
        for key in ("primary_problem", "severity", "secondary_action", "environmental_context", "growth_stage",
                     "possible_environmental_confound", "agronomic_evidence_status", "inputs_received"):
            assert key in result["details"]

    def test_new_fields_are_additive_only(self, monkeypatch):
        _force_gemini_unavailable(monkeypatch)
        request = app.RecoveryPlanRequest(plant_id="p1", rgb_result=RGB_STRESSED, environmental_result=ENV_WITH_SENSORS)
        result = app.generate_recovery_plan(request)
        assert "ml_severity_shadow_prediction" in result
        assert "verification" in result


class TestOptionalFailuresDoNotBreakRecoveryPlan:
    def test_severity_model_unavailable_does_not_break_plan_generation(self, monkeypatch):
        _force_gemini_unavailable(monkeypatch)
        monkeypatch.setattr(severity_model, "ARTIFACTS_DIR", severity_model.ARTIFACTS_DIR / "nonexistent")
        monkeypatch.setattr(severity_model, "_artifact", None)
        monkeypatch.setattr(severity_model, "_load_attempted", False)

        request = app.RecoveryPlanRequest(plant_id="p1", rgb_result=RGB_STRESSED, environmental_result=ENV_WITH_SENSORS)
        result = app.generate_recovery_plan(request)

        assert result["ml_severity_shadow_prediction"]["status"] == "unavailable"
        assert result["priority"] == "High"  # rule decision still produced correctly

    def test_verification_failure_does_not_break_plan_generation(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
        with patch.object(verification, "_get_client", side_effect=Exception("boom")):
            request = app.RecoveryPlanRequest(plant_id="p1", rgb_result=RGB_STRESSED, environmental_result=ENV_WITH_SENSORS)
            result = app.generate_recovery_plan(request)

        assert result["verification"] == verification.UNCHECKED_RESULT
        assert result["priority"] == "High"

    def test_missing_optional_components_still_produce_a_plan(self, monkeypatch):
        _force_gemini_unavailable(monkeypatch)
        request = app.RecoveryPlanRequest(plant_id="p1", rgb_result=None, thermal_result=None, environmental_result=None)
        result = app.generate_recovery_plan(request)
        assert result["details"]["primary_problem"] == "Healthy"
