"""Gemini-based decision CONSISTENCY VERIFICATION for the Unified Backend -
ported from adaptive-recovery-decision-support/verification.py (standalone
Phase 1 & 2, 14/14 tests passing there with mocked Gemini calls).

Advisory-only, never decision-making - mirrors adaptive_service.py's
existing _get_gemini_client/generate_farmer_explanation pattern for the
same reason that pattern exists there: Gemini is given the
already-finalized decision and can only comment on it, never alter it.

Reuses the SAME environment variables adaptive_service.py already reads
(GEMINI_API_KEY, GEMINI_MODEL_NAME with the same "gemini-2.5-flash"
default) - no new/duplicate API key or config convention is introduced.
Keeps its own lazy client cache (rather than sharing adaptive_service's),
mirroring the standalone design where explanation.py and verification.py
are deliberately kept independent so either can be tested/fail in
isolation.

Gemini receives ONLY this one case's already-computed values - never the
reference training dataset - so it cannot be led into acting as a second
rule engine.

If GEMINI_API_KEY is not set, the call fails/times out, or returns
invalid/unparseable JSON, this falls back to a safe "unchecked" result -
the recovery plan is still returned unmodified either way.

Nothing in this file executes on import.
"""

from __future__ import annotations

import json
import os

GEMINI_API_KEY_ENV_VAR = "GEMINI_API_KEY"
GEMINI_MODEL_NAME = os.environ.get("GEMINI_MODEL_NAME", "gemini-2.5-flash")

_client = None
_client_init_attempted = False

VALID_CONSISTENCY_FLAGS = {"consistent", "inconsistent", "unchecked"}

UNCHECKED_RESULT = {"consistency_flag": "unchecked", "confidence": 0.0, "notes": "Verification unavailable."}


def _get_client():
    global _client, _client_init_attempted
    if _client_init_attempted:
        return _client

    _client_init_attempted = True
    api_key = os.environ.get(GEMINI_API_KEY_ENV_VAR)
    if not api_key:
        return None

    try:
        from google import genai

        _client = genai.Client(api_key=api_key)
    except Exception as exc:  # pragma: no cover - defensive, missing package/bad key
        print(f"[verification_service] Gemini client unavailable, falling back to 'unchecked': {exc}")
        _client = None

    return _client


def _build_prompt(decision: dict, evidence: list[dict], severity_shadow: dict | None) -> str:
    evidence_lines = "\n".join(
        f"- {item['source']} detected {item['problem'].replace('_', ' ')} "
        f"(severity: {item['severity']}, confidence: {item.get('confidence')})"
        for item in evidence
    ) or "- No stress/pest evidence was flagged by the upstream components."

    shadow_line = "Not available."
    if severity_shadow and severity_shadow.get("status") == "ok":
        shadow_line = f"{severity_shadow['predicted_severity']} (shadow ML model, advisory only, not authoritative)"

    return (
        "You are a consistency checker for an already-finalized plant-health recovery "
        "decision. You do NOT decide or change anything - you only check whether the "
        "decision below is internally consistent with its own supporting evidence. "
        "Do not propose a different action, severity, or priority. Respond with STRICT "
        "JSON only, matching exactly this schema: "
        '{"consistency_flag": "consistent"|"inconsistent", "confidence": <0.0-1.0 float>, '
        '"notes": "<one short sentence>"}\n\n'
        f"Primary problem: {decision['primary_problem']}\n"
        f"Severity (rule-engine, authoritative): {decision['severity']}\n"
        f"Priority: {decision['priority']}\n"
        f"Recommended action: {decision['recommended_action']}\n"
        f"Secondary action: {decision['secondary_action']}\n"
        f"Why this action: {decision['why_this_action']}\n"
        f"Growth stage: {decision['growth_stage']}\n"
        f"Environmental context: {decision['environmental_context']}\n"
        f"Severity shadow ML prediction (advisory only): {shadow_line}\n"
        f"Supporting evidence:\n{evidence_lines}\n\n"
        "Flag 'inconsistent' only if the decision clearly contradicts its own stated "
        "evidence (e.g. names a problem no evidence item supports, or the why-text "
        "names a different primary problem than stated above). Respond now:"
    )


def _parse_and_validate(raw_text: str) -> dict | None:
    try:
        parsed = json.loads(raw_text)
    except (json.JSONDecodeError, TypeError):
        return None

    if not isinstance(parsed, dict):
        return None
    flag = parsed.get("consistency_flag")
    confidence = parsed.get("confidence")
    notes = parsed.get("notes")

    if flag not in VALID_CONSISTENCY_FLAGS:
        return None
    if not isinstance(confidence, (int, float)) or not (0.0 <= float(confidence) <= 1.0):
        return None
    if not isinstance(notes, str):
        return None

    return {"consistency_flag": flag, "confidence": float(confidence), "notes": notes}


def verify_decision(decision: dict, evidence: list[dict], severity_shadow: dict | None = None) -> dict:
    """Returns {"consistency_flag": "consistent"|"inconsistent"|"unchecked",
    "confidence": float, "notes": str}. Never raises - client acquisition
    is inside the same try/except as the API call (a lesson carried over
    from the standalone module, where this exact gap was found and fixed
    by its own test suite)."""
    try:
        client = _get_client()
        if client is None:
            return dict(UNCHECKED_RESULT)

        response = client.models.generate_content(
            model=GEMINI_MODEL_NAME,
            contents=_build_prompt(decision, evidence, severity_shadow),
            config={"response_mime_type": "application/json"},
        )
        text = (response.text or "").strip()
        validated = _parse_and_validate(text)
        if validated is None:
            print(f"[verification_service] Gemini returned invalid/unparseable JSON, falling back to 'unchecked': {text!r}")
            return dict(UNCHECKED_RESULT)

        if validated["consistency_flag"] == "inconsistent":
            _log_inconsistent_for_review(decision, validated)

        return validated
    except Exception as exc:  # pragma: no cover - defensive, network/quota/timeout/API/construction errors
        print(f"[verification_service] Gemini call failed, falling back to 'unchecked': {exc}")
        return dict(UNCHECKED_RESULT)


def _log_inconsistent_for_review(decision: dict, validated: dict) -> None:
    """Advisory-only logging for human review - does NOT feed back into
    training data, rule constants, or the response's decision fields."""
    print(
        "[verification_service] INCONSISTENT decision flagged for human review: "
        f"primary_problem={decision.get('primary_problem')!r}, "
        f"severity={decision.get('severity')!r}, priority={decision.get('priority')!r}, "
        f"notes={validated.get('notes')!r}"
    )
