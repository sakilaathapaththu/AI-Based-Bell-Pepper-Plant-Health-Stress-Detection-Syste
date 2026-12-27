"""Feature schema shared by training (train_severity_model.py) and
inference (severity_model.py) for the Severity shadow model.

Defining the feature list in exactly one place - instead of duplicating it
between the training script and the inference module - is deliberate: any
drift between what the model was trained on and what it is fed at
inference time would silently corrupt predictions.

Feature selection rationale (every feature here must be genuinely
available at inference time, inside the standalone Adaptive Recovery
service, BEFORE severity is known):

- Primary_Problem: already deterministically computed by
  knowledge_base.select_primary_problem() from the fused RGB/Thermal
  evidence flags, before severity is ever consulted (config.py Rule 1 runs
  before Rule 4) - genuinely available, not leaked from the target.
- Growth_Stage: comes straight from the Environmental component's own
  /predict response (environmental_result["growth_stage"]) - available.
- Environmental_Stress_Class: comes straight from the Environmental
  component's own /predict response (environmental_result["stress_type"])
  - available.
- Air_Temperature_C / Relative_Humidity_pct / Light_Intensity_lux /
  Soil_Temperature_C: present in the Environmental component's own
  /predict response under "current_environment" (see
  environmental-stress-prediction/app.py) - available.

Deliberately EXCLUDED despite being in the reference spreadsheet:
- Time (Morning/Midday/Afternoon/Evening): the Environmental component's
  live /predict response carries a timestamp, not this bucketed label, and
  there is no existing, validated mapping from timestamp -> this exact
  bucketing in any component today. Inventing one here would add
  undocumented logic outside this task's scope and risk a silent mismatch
  between train-time and inference-time values. Excluded rather than
  guessed.
- Recommended_Action, Secondary_Action, Why_This_Action, Priority,
  Expert_Validation, Agronomic_Evidence, Data_Type, Case_ID: all are
  either the target itself, downstream of the target (Priority is a fixed
  function of Severity), or constant metadata - using any of these as a
  feature would leak the target or add zero signal.

Nothing in this module executes on import.
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

CATEGORICAL_FEATURES = ["Primary_Problem", "Growth_Stage", "Environmental_Stress_Class"]
NUMERIC_FEATURES = [
    "Air_Temperature_C",
    "Relative_Humidity_pct",
    "Light_Intensity_lux",
    "Soil_Temperature_C",
]
FEATURE_COLUMNS = CATEGORICAL_FEATURES + NUMERIC_FEATURES
TARGET_COLUMN = "Severity"

# Values the categorical features may legitimately take, mirrored from
# config.py/the reference dataset - used at inference time to detect
# genuinely unknown/unexpected categories (e.g. a future upstream taxonomy
# change) rather than silently mis-encoding them.
KNOWN_PRIMARY_PROBLEMS = ["Water Deficit", "Thrips", "Aphid", "Nutrient Deficiency", "Healthy"]
KNOWN_GROWTH_STAGES = ["Seedling", "Vegetative", "Flowering", "Fruit Development", "Fruit Maturation"]
KNOWN_ENVIRONMENTAL_CLASSES = [
    "No Significant Environmental Stress",
    "Heat Stress",
    "Cold Stress",
    "High Humidity Stress",
    "Low Humidity Stress",
    "High Light Stress",
    "Low Light Stress",
    "Root-Zone Heat Stress",
    "Root-Zone Cold Stress",
    "Combined Environmental Stress",
]


def load_training_frame(dataset_path: Path) -> pd.DataFrame:
    """Loads the reference spreadsheet and returns only the rows with a
    non-null Severity (i.e. excludes the 53 Healthy rows, which have no
    severity to predict - see config.py/knowledge_base.py: a Healthy
    primary_problem never reaches severity_to_priority with a real
    severity value in production either)."""
    df = pd.read_excel(dataset_path, sheet_name="Recovery_Plan_500")
    labeled = df[df[TARGET_COLUMN].notna()].copy()
    return labeled


def build_feature_frame(labeled_df: pd.DataFrame) -> pd.DataFrame:
    """Selects exactly FEATURE_COLUMNS, in order, from a dataframe shaped
    like the reference spreadsheet (used at training time)."""
    return labeled_df[FEATURE_COLUMNS].copy()


def feature_dict_to_frame(feature_dict: dict) -> pd.DataFrame:
    """Converts a single inference-time feature dict (built by
    severity_model.py from the fused Adaptive Recovery inputs) into a
    one-row dataframe with exactly FEATURE_COLUMNS, in the same order used
    at training time - required because the sklearn ColumnTransformer
    pipeline was fit on that exact column order/name set."""
    return pd.DataFrame([{col: feature_dict.get(col) for col in FEATURE_COLUMNS}])
