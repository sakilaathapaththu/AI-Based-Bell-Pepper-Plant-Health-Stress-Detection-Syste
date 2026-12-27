# Test Report — Phase 1 & 2 (Severity Shadow Model + Gemini Verification)

Run with: `pytest tests/ -v` (from `adaptive-recovery-decision-support/`, inside its venv).

## Result

```
57 passed in 4.90s
```

No failures, no skipped tests, no real Gemini API key or network access used (all Gemini calls
in `tests/test_verification.py` and `tests/test_integration.py` are mocked via
`unittest.mock.patch.object(verification, "_get_client", ...)`).

## Coverage by area

### `tests/test_knowledge_base.py` — 17 tests, all passing
Regression tests confirming the pre-existing rule engine's behavior is unchanged:
priority order (4 tests), secondary action selection (3), severity→priority mapping (4),
60-minute risk escalation (4), environmental heat/load addendum (3), and 3 end-to-end
`apply_rules()` cases (Healthy input, multiple simultaneous flags, missing severity).

### `tests/test_severity_model.py` — 15 tests, all passing
Model loading (2), valid prediction + probability validation (3), Healthy-is-skipped (2),
missing features (2), unknown categories handled via `OneHotEncoder(handle_unknown="ignore")` (2),
invalid input (2), corrupted/missing artifact (2). Confirms `predict_severity_shadow()` never
raises under any tested failure mode.

### `tests/test_verification.py` — 14 tests, all passing
Missing API key (1), consistent decision (1), inconsistent decision + logging (2), invalid JSON (2),
invalid confidence/flag values (3), API exception/timeout/empty response (3), and a final
catch-all "never raises" test (1). One genuine bug was found and fixed during this work: the
original `_get_client()` call in `verify_decision()` sat outside the `try/except` block, so a
client-construction failure (simulated in
`TestOptionalFailuresDoNotBreakRecoveryPlan::test_verification_failure_does_not_break_plan_generation`)
would have propagated as an unhandled exception instead of falling back to `"unchecked"`. Fixed by
moving the client acquisition inside the same `try` block as the API call (see `verification.py`).

### `tests/test_integration.py` — 8 tests, all passing
- `test_same_request_produces_same_original_decision_fields` — confirms the exact same
  `primary_problem`/`severity`/`priority`/`recommended_action`/`secondary_action`/`why_this_action`
  as calling `fusion.py` + `knowledge_base.py` directly, bypassing the new additions.
- `test_shadow_prediction_present_but_separate_key` — confirms the new field exists without
  touching the authoritative `severity` field.
- `test_inconsistent_gemini_flag_still_returns_original_decision` — confirms a flagged
  `"inconsistent"` result from (mocked) Gemini does not change `priority` or any decision field.
- `test_all_original_fields_still_present` / `test_new_fields_are_additive_only` — API contract
  backward-compatibility.
- Three "optional failure" tests confirm recovery-plan generation completes successfully even when
  the severity model artifact is unavailable, Gemini verification raises, or RGB/Thermal/
  Environmental inputs are all missing.

## Original-vs-new decision comparison

Manually verified during development (via `python -c`, ad hoc, not saved as a script) that calling
`decision_engine.generate_recovery_plan()` with a Water-Deficit-under-heat-stress request produced
the exact same `primary_problem`/`severity`/`priority`/`recommended_action` as before this phase's
changes. This comparison is now a permanent, repeatable automated test:
`tests/test_integration.py::TestDecisionUnchangedByNewLayers::test_same_request_produces_same_original_decision_fields`,
which asserts `decision_engine.generate_recovery_plan()`'s decision fields match calling
`fusion.fuse_inputs()` + `knowledge_base.apply_rules()` directly (the pre-this-phase code path) —
passing, confirmed in the `pytest` run above.

## Regression check against the reference dataset

Re-ran `python validate_against_dataset.py` after all changes in this phase:

```
[validate] Checked 500 reference cases.

  Primary_Problem: 500/500 exact matches (100.0%)
  Secondary_Action: 500/500 exact matches (100.0%)
  Recommended_Action: 500/500 exact matches (100.0%)
  Priority: 500/500 exact matches (100.0%)
  Why_This_Action: 500/500 exact matches (100.0%)

[validate] All fields matched exactly on every reference case.
```

Unchanged from before this phase's work — confirms `knowledge_base.py`'s decision logic was not
altered.

## How to run tests

```bash
cd adaptive-recovery-decision-support
source venv/bin/activate
pip install -r requirements.txt
pytest tests/ -v
```

No `GEMINI_API_KEY` is required to run the test suite — all Gemini interactions are mocked.
