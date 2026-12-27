"""Regression tests for adaptive_service.py's existing deterministic rules
- ported 1:1 from adaptive-recovery-decision-support/tests/test_knowledge_base.py
since unified-backend's adaptive_service.py inlines the same rule
functions (select_primary_problem, apply_rules, etc.) rather than
importing a separate knowledge_base module. These must keep passing
unchanged - the rule engine remains the sole decision authority."""

from __future__ import annotations

from app.services import adaptive_service


def _flags(*active: str) -> dict:
    flags = {p: False for p in adaptive_service.PRIORITY_ORDER}
    for p in active:
        flags[p] = True
    return flags


class TestPriorityOrder:
    def test_water_deficit_wins_over_everything(self):
        flags = _flags("Water_Deficit", "Thrips", "Aphid", "Nutrient_Deficiency")
        assert adaptive_service.select_primary_problem(flags) == "Water_Deficit"

    def test_thrips_wins_over_aphid_and_nutrient(self):
        flags = _flags("Thrips", "Aphid", "Nutrient_Deficiency")
        assert adaptive_service.select_primary_problem(flags) == "Thrips"

    def test_aphid_wins_over_nutrient(self):
        flags = _flags("Aphid", "Nutrient_Deficiency")
        assert adaptive_service.select_primary_problem(flags) == "Aphid"

    def test_no_flags_is_healthy_none(self):
        flags = _flags()
        assert adaptive_service.select_primary_problem(flags) is None


class TestSecondaryAction:
    def test_next_highest_flagged_problem(self):
        flags = _flags("Water_Deficit", "Aphid")
        action = adaptive_service.select_secondary_action(flags, "Water_Deficit")
        assert action == adaptive_service.ACTION_TEMPLATES["Aphid"]

    def test_only_primary_present(self):
        flags = _flags("Water_Deficit")
        action = adaptive_service.select_secondary_action(flags, "Water_Deficit")
        assert action == adaptive_service.SECONDARY_ACTION_ONLY_PRIMARY_PRESENT

    def test_none_present_when_healthy(self):
        flags = _flags()
        action = adaptive_service.select_secondary_action(flags, None)
        assert action == adaptive_service.SECONDARY_ACTION_NONE_PRESENT


class TestSeverityToPriority:
    def test_high_maps_to_high(self):
        assert adaptive_service.severity_to_priority("High") == "High"

    def test_low_maps_to_medium(self):
        assert adaptive_service.severity_to_priority("Low") == "Medium"

    def test_none_is_healthy_low(self):
        assert adaptive_service.severity_to_priority(None) == adaptive_service.HEALTHY_PRIORITY


class TestRiskEscalation:
    def test_medium_escalates_to_high_on_high_60m_risk(self):
        assert adaptive_service.escalate_priority_for_forecast_risk("Medium", "High") == "High"

    def test_low_priority_never_escalates(self):
        result = adaptive_service.escalate_priority_for_forecast_risk(adaptive_service.HEALTHY_PRIORITY, "High")
        assert result == adaptive_service.HEALTHY_PRIORITY

    def test_no_escalation_without_high_risk_level(self):
        assert adaptive_service.escalate_priority_for_forecast_risk("Medium", "Low") == "Medium"


class TestEnvironmentalAddendum:
    def test_addendum_added_for_water_deficit_under_heat_stress(self):
        action = adaptive_service.build_recommended_action("Water_Deficit", "Heat Stress")
        assert action.endswith(adaptive_service.HEAT_LOAD_ADDENDUM)

    def test_no_addendum_outside_trigger_classes(self):
        action = adaptive_service.build_recommended_action("Water_Deficit", "No Significant Environmental Stress")
        assert not action.endswith(adaptive_service.HEAT_LOAD_ADDENDUM)


class TestApplyRulesEndToEnd:
    def test_healthy_input_produces_healthy_decision(self):
        decision = adaptive_service.apply_rules(
            flags=_flags(), severities={}, growth_stage="Vegetative",
            environmental_stress_class="No Significant Environmental Stress",
        )
        assert decision["primary_problem"] == "Healthy"
        assert decision["priority"] == adaptive_service.HEALTHY_PRIORITY

    def test_multiple_simultaneous_flags_picks_priority_order(self):
        decision = adaptive_service.apply_rules(
            flags=_flags("Thrips", "Aphid"), severities={"Thrips": "High", "Aphid": "Medium"},
            growth_stage="Flowering", environmental_stress_class="Heat Stress",
        )
        assert decision["primary_problem"] == "Thrips"
        assert decision["secondary_action"] == adaptive_service.ACTION_TEMPLATES["Aphid"]
