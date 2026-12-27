"""Tests for verification.py. All Gemini calls are mocked - no real API
key or network access is required to run this file."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

import verification


def _reset_module_state():
    verification._client = None
    verification._client_init_attempted = False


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
        result = verification.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result == verification.UNCHECKED_RESULT


class TestConsistentDecision:
    def test_consistent_flag_parsed_correctly(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
        mock_client = _mock_client_returning(
            '{"consistency_flag": "consistent", "confidence": 0.95, "notes": "Evidence supports the decision."}'
        )
        with patch.object(verification, "_get_client", return_value=mock_client):
            result = verification.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result["consistency_flag"] == "consistent"
        assert result["confidence"] == 0.95


class TestInconsistentDecision:
    def test_inconsistent_flag_is_logged_for_review(self, monkeypatch, capsys):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
        mock_client = _mock_client_returning(
            '{"consistency_flag": "inconsistent", "confidence": 0.7, "notes": "Why-text names a different problem."}'
        )
        with patch.object(verification, "_get_client", return_value=mock_client):
            result = verification.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result["consistency_flag"] == "inconsistent"
        captured = capsys.readouterr()
        assert "INCONSISTENT" in captured.out

    def test_inconsistent_flag_never_mutates_the_decision_dict(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
        mock_client = _mock_client_returning(
            '{"consistency_flag": "inconsistent", "confidence": 0.7, "notes": "Mismatch."}'
        )
        decision_copy = dict(SAMPLE_DECISION)
        with patch.object(verification, "_get_client", return_value=mock_client):
            verification.verify_decision(decision_copy, SAMPLE_EVIDENCE)
        assert decision_copy == SAMPLE_DECISION


class TestInvalidJson:
    def test_malformed_json_falls_back_to_unchecked(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
        mock_client = _mock_client_returning("this is not json at all")
        with patch.object(verification, "_get_client", return_value=mock_client):
            result = verification.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result == verification.UNCHECKED_RESULT

    def test_json_missing_required_keys_falls_back_to_unchecked(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
        mock_client = _mock_client_returning('{"consistency_flag": "consistent"}')
        with patch.object(verification, "_get_client", return_value=mock_client):
            result = verification.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result == verification.UNCHECKED_RESULT


class TestInvalidConfidence:
    def test_confidence_out_of_range_falls_back_to_unchecked(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
        mock_client = _mock_client_returning(
            '{"consistency_flag": "consistent", "confidence": 5.0, "notes": "ok"}'
        )
        with patch.object(verification, "_get_client", return_value=mock_client):
            result = verification.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result == verification.UNCHECKED_RESULT

    def test_non_numeric_confidence_falls_back_to_unchecked(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
        mock_client = _mock_client_returning(
            '{"consistency_flag": "consistent", "confidence": "high", "notes": "ok"}'
        )
        with patch.object(verification, "_get_client", return_value=mock_client):
            result = verification.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result == verification.UNCHECKED_RESULT

    def test_invalid_consistency_flag_value_falls_back_to_unchecked(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
        mock_client = _mock_client_returning(
            '{"consistency_flag": "maybe", "confidence": 0.5, "notes": "ok"}'
        )
        with patch.object(verification, "_get_client", return_value=mock_client):
            result = verification.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result == verification.UNCHECKED_RESULT


class TestApiFailureAndTimeout:
    def test_api_exception_falls_back_to_unchecked(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = RuntimeError("network error")
        with patch.object(verification, "_get_client", return_value=mock_client):
            result = verification.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result == verification.UNCHECKED_RESULT

    def test_timeout_falls_back_to_unchecked(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = TimeoutError("timed out")
        with patch.object(verification, "_get_client", return_value=mock_client):
            result = verification.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result == verification.UNCHECKED_RESULT

    def test_empty_response_text_falls_back_to_unchecked(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
        mock_client = _mock_client_returning("")
        with patch.object(verification, "_get_client", return_value=mock_client):
            result = verification.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert result == verification.UNCHECKED_RESULT


class TestNeverRaises:
    def test_verify_decision_never_raises_regardless_of_failure_mode(self, monkeypatch):
        monkeypatch.setenv("GEMINI_API_KEY", "fake-key-for-test")
        mock_client = MagicMock()
        mock_client.models.generate_content.side_effect = Exception("anything")
        with patch.object(verification, "_get_client", return_value=mock_client):
            result = verification.verify_decision(SAMPLE_DECISION, SAMPLE_EVIDENCE)
        assert "consistency_flag" in result
