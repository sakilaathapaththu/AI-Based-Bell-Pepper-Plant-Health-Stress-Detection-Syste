"""Tests for verification_service.py - ported from
adaptive-recovery-decision-support/tests/test_verification.py. All Gemini
calls are mocked - no real API key or network access required."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from app.services import verification_service


def _reset_module_state():
    verification_service._client = None
    verification_service._client_init_attempted = False


@pytest.fixture(autouse=True)
def reset_state():
    _reset_module_state()
    yield
    _reset_module_state()


SAMPLE_DECISION = {
    "primary_problem": "Water Deficit",
    "severity": "High",
    "priority": "High",
    "recommended_action": "Apply appropriate irrigation...",
    "secondary_action": "Continue monitoring for changes.",
    "why_this_action": "Water Deficit is indicated at the high level...",
    "growth_stage": "Flowering",
    "environmental_context": "Heat Stress",
}
SAMPLE_EVIDENCE = [{"problem": "Water_Deficit", "severity": "High", "source": "RGB", "confidence": 0.9}]


def _mock_client_returning(response_text: str):
    client = MagicMock()
    response = MagicMock()
    response.text = response_text
    client.models.generate_content.return_value = response
    return client


class TestMissingApiKey:
    def test_no_api_key_returns_unchecked(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        result = verification_service.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result == verification_service.UNCHECKED_RESULT


class TestClientConstructionFailure:
    def test_get_client_raising_falls_back_to_unchecked(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
        with patch.object(verification_service, "_get_client", side_effect=Exception("construction failed")):
            result = verification_service.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result == verification_service.UNCHECKED_RESULT


class TestConsistentAndInconsistent:
    def test_consistent_flag_parsed_correctly(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
        mock_client = _mock_client_returning(
            '{"consistency_flag": "consistent", "confidence": 0.95, "notes": "Evidence supports the decision."}'
        )
        with patch.object(verification_service, "_get_client", return_value=mock_client):
            result = verification_service.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result["consistency_flag"] == "consistent"

    def test_inconsistent_flag_logged_and_does_not_mutate_decision(self, monkeypatch, capsys):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
        mock_client = _mock_client_returning(
            '{"consistency_flag": "inconsistent", "confidence": 0.7, "notes": "Mismatch."}'
        )
        decision_copy = dict(SAMPLE_DECISION)
        with patch.object(verification_service, "_get_client", return_value=mock_client):
            result = verification_service.verify_decision(decision_copy, SAMPLE_EVIDENCE)
        assert result["consistency_flag"] == "inconsistent"
        assert decision_copy == SAMPLE_DECISION
        assert "INCONSISTENT" in capsys.readouterr().out


class TestInvalidJson:
    def test_malformed_json_falls_back_to_unchecked(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
        mock_client = _mock_client_returning("not json")
        with patch.object(verification_service, "_get_client", return_value=mock_client):
            result = verification_service.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result == verification_service.UNCHECKED_RESULT


class TestApiTimeoutAndFailure:
    def test_timeout_falls_back_to_unchecked(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = TimeoutError("timed out")
        with patch.object(verification_service, "_get_client", return_value=mock_client):
            result = verification_service.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result == verification_service.UNCHECKED_RESULT

    def test_api_exception_falls_back_to_unchecked(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key")
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = RuntimeError("network error")
        with patch.object(verification_service, "_get_client", return_value=mock_client):
            result = verification_service.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result == verification_service.UNCHECKED_RESULT


class TestUnchecked:
    def test_returns_unchecked_safely_as_default_shape(self, monkeypatch):
        monkeypatch.delenv("GEMINI_API_KEY", raising=False)
        result = verification_service.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert set(result.keys()) == {"consistency_flag", "confidence", "notes"}
        assert result["consistency_flag"] == "unchecked"
