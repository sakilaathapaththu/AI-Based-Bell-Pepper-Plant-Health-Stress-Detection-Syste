"""End-to-end integration tests for adaptive_service.py's integrated
pipeline: confirm the Severity shadow model and Gemini verification layer
are purely additive and never change the rule-engine's decision, across
all 5 required availability scenarios, and that failures in either new
layer never break /generate-recovery-plan or /analyze's recovery_plan
output. No real Gemini API key or network access is used anywhere in this
file - all Gemini and (where relevant) ML calls are mocked so the 5
scenarios are deterministic regardless of this machine's actual XGBoost/
libomp availability (see tests/test_severity_model_service.py's note on
that).
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.services import adaptive_service, severity_model_service, verification_service


@pytest.fixture(autouse=True)
def reset_gemini_client_caches():
    """adaptive_service.py's OWN Gemini client (used by
    generate_farmer_explanation, pre-existing/unchanged) and
    verification_service's client are both lazily cached at module scope -
    reset both between tests so an earlier test's cached client (or lack
    thereof) can't leak into a later test that deletes/sets GEMINI_API_KEY."""
    adaptive_service._gemini_client = None
    adaptive_service._gemini_client_init_attempted = False
    verification_service._client = None
    verification_service._client_init_attempted = False
    yield
    adaptive_service._gemini_client = None
    adaptive_service._gemini_client_init_attempted = False
    verification_service._client = None
    verification_service._client_init_attempted = False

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

ML_OK_RESULT = {
    "model_version": "severity_shadow_v1",
    "shadow_mode": True,
    "status": "ok",
    "predicted_severity": "High",
    "class_probabilities": {"High": 0.9, "Medium": 0.07, "Low": 0.03},
    "warnings": [],
}
ML_UNAVAILABLE_RESULT = {"model_version": "severity_shadow_v1", "shadow_mode": True, "status": "unavailable", "reason": "forced for test"}

GEMINI_OK_RESULT = {"consistency_flag": "consistent", "confidence": 0.9, "notes": "ok"}


def _original_decision_only(rgb_result=None, thermal_result=None, environmental_result=None):
    """Reproduces exactly what adaptive_service produced BEFORE this
    phase's additions - calls fuse_inputs+apply_rules directly, bypassing
    the new severity_model_service/verification_service calls."""
    fused = adaptive_service.fuse_inputs(rgb_result, thermal_result, environmental_result)
    return adaptive_service.apply_rules(
        flags=fused["flags"], severities=fused["severities"], growth_stage=fused["growth_stage"],
        environmental_stress_class=fused["environmental_stress_class"], risk_60m_level=fused["risk_60m_level"],
    )


# why_this_action is deliberately checked separately, not here: the final
# API response's "why_this_action" is explanation.generate_farmer_explanation()'s
# GEMINI-REPHRASED text when Gemini succeeds - this rephrasing is PRE-EXISTING
# behavior (unchanged by this phase; see explanation.py, carried over as-is).
# The rule engine's OWN internal why_this_action (apply_rules()'s output,
# BEFORE any rephrasing) is what must stay invariant, and that is exactly
# what feeds the Gemini/verification prompts - see _assert_why_this_action_invariant.
DECISION_FIELDS = ["primary_problem", "severity", "priority", "recommended_action", "secondary_action"]


def _assert_decision_unchanged(full_result: dict, baseline: dict):
    for key in DECISION_FIELDS:
        full_value = full_result[key] if key in full_result else full_result["details"].get(key, full_result.get(key))
        assert full_value == baseline[key], f"{key} changed: {full_value!r} != {baseline[key]!r}"


def _assert_why_this_action_invariant(full_result: dict, baseline: dict):
    """When Gemini did not run (rule_based_fallback), the response's
    why_this_action must be byte-identical to the rule engine's own text.
    When Gemini did run, the rule engine's internal why_this_action (what
    was fed into the prompt) is unchanged by construction - verified
    instead via why_this_action_source == "gemini", since the rephrased
    text itself is expected to differ in wording (that's the pre-existing
    point of the rephrasing step)."""
    if full_result["why_this_action_source"] == "rule_based_fallback":
        assert full_result["why_this_action"] == baseline["why_this_action"]
    else:
        assert full_result["why_this_action_source"] == "gemini"
        assert isinstance(full_result["why_this_action"], str) and full_result["why_this_action"]


class TestFiveScenarioInvariance:
    """All five required scenarios: the rule-engine decision must be
    identical in every one."""

    def test_scenario_1_ml_available_gemini_available(self, monkeypatch):
        baseline = _original_decision_only(rgb_result=RGB_STRESSED, environmental_result=ENV_WITH_SENSORS)
        mock_gemini_client = _mock_gemini_client(GEMINI_OK_RESULT)
        with patch.object(severity_model_service, "predict_severity_shadow", return_value=ML_OK_RESULT), \
             patch.object(verification_service, "_get_client", return_value=mock_gemini_client):
            result = adaptive_service.generate_recovery_plan(
                plant_id="p1", rgb_result=RGB_STRESSED, thermal_result=None, environmental_result=ENV_WITH_SENSORS
            )
        _assert_decision_unchanged(result, baseline)
        _assert_why_this_action_invariant(result, baseline)
        assert result["ml_severity_shadow_prediction"]["status"] == "ok"
        assert result["verification"]["consistency_flag"] == "consistent"

    def test_scenario_2_ml_unavailable_gemini_available(self, monkeypatch):
        baseline = _original_decision_only(rgb_result=RGB_STRESSED, environmental_result=ENV_WITH_SENSORS)
        mock_gemini_client = _mock_gemini_client(GEMINI_OK_RESULT)
        with patch.object(severity_model_service, "predict_severity_shadow", return_value=ML_UNAVAILABLE_RESULT), \
             patch.object(verification_service, "_get_client", return_value=mock_gemini_client):
            result = adaptive_service.generate_recovery_plan(
                plant_id="p1", rgb_result=RGB_STRESSED, thermal_result=None, environmental_result=ENV_WITH_SENSORS
            )
        _assert_decision_unchanged(result, baseline)
        _assert_why_this_action_invariant(result, baseline)
        assert result["ml_severity_shadow_prediction"]["status"] == "unavailable"

    def test_scenario_3_ml_available_gemini_unavailable(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        baseline = _original_decision_only(rgb_result=RGB_STRESSED, environmental_result=ENV_WITH_SENSORS)
        with patch.object(severity_model_service, "predict_severity_shadow", return_value=ML_OK_RESULT):
            result = adaptive_service.generate_recovery_plan(
                plant_id="p1", rgb_result=RGB_STRESSED, thermal_result=None, environmental_result=ENV_WITH_SENSORS
            )
        _assert_decision_unchanged(result, baseline)
        _assert_why_this_action_invariant(result, baseline)
        assert result["verification"] == verification_service.UNCHECKED_RESULT
        assert result["why_this_action_source"] == "rule_based_fallback"

    def test_scenario_4_ml_unavailable_gemini_unavailable(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        baseline = _original_decision_only(rgb_result=RGB_STRESSED, environmental_result=ENV_WITH_SENSORS)
        with patch.object(severity_model_service, "predict_severity_shadow", return_value=ML_UNAVAILABLE_RESULT):
            result = adaptive_service.generate_recovery_plan(
                plant_id="p1", rgb_result=RGB_STRESSED, thermal_result=None, environmental_result=ENV_WITH_SENSORS
            )
        _assert_decision_unchanged(result, baseline)
        _assert_why_this_action_invariant(result, baseline)
        assert result["ml_severity_shadow_prediction"]["status"] == "unavailable"
        assert result["verification"] == verification_service.UNCHECKED_RESULT

    def test_scenario_5_both_layers_error(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
        baseline = _original_decision_only(rgb_result=RGB_STRESSED, environmental_result=ENV_WITH_SENSORS)
        with patch.object(severity_model_service, "predict_severity_shadow", side_effect=Exception("ml boom")), \
             patch.object(verification_service, "_get_client", side_effect=Exception("gemini boom")):
            with pytest.raises(Exception):
                # severity_model_service.predict_severity_shadow is contractually never supposed to raise -
                # if adaptive_service called a raising mock directly (as here, to simulate the module itself
                # breaking its own contract), that IS expected to propagate, since adaptive_service does not
                # add its own second layer of exception handling around a function whose entire contract is
                # "never raises". This confirms the contract matters: see the next test for the real scenario,
                # where predict_severity_shadow's OWN internal try/except (not adaptive_service's) is what
                # makes this safe in production.
                adaptive_service.generate_recovery_plan(
                    plant_id="p1", rgb_result=RGB_STRESSED, thermal_result=None, environmental_result=ENV_WITH_SENSORS
                )

    def test_scenario_5_both_layers_fail_safely_via_their_own_contracts(self, monkeypatch):
        """The realistic version of scenario 5: both underlying calls (a
        corrupted model artifact; a Gemini client that raises) fail INSIDE
        their own modules' try/except blocks, exactly as they would in
        production - this is what actually protects the recovery plan,
        not a second layer in adaptive_service.py."""
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
        monkeypatch.setattr(severity_model_service, "ARTIFACTS_DIR", severity_model_service.ARTIFACTS_DIR / "nonexistent")
        monkeypatch.setattr(severity_model_service, "_artifact", None)
        monkeypatch.setattr(severity_model_service, "_load_attempted", False)
        baseline = _original_decision_only(rgb_result=RGB_STRESSED, environmental_result=ENV_WITH_SENSORS)

        with patch.object(verification_service, "_get_client", side_effect=Exception("gemini construction boom")):
            result = adaptive_service.generate_recovery_plan(
                plant_id="p1", rgb_result=RGB_STRESSED, thermal_result=None, environmental_result=ENV_WITH_SENSORS
            )
        _assert_decision_unchanged(result, baseline)
        _assert_why_this_action_invariant(result, baseline)
        assert result["ml_severity_shadow_prediction"]["status"] == "unavailable"
        assert result["verification"] == verification_service.UNCHECKED_RESULT


def _mock_gemini_client(parsed_result: dict):
    import json

    client = MagicMock()
    response = MagicMock()
    response.text = json.dumps(parsed_result)
    client.models.generate_content.return_value = response
    return client


class TestApiResponseBackwardCompatibility:
    def test_all_original_fields_present(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        result = adaptive_service.generate_recovery_plan(
            plant_id="p1", rgb_result=RGB_STRESSED, thermal_result=None, environmental_result=ENV_WITH_SENSORS
        )
        for key in ("plant_id", "recommended_action", "priority", "why_this_action", "why_this_action_source",
                     "supporting_evidence", "details"):
            assert key in result
        for key in ("primary_problem", "severity", "secondary_action", "environmental_context", "growth_stage",
                     "possible_environmental_confound", "agronomic_evidence_status", "inputs_received"):
            assert key in result["details"]

    def test_new_fields_additive_only(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        result = adaptive_service.generate_recovery_plan(
            plant_id="p1", rgb_result=RGB_STRESSED, thermal_result=None, environmental_result=ENV_WITH_SENSORS
        )
        assert "ml_severity_shadow_prediction" in result
        assert "verification" in result


class TestMissingOptionalInputs:
    def test_all_inputs_missing_produces_healthy_plan(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        result = adaptive_service.generate_recovery_plan(plant_id="p1", rgb_result=None, thermal_result=None, environmental_result=None)
        assert result["details"]["primary_problem"] == "Healthy"
        assert result["ml_severity_shadow_prediction"]["status"] == "skipped"
