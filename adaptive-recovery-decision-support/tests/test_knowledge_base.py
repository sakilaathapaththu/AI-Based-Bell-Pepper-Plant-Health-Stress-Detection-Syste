"""Regression tests for knowledge_base.py's existing deterministic rules -
these must keep passing unchanged throughout this phase (the rule engine
remains the sole decision authority; nothing here changes its logic)."""

from __future__ import annotations

import knowledge_base
import config


def _flags(*active: str) -> dict:
    flags = {p: False for p in config.PRIORITY_ORDER}
    for p in active:
        flags[p] = True
    return flags


class TestPriorityOrder:
    def test_water_deficit_wins_over_everything(self):
        flags = _flags("Water_Deficit", "Thrips", "Aphid", "Nutrient_Deficiency")
        assert knowledge_base.select_primary_problem(flags) == "Water_Deficit"

    def test_thrips_wins_over_aphid_and_nutrient(self):
        flags = _flags("Thrips", "Aphid", "Nutrient_Deficiency")
        assert knowledge_base.select_primary_problem(flags) == "Thrips"

    def test_aphid_wins_over_nutrient(self):
        flags = _flags("Aphid", "Nutrient_Deficiency")
        assert knowledge_base.select_primary_problem(flags) == "Aphid"

    def test_nutrient_deficiency_alone(self):
        flags = _flags("Nutrient_Deficiency")
        assert knowledge_base.select_primary_problem(flags) == "Nutrient_Deficiency"

    def test_no_flags_is_healthy_none(self):
        flags = _flags()
        assert knowledge_base.select_primary_problem(flags) is None


class TestSecondaryAction:
    def test_next_highest_flagged_problem(self):
        flags = _flags("Water_Deficit", "Aphid")
        action = knowledge_base.select_secondary_action(flags, "Water_Deficit")
        assert action == config.ACTION_TEMPLATES["Aphid"]

    def test_only_primary_present(self):
        flags = _flags("Water_Deficit")
        action = knowledge_base.select_secondary_action(flags, "Water_Deficit")
        assert action == config.SECONDARY_ACTION_ONLY_PRIMARY_PRESENT

    def test_none_present_when_healthy(self):
        flags = _flags()
        action = knowledge_base.select_secondary_action(flags, None)
        assert action == config.SECONDARY_ACTION_NONE_PRESENT


class TestSeverityToPriority:
    def test_high_maps_to_high(self):
        assert knowledge_base.severity_to_priority("High") == "High"

    def test_medium_maps_to_medium(self):
        assert knowledge_base.severity_to_priority("Medium") == "Medium"

    def test_low_maps_to_medium(self):
        assert knowledge_base.severity_to_priority("Low") == "Medium"

    def test_none_is_healthy_low(self):
        assert knowledge_base.severity_to_priority(None) == config.HEALTHY_PRIORITY


class TestRiskEscalation:
    def test_medium_escalates_to_high_on_high_60m_risk(self):
        result = knowledge_base.escalate_priority_for_forecast_risk("Medium", "High")
        assert result == "High"

    def test_low_priority_never_escalates(self):
        result = knowledge_base.escalate_priority_for_forecast_risk(config.HEALTHY_PRIORITY, "High")
        assert result == config.HEALTHY_PRIORITY

    def test_already_high_priority_unaffected(self):
        assert knowledge_base.escalate_priority_for_forecast_risk("High", "High") == "High"

    def test_no_escalation_without_high_risk_level(self):
        assert knowledge_base.escalate_priority_for_forecast_risk("Medium", "Low") == "Medium"
        assert knowledge_base.escalate_priority_for_forecast_risk("Medium", None) == "Medium"


class TestEnvironmentalAddendum:
    def test_addendum_added_for_water_deficit_under_heat_stress(self):
        action = knowledge_base.build_recommended_action("Water_Deficit", "Heat Stress")
        assert action.endswith(config.HEAT_LOAD_ADDENDUM)

    def test_no_addendum_outside_trigger_classes(self):
        action = knowledge_base.build_recommended_action("Water_Deficit", "No Significant Environmental Stress")
        assert not action.endswith(config.HEAT_LOAD_ADDENDUM)

    def test_addendum_never_applies_to_other_problems(self):
        action = knowledge_base.build_recommended_action("Thrips", "Heat Stress")
        assert not action.endswith(config.HEAT_LOAD_ADDENDUM)


class TestApplyRulesEndToEnd:
    def test_healthy_input_produces_healthy_decision(self):
        decision = knowledge_base.apply_rules(
            flags=_flags(), severities={}, growth_stage="Vegetative",
            environmental_stress_class="No Significant Environmental Stress",
        )
        assert decision["primary_problem"] == "Healthy"
        assert decision["priority"] == config.HEALTHY_PRIORITY
        assert decision["severity"] == "None"

    def test_multiple_simultaneous_flags_picks_priority_order(self):
        decision = knowledge_base.apply_rules(
            flags=_flags("Thrips", "Aphid", "Nutrient_Deficiency"),
            severities={"Thrips": "High", "Aphid": "Medium", "Nutrient_Deficiency": "Low"},
            growth_stage="Flowering", environmental_stress_class="Heat Stress",
        )
        assert decision["primary_problem"] == "Thrips"
        assert decision["secondary_action"] == config.ACTION_TEMPLATES["Aphid"]

    def test_missing_severity_for_flagged_problem_defaults_sensibly(self):
        # Mirrors fusion.py's DEFAULT_SEVERITY_IF_UNSPECIFIED contract - apply_rules
        # itself just treats an absent severity as None for that problem.
        decision = knowledge_base.apply_rules(
            flags=_flags("Aphid"), severities={}, growth_stage="Seedling",
            environmental_stress_class="No Significant Environmental Stress",
        )
        assert decision["primary_problem"] == "Aphid"
        assert decision["severity"] == "None"
