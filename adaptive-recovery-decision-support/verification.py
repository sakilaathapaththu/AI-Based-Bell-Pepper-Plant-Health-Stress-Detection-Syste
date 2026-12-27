"""Gemini-based decision CONSISTENCY VERIFICATION - advisory-only, never
decision-making. See explanation.py for the related (and structurally
identical) farmer-explanation rephrasing layer this mirrors.

Gemini here is asked exactly one question: "is this already-decided
recovery plan internally consistent with the evidence it's based on?" It
is explicitly instructed NOT to re-decide the problem, severity, priority,
or action, and its structured output cannot express a new decision even
if it tried - the schema only has room for a flag/confidence/notes.

Gemini receives ONLY this one case's already-computed values (RGB/Thermal/
Environmental final results, the fused evidence list, the rule engine's
decision, and the severity shadow model's prediction if available) - it
never receives the reference training dataset, so it cannot be led into
acting as a second rule engine by pattern-matching against it.

If GEMINI_API_KEY is not set, the API call fails/times out, or returns
invalid/unparseable JSON, this falls back to a safe "unchecked" result -
the recovery plan is still returned unmodified either way; verification
failing is never allowed to block or alter it. Results are never reused as
ML training labels anywhere in this project.

Nothing in this file executes on import.
"""

from __future__ import annotations

import json
import os

from dotenv import load_dotenv

load_dotenv()

import config

_client = None
_client_init_attempted = False

VALID_CONSISTENCY_FLAGS = {"consistent", "inconsistent", "unchecked"}

UNCHECKED_RESULT = {"consistency_flag": "unchecked", "confidence": 0.0, "notes": "Verification unavailable."}


def _get_client():
    global _client, _client_init_attempted
    if _client_init_attempted:
        return _client

    _client_init_attempted = True
    api_key = os.environ.get(config.GEMINI_API_KEY_ENV_VAR)
    if not api_key:
        return None

    try:
        from google import genai

        _client = genai.Client(api_key=api_key)
    except Exception as exc:  # pragma: no cover - defensive, missing package/bad key
        print(f"[verification] Gemini client unavailable, falling back to 'unchecked': {exc}")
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
    is inside the same try/except as the API call itself, since a client
    constructor failure must degrade exactly the same way as a network/API
    failure, not propagate."""
    try:
        client = _get_client()
        if client is None:
            return dict(UNCHECKED_RESULT)

        response = client.models.generate_content(
            model=config.GEMINI_MODEL_NAME,
            contents=_build_prompt(decision, evidence, severity_shadow),
            config={"response_mime_type": "application/json"},
        )
        text = (response.text or "").strip()
        validated = _parse_and_validate(text)
        if validated is None:
            print(f"[verification] Gemini returned invalid/unparseable JSON, falling back to 'unchecked': {text!r}")
            return dict(UNCHECKED_RESULT)

        if validated["consistency_flag"] == "inconsistent":
            _log_inconsistent_for_review(decision, validated)

        return validated
    except Exception as exc:  # pragma: no cover - defensive, network/quota/timeout/API errors
        print(f"[verification] Gemini call failed, falling back to 'unchecked': {exc}")
        return dict(UNCHECKED_RESULT)


def _log_inconsistent_for_review(decision: dict, validated: dict) -> None:
    """Advisory-only logging for human review - deliberately does NOT
    feed back into training data, rule constants, or the response's
    decision fields. A print-based log is the minimal safe placeholder;
    swapping this for a real sink (file/DB/ticket queue) is a future,
    separately-reviewed change, not implemented here."""
    print(
        "[verification] INCONSISTENT decision flagged for human review: "
        f"primary_problem={decision.get('primary_problem')!r}, "
        f"severity={decision.get('severity')!r}, priority={decision.get('priority')!r}, "
        f"notes={validated.get('notes')!r}"
    )
