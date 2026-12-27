# Adaptive Recovery Decision Support (Component 4) — Standalone Service

Turns the RGB, Thermal, and Environmental components' outputs into one farmer-facing recovery plan.

**Decision authority:** a deterministic rule engine (`knowledge_base.py`), unchanged by this phase.
**New in this phase (Phase 1 & 2):** a Severity *shadow* ML model and a Gemini consistency-verification
layer — both strictly advisory, never affecting the recovery plan actually produced. See
`ARCHITECTURE.md` for the full before/after diagram and safety guarantees.

## Run the API

```bash
cd adaptive-recovery-decision-support
python3 -m venv venv && source venv/bin/activate   # first time only
pip install -r requirements.txt
uvicorn app:app --reload --port 8002
```

`POST /generate-recovery-plan` body: `{"plant_id": str|null, "rgb_result": dict|null,
"thermal_result": dict|null, "environmental_result": dict|null}` — each `*_result` is the exact
JSON response body of that component's own `/predict` endpoint. All three are optional.

Response (all fields from before this phase are unchanged; two new fields added at the end):

```json
{
  "plant_id": "...",
  "recommended_action": "...",
  "priority": "High|Medium|Low",
  "why_this_action": "...",
  "why_this_action_source": "gemini|rule_based_fallback",
  "supporting_evidence": [...],
  "ml_severity_shadow_prediction": {
    "model_version": "severity_shadow_v1",
    "shadow_mode": true,
    "status": "ok|skipped|unavailable|error",
    "predicted_severity": "High|Medium|Low",
    "class_probabilities": {"High": 0.0, "Medium": 0.0, "Low": 0.0}
  },
  "verification": {
    "consistency_flag": "consistent|inconsistent|unchecked",
    "confidence": 0.0,
    "notes": "..."
  },
  "details": { "...": "unchanged from before this phase" }
}
```

## Run tests

```bash
pytest tests/ -v
```

No `GEMINI_API_KEY` is required — all Gemini calls in the test suite are mocked. See `TEST_REPORT.md`.

## Retrain the severity shadow model

```bash
python -m ml.train_severity_model
```

See `MODEL_TRAINING.md` for methodology and `MODEL_EVALUATION.md` for the actual measured results.

## How to disable the new layers

- **Disable shadow severity prediction:** point `severity_model.ARTIFACTS_DIR` at a path with no
  model (or delete `model_artifacts/severity_shadow_v1/`) — `predict_severity_shadow()` will then
  always return `{"status": "unavailable", ...}` and the recovery plan is otherwise unaffected.
  (A config flag to skip calling it entirely is a reasonable small follow-up, not implemented here
  since the fail-safe behavior already makes it a no-op without one.)
- **Run without Gemini:** unset/omit `GEMINI_API_KEY` (or leave `.env` without it) — both
  `explanation.py` (existing) and `verification.py` (new) fall back automatically:
  `why_this_action_source` becomes `"rule_based_fallback"` and `verification.consistency_flag`
  becomes `"unchecked"`. The recovery plan itself is never blocked by either.

## Project structure (this phase)

```
adaptive-recovery-decision-support/
├── app.py                  # FastAPI entrypoint (unchanged logic, 2 new response fields)
├── config.py                # rule constants (UNCHANGED)
├── fusion.py                 # normalization (1 new additive key: raw_sensor_features)
├── knowledge_base.py          # the 5 rules + Rule 4b (UNCHANGED - sole decision authority)
├── decision_engine.py          # orchestration (calls severity_model after apply_rules())
├── explanation.py              # Gemini rephrasing (UNCHANGED)
├── severity_model.py           # NEW - shadow inference, fail-safe
├── verification.py             # NEW - Gemini consistency check, fail-safe
├── validate_against_dataset.py # regression test vs. reference spreadsheet (still 100%)
├── ml/                          # NEW - training-only package (not imported by the live API)
│   ├── features.py               # canonical feature schema, shared train/inference
│   ├── baselines.py               # the two baselines a candidate model must beat
│   └── train_severity_model.py     # reproducible training/evaluation script
├── model_artifacts/severity_shadow_v1/  # NEW - trained model + schema + metadata
├── tests/                        # NEW - 57 tests (rule engine regression, ML, Gemini, integration)
├── dataset/                      # reference spreadsheet (NOT modified)
├── reports/                      # evaluation + validation output (generated, not hand-written)
├── ARCHITECTURE.md
├── MODEL_TRAINING.md
├── MODEL_EVALUATION.md
└── TEST_REPORT.md
```

## Explicit scope note

`unified-backend/` and the Flutter mobile app were **not modified** in this phase (by instruction —
this standalone service is being stabilized first; porting is a separate later phase).
