"""
Orchestrates fusion.py (combine the 3 upstream components' outputs) and
knowledge_base.py (apply the 5 deterministic rules) into one structured
recovery-plan decision - the full "what should the farmer do, and why"
answer, BEFORE the Gemini explanation layer (explanation.py) rephrases it
for display.

Also runs the Severity SHADOW ML model (severity_model.py) on the same
fused inputs, strictly for comparison/logging. The shadow prediction is
computed AFTER knowledge_base.apply_rules() has already produced the
authoritative decision and is attached under a separate
"ml_severity_shadow_prediction" key - it is never read back into
apply_rules() and never overwrites "severity"/"priority"/any decision
field. If the shadow model is unavailable or errors, this function's
return value and behavior are completely unaffected (see
severity_model.predict_severity_shadow's own fail-safe contract).

Nothing in this file executes on import.
"""

from __future__ import annotations

import fusion
import knowledge_base
import severity_model


def _build_severity_shadow_features(fused: dict, primary_problem_display: str) -> dict:
    """Builds the exact feature dict ml.features.FEATURE_COLUMNS expects,
    from values fusion.py already computed - see severity_model.py and
    ml/features.py for why each of these is considered genuinely
    available at inference time."""
    raw_sensor_features = fused.get("raw_sensor_features") or {}
    return {
        "Primary_Problem": primary_problem_display,
        "Growth_Stage": fused["growth_stage"],
        "Environmental_Stress_Class": fused["environmental_stress_class"],
        "Air_Temperature_C": raw_sensor_features.get("air_temperature_c"),
        "Relative_Humidity_pct": raw_sensor_features.get("relative_humidity_pct"),
        "Light_Intensity_lux": raw_sensor_features.get("light_intensity_lux"),
        "Soil_Temperature_C": raw_sensor_features.get("soil_temperature_c"),
    }


def generate_recovery_plan(
    plant_id: str | None = None,
    rgb_result: dict | None = None,
    thermal_result: dict | None = None,
    environmental_result: dict | None = None,
) -> dict:
    """rgb_result/thermal_result/environmental_result are expected to be
    the exact JSON response bodies already returned by each component's own
    /predict endpoint - see fusion.py's module docstring for the expected
    shape of each. Any of the three may be omitted."""
    fused = fusion.fuse_inputs(rgb_result, thermal_result, environmental_result)

    decision = knowledge_base.apply_rules(
        flags=fused["flags"],
        severities=fused["severities"],
        growth_stage=fused["growth_stage"],
        environmental_stress_class=fused["environmental_stress_class"],
        risk_60m_level=fused["risk_60m_level"],
    )

    shadow_features = _build_severity_shadow_features(fused, decision["primary_problem"])
    ml_severity_shadow_prediction = severity_model.predict_severity_shadow(shadow_features)

    return {
        "plant_id": plant_id,
        **decision,
        "environmental_context": fused["environmental_stress_class"],
        "growth_stage": fused["growth_stage"],
        "possible_environmental_confound": fused["possible_environmental_confound"],
        "supporting_evidence": fused["evidence"],
        "ml_severity_shadow_prediction": ml_severity_shadow_prediction,
        "inputs_received": {
            "rgb": rgb_result is not None,
            "thermal": thermal_result is not None,
            "environmental": environmental_result is not None,
        },
    }
