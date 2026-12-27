"""Training-time ML package for the Severity shadow model.

Nothing in this package is imported by the live request path
(app.py/decision_engine.py) - it is used only by train_severity_model.py to
produce the versioned artifact that severity_model.py (at the project root)
loads for shadow inference. Kept separate from severity_model.py so that
scikit-learn/xgboost/pandas-heavy training code never needs to be imported
by the FastAPI process at request time - the FastAPI process only ever
loads a plain joblib artifact.
"""
