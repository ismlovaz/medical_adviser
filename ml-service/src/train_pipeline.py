"""
Training pipeline for Smart Medical Advisor (v2).

Run from the ml-service folder:   python -m src.train_pipeline

Trains the two production models with the configuration selected in
notebooks/model_experiments.ipynb (saved to reports/best_params.json):

- Basic    : Kaggle Cardiovascular Disease (70,000 rows, cleaned to ~68,600)
- Clinical : Heart Failure Prediction (918 rows)

For each mode:
 1. load + clean data (src/preprocessing.py)
 2. stratified 85 / 15 development / test split (random_state = 42, same as the notebook)
 3. Pipeline = preprocessing + Stacking(tuned XGBoost, tuned CatBoost -> LogisticRegression)
 4. CalibratedModel: calibrator fitted on 5-fold out-of-fold predictions, screening threshold
    = highest threshold with out-of-fold recall >= target, ensemble refitted on the dev set
 5. evaluation on the untouched test set
 6. models/<mode>_model_v2.joblib with model, threshold, metrics and a SHAP background sample
"""
import json
import os
import platform
import time
import warnings
from datetime import datetime, timezone

import joblib
import numpy as np
import sklearn
from sklearn.metrics import (accuracy_score, brier_score_loss, confusion_matrix, f1_score,
                             precision_score, recall_score, roc_auc_score)
from sklearn.model_selection import train_test_split

from .model import CalibratedModel, build_stacking, full_pipeline
from .preprocessing import (BASIC_INPUT, CLINICAL_INPUT, clean_cardio, load_cardio, load_heart,
                            make_basic_preprocessor, make_clinical_preprocessor, split_basic,
                            split_clinical)

warnings.filterwarnings("ignore")

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS_DIR = os.path.join(BASE_DIR, "models")
PARAMS_PATH = os.path.join(BASE_DIR, "reports", "best_params.json")
RANDOM_STATE = 42
TEST_SIZE = 0.15
MODEL_VERSION = "v2"

# Fallback configuration, used only if reports/best_params.json is missing.
DEFAULT_PARAMS = {
    "basic": {"xgb": {"n_estimators": 500, "max_depth": 4, "learning_rate": 0.03},
              "cat": {"iterations": 500, "depth": 6, "learning_rate": 0.05}},
    "clinical": {"xgb": {"n_estimators": 300, "max_depth": 3, "learning_rate": 0.03},
                 "cat": {"iterations": 500, "depth": 4, "learning_rate": 0.03}},
    "calibration": {"basic": "isotonic", "clinical": "sigmoid"},
    "target_recall": {"basic": 0.80, "clinical": 0.90},
}


def load_params() -> dict:
    if os.path.exists(PARAMS_PATH):
        with open(PARAMS_PATH, encoding="utf-8") as f:
            params = json.load(f)
        print(f"Using tuned parameters from {PARAMS_PATH}")
        return params
    print("reports/best_params.json not found - using default parameters")
    return DEFAULT_PARAMS


def evaluate(y, prob, threshold) -> dict:
    pred = (prob >= threshold).astype(int)
    tn, fp, fn, tp = confusion_matrix(y, pred).ravel()
    return {
        "roc_auc": float(roc_auc_score(y, prob)),
        "brier": float(brier_score_loss(y, prob)),
        "threshold": float(threshold),
        "accuracy": float(accuracy_score(y, pred)),
        "precision": float(precision_score(y, pred)),
        "recall": float(recall_score(y, pred)),
        "specificity": float(tn / (tn + fp)),
        "f1": float(f1_score(y, pred)),
        "confusion_matrix": [[int(tn), int(fp)], [int(fn), int(tp)]],
        "n_test": int(len(y)),
    }


def train_mode(mode: str, params: dict) -> dict:
    print("\n" + "=" * 70 + f"\n  {mode.upper()} MODEL\n" + "=" * 70)
    if mode == "basic":
        df, cleaning = clean_cardio(load_cardio())
        X, y = split_basic(df)
        prep, columns = make_basic_preprocessor(), BASIC_INPUT
    else:
        df = load_heart()
        cleaning = {"rows_raw": len(df), "cholesterol_zero": int((df["Cholesterol"] == 0).sum())}
        X, y = split_clinical(df)
        prep, columns = make_clinical_preprocessor(), CLINICAL_INPUT

    X_dev, X_test, y_dev, y_test = train_test_split(X, y, test_size=TEST_SIZE, stratify=y,
                                                    random_state=RANDOM_STATE)
    print(f"dev {len(X_dev):,} / test {len(X_test):,}   disease rate {y.mean():.3f}")

    method = params["calibration"][mode]
    target = params["target_recall"][mode]
    t = time.time()
    model = CalibratedModel(full_pipeline(prep, build_stacking(params[mode]["xgb"], params[mode]["cat"])),
                            method=method, cv=5, target_recall=target).fit(X_dev, y_dev)
    print(f"trained in {time.time() - t:.0f}s   calibration={method}   threshold={model.threshold_:.2f} "
          f"(out-of-fold recall {model.oof_recall_:.3f}, target {target})")

    prob = model.predict_proba(X_test)[:, 1]
    metrics = {"screening": evaluate(y_test, prob, model.threshold_), "at_0.5": evaluate(y_test, prob, 0.5)}
    m = metrics["screening"]
    print(f"TEST  ROC-AUC {m['roc_auc']:.4f}  Brier {m['brier']:.4f}  |  @{m['threshold']:.2f}: "
          f"acc {m['accuracy']:.3f}  recall {m['recall']:.3f}  precision {m['precision']:.3f}  "
          f"specificity {m['specificity']:.3f}")

    artifact = {
        "model": model,
        "input_columns": columns,
        "threshold": float(model.threshold_),
        "calibration": method,
        "target_recall": target,
        "metrics": metrics,
        "cleaning": cleaning,
        "background": X_dev.sample(100, random_state=0).reset_index(drop=True),   # for SHAP
        "params": {"xgb": params[mode]["xgb"], "cat": params[mode]["cat"]},
        "version": f"{mode}_{MODEL_VERSION}",
        "trained_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "sklearn_version": sklearn.__version__,
        "python_version": platform.python_version(),
    }
    os.makedirs(MODELS_DIR, exist_ok=True)
    path = os.path.join(MODELS_DIR, f"{mode}_model_{MODEL_VERSION}.joblib")
    joblib.dump(artifact, path, compress=3)
    print(f"saved {path}")
    return metrics


def main():
    params = load_params()
    summary = {mode: train_mode(mode, params) for mode in ("basic", "clinical")}
    with open(os.path.join(MODELS_DIR, "metrics.json"), "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)
    print("\nTRAINING COMPLETE")
    for mode, m in summary.items():
        s = m["screening"]
        print(f"  {mode:<9} AUC {s['roc_auc']:.4f}  recall {s['recall']:.3f}  accuracy {s['accuracy']:.3f} "
              f"@ threshold {s['threshold']:.2f}")


if __name__ == "__main__":
    np.random.seed(RANDOM_STATE)
    main()
