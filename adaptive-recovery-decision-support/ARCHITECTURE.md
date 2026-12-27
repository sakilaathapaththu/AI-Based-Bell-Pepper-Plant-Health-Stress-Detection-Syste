# Adaptive Recovery Decision Support — Architecture

## Status

This document describes the **standalone** `adaptive-recovery-decision-support/` service only.
`unified-backend/` has **not** been touched in this phase and still runs its own
duplicated copy of the pre-existing logic (see `unified-backend/app/services/adaptive_service.py`).
Porting these changes into `unified-backend/` is a separate, later phase.

## Existing architecture (preserved, unchanged in decision logic)

```
RGB result ─┐
Thermal result ─┼──▶ fusion.py ──▶ flags / severities / environmental_stress_class / growth_stage
Environmental result ─┘                              │
                                                       ▼
                                      knowledge_base.apply_rules()
                                  (Rules 1–5 + 4b — SOLE decision authority,
                                   unchanged: priority order, action templates,
                                   severity→priority map, risk escalation, why-text)
                                                       │
                                                       ▼
                                      explanation.py (Gemini rephrasing,
                                       falls back to rule-based text on any failure)
                                                       │
                                                       ▼
                                              Recovery Plan response
```

`decision_engine.py` orchestrates `fusion.py` → `knowledge_base.py`. `app.py` then calls
`explanation.py`. None of `config.py`, `fusion.py`'s existing functions/signatures, or
`knowledge_base.py` were modified to decision-affecting logic in this phase — see "What changed" below.

`validate_against_dataset.py` still reports **500/500 (100%) exact match** on
Primary_Problem, Secondary_Action, Recommended_Action, Priority, and Why_This_Action against
the reference spreadsheet, confirmed by re-running it after all changes in this phase.

## New architecture (this phase)

```
RGB result ─┐
Thermal result ─┼──▶ fusion.py (additive: now also returns raw_sensor_features)
Environmental result ─┘                              │
                                                       ▼
                                      knowledge_base.apply_rules()
                                   (UNCHANGED — still the sole decision authority)
                                                       │
                                                       ▼
                              [NEW] severity_model.predict_severity_shadow()
                         (shadow-mode only — logged under ml_severity_shadow_prediction,
                          NEVER read back into apply_rules(), NEVER overwrites severity/
                          priority/recommended_action)
                                                       │
                                                       ▼
                                      explanation.py (UNCHANGED, existing fallback)
                                                       │
                                                       ▼
                              [NEW] verification.verify_decision()
                         (Gemini consistency check — advisory-only, schema-constrained
                          {consistency_flag, confidence, notes}, fails safe to "unchecked",
                          logged for human review if "inconsistent", NEVER mutates the
                          decision)
                                                       │
                                                       ▼
                                   Recovery Plan response
                    (all original fields unchanged + 2 new additive fields:
                     ml_severity_shadow_prediction, verification)
```

## What changed, file by file

| File | Change | Decision-affecting? |
|---|---|---|
| `fusion.py` | `_normalize_environmental` now also returns `raw_sensor_features` (the Environmental component's own `current_environment` sub-object); `fuse_inputs()`'s return dict gained one new key, `raw_sensor_features` | No — purely additive key, existing keys/values unchanged |
| `decision_engine.py` | After `apply_rules()` runs, builds a feature dict and calls `severity_model.predict_severity_shadow()`; result attached under new key `ml_severity_shadow_prediction` | No — called after the decision exists, never fed back in |
| `app.py` | Imports `verification`; calls `verification.verify_decision()` after `explanation.generate_farmer_explanation()`; response gained two new top-level keys: `ml_severity_shadow_prediction`, `verification` | No — advisory-only, appended after the decision is finalized |
| `config.py` | Unchanged | — |
| `knowledge_base.py` | Unchanged | — |
| `explanation.py` | Unchanged | — |
| `requirements.txt` | Added `scikit-learn`, `xgboost`, `joblib`, `pytest` | — |
| `severity_model.py` | **New file** — shadow inference, fail-safe | No |
| `verification.py` | **New file** — Gemini consistency check, fail-safe | No |
| `ml/` | **New package** — training-only (features.py, baselines.py, train_severity_model.py), never imported by the live request path | No |
| `model_artifacts/severity_shadow_v1/` | **New** — trained model, feature schema, metadata | No |
| `tests/` | **New** — 57 tests across knowledge_base, severity_model, verification, integration | No |

## Safety guarantees (structural, not just documented)

1. `knowledge_base.apply_rules()` was not edited. The regression test (`validate_against_dataset.py`)
   still passes at 100% after this phase's changes, confirming the rule engine's decisions
   are byte-for-byte identical to before.
2. `severity_model.predict_severity_shadow()` is called strictly *after* `apply_rules()` in
   `decision_engine.py` — there is no code path where its output reaches `apply_rules()`'s inputs.
3. `verification.verify_decision()` is called *after* `explanation.generate_farmer_explanation()`
   in `app.py` — its structured output (`consistency_flag`/`confidence`/`notes`) has no field that
   maps onto `recommended_action`/`priority`/`severity`, so there is no field for it to overwrite
   even if it tried.
4. Both new modules return a safe fallback (`"unavailable"`/`"skipped"`/`"error"` for the shadow
   model; `"unchecked"` for verification) and never raise — confirmed by
   `tests/test_integration.py::TestOptionalFailuresDoNotBreakRecoveryPlan`.
5. Neither new module is given the reference training dataset at inference time — only the
   single case's already-computed values (see `verification.py`'s module docstring).

## Known limitation carried over, not fixed in this phase

`unified-backend/app/services/adaptive_service.py` still duplicates the pre-existing logic and does
**not** have the severity shadow model or verification layer — by explicit instruction, porting is
a separate phase.
