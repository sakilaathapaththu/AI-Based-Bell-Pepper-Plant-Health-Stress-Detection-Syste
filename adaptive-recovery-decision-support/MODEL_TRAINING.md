# Severity Shadow Model — Training Methodology

## Data source and provenance (read this first)

- `dataset/Component_4_Recovery_Plan_500_Cases (1)   - corrected.xlsx`, sheet `Recovery_Plan_500`.
- 500 rows total; **447 rows used for training** (the 53 `Healthy` rows have no `Severity` label —
  there is nothing to predict severity *for* when there is no flagged problem, matching production,
  where `knowledge_base.severity_to_priority(None)` is also never asked to classify anything).
- The dataset's own `README` sheet states: *"Synthetic/illustrative, not measured observations"* and
  instructs *"Validate final severity, priority and recovery rules against original agronomic sources
  and agricultural expert."* The `Expert_Validation` column is the literal string
  `"Pending expert validation"` on all 500 rows.
- **This model reproduces the reference spreadsheet's expert-designed severity pattern. It is NOT
  validated against real-world agronomic outcomes and must never be described as such** (carried
  into `model_artifacts/severity_shadow_v1/metadata.json`'s `data_provenance` field verbatim).

## Target

`Severity` — 3-class: `High` (332), `Medium` (67), `Low` (48) across the 447 labeled rows.

## Feature selection (see `ml/features.py` for the authoritative, documented list)

| Feature | Source at inference time | Why it's valid (not leakage) |
|---|---|---|
| `Primary_Problem` | `knowledge_base.select_primary_problem()`'s own output, computed before Severity is ever consulted (Rule 1 runs before Rule 4) | Genuinely available, not the target |
| `Growth_Stage` | Environmental component's `/predict` response (`growth_stage`) | Available |
| `Environmental_Stress_Class` | Environmental component's `/predict` response (`stress_type`) | Available |
| `Air_Temperature_C`, `Relative_Humidity_pct`, `Light_Intensity_lux`, `Soil_Temperature_C` | Environmental component's `/predict` response, `current_environment` sub-object | Available |

**Deliberately excluded:**
- `Time` (Morning/Midday/Afternoon/Evening): no existing, validated mapping from the live
  Environmental component's timestamp to this exact bucketing exists anywhere in the codebase.
  Inventing one would risk a silent train/inference mismatch — excluded rather than guessed.
- `Recommended_Action`, `Secondary_Action`, `Why_This_Action`: these are **deterministic string
  templates keyed off `Primary_Problem`** — `Recommended_Action` lexically contains a `Primary_Problem`
  cue in 500/500 rows; using these as features would leak the decision, not predict severity.
- `Priority`: a **fixed lookup from `Severity`** (`High→High, Medium→Medium, Low→Medium`) —
  using it as a feature would leak the target through its own derived value.
- `Expert_Validation`, `Agronomic_Evidence`, `Data_Type`, `Case_ID`: constant metadata / ID, zero signal.

## Models compared

1. **Logistic Regression** (`class_weight="balanced"`) — interpretable baseline.
2. **Random Forest** (300 trees, `class_weight="balanced"`).
3. **XGBoost** (300 trees, max_depth 4, learning_rate 0.1, class-imbalance handled via
   `compute_sample_weight("balanced", y)` since `XGBClassifier` has no `class_weight` param).

No deep learning — 447 rows does not justify it.

Preprocessing: `ColumnTransformer` with `OneHotEncoder(handle_unknown="ignore")` for the 3 categorical
features and `StandardScaler` for the 4 numeric features, inside an sklearn `Pipeline` per model so
preprocessing is identical for every fold and every model, and identical again at inference time
(`severity_model.py` loads the exact fitted pipeline, including its fitted encoder/scaler).

## Validation methodology

- **Stratified 5-fold cross-validation** (`StratifiedKFold(n_splits=5, shuffle=True, random_state=42)`),
  not a single train/test split — justified by the small N (447) and class imbalance (332/67/48).
- Metric: **macro-F1** (primary — treats all 3 classes equally, appropriate given the 74%/15%/11%
  imbalance) and weighted-F1 (secondary).
- **Two baselines fit on the exact same folds** (see `ml/baselines.py`):
  1. `GlobalMajorityBaseline` — always predicts the training fold's most frequent class.
  2. `PerPrimaryProblemMajorityBaseline` — predicts the most frequent `Severity` for that row's
     `Primary_Problem`, learned per fold. This is the **stronger** baseline (confirmed in
     `docs` discussion: e.g. Water Deficit rows are ~92% High) and is the one a candidate model
     must beat.
- **Adoption rule:** only the best candidate model, and only if its mean macro-F1 across folds
  exceeds the stronger baseline's, is refit on the full 447 rows and saved as an artifact. If no
  candidate clears this bar, **no model is saved** — see `ml/train_severity_model.py`'s
  `beats_stronger_baseline` check. This run did produce a model that cleared the bar (see
  `MODEL_EVALUATION.md` for the actual numbers) — adoption was not forced either way.

## Reproducibility

- `random_state=42` everywhere a seed is accepted (StratifiedKFold, LogisticRegression,
  RandomForestClassifier, XGBClassifier).
- `model_artifacts/severity_shadow_v1/metadata.json` records a SHA-256 checksum of the exact
  dataset file used (`dataset_sha256`), the training timestamp, and all CV metrics.

## How to retrain

```bash
cd adaptive-recovery-decision-support
source venv/bin/activate   # or create one: python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
python -m ml.train_severity_model
```

This overwrites `model_artifacts/severity_shadow_v1/` only if a candidate model beats the stronger
baseline on that run; otherwise it leaves `model_artifacts/` as-is from the prior run and prints
an explicit "NO MODEL SAVED" message. The original Excel dataset is only ever read, never written.
