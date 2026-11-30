"""
Model building blocks shared by the experiments notebook and train_pipeline.py.

- build_stacking(): XGBoost + CatBoost stacked with a logistic-regression meta-model
- CalibratedModel: wraps any fitted classifier with a probability calibrator that is
  fitted on *out-of-fold* predictions, and stores the screening decision threshold
- choose_threshold(): picks the highest threshold that still reaches a target
  sensitivity (recall), because in screening a missed sick patient is worse than a
  false alarm, while a too-low threshold would flag almost everybody
"""
import numpy as np
from sklearn.base import BaseEstimator, ClassifierMixin, clone
from sklearn.ensemble import StackingClassifier
from sklearn.isotonic import IsotonicRegression
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import recall_score
from sklearn.model_selection import StratifiedKFold, cross_val_predict
from sklearn.pipeline import Pipeline
import xgboost as xgb
from catboost import CatBoostClassifier

RANDOM_STATE = 42


def make_xgb(**params):
    base = dict(n_estimators=300, max_depth=4, learning_rate=0.05, subsample=0.8,
                colsample_bytree=0.8, eval_metric="logloss", random_state=RANDOM_STATE,
                n_jobs=-1, tree_method="hist")
    base.update(params)
    return xgb.XGBClassifier(**base)


def make_catboost(**params):
    base = dict(iterations=500, depth=6, learning_rate=0.05, random_seed=RANDOM_STATE,
                verbose=False, loss_function="Logloss", allow_writing_files=False, thread_count=-1)
    base.update(params)
    return CatBoostClassifier(**base)


def build_stacking(xgb_params=None, cat_params=None, meta_C=1.0, cv=3):
    return StackingClassifier(
        estimators=[("xgb", make_xgb(**(xgb_params or {}))),
                    ("cat", make_catboost(**(cat_params or {})))],
        final_estimator=LogisticRegression(C=meta_C, max_iter=1000),
        cv=StratifiedKFold(n_splits=cv, shuffle=True, random_state=RANDOM_STATE),
        stack_method="predict_proba", n_jobs=1,
    )


def choose_threshold(y_true, prob, target_recall=0.80):
    """Highest threshold in [0.05, 0.95] whose recall on (y_true, prob) is >= target_recall.

    Returns (threshold, achieved_recall)."""
    y_true = np.asarray(y_true); prob = np.asarray(prob)
    grid = np.round(np.arange(0.05, 0.951, 0.01), 2)
    best_t, best_r = 0.05, recall_score(y_true, prob >= 0.05)
    for t in grid:
        r = recall_score(y_true, prob >= t, zero_division=0)
        if r >= target_recall:
            best_t, best_r = t, r
    return float(best_t), float(best_r)


class _Platt:
    """Sigmoid (Platt) calibration on the log-odds of the raw probability."""

    def fit(self, p, y):
        self.lr = LogisticRegression(C=1e6, max_iter=1000).fit(_logit(p).reshape(-1, 1), y)
        return self

    def predict(self, p):
        return self.lr.predict_proba(_logit(p).reshape(-1, 1))[:, 1]


def _logit(p):
    p = np.clip(np.asarray(p, dtype=float), 1e-6, 1 - 1e-6)
    return np.log(p / (1 - p))


def make_calibrator(method, p, y):
    if method == "isotonic":
        return IsotonicRegression(out_of_bounds="clip", y_min=0, y_max=1).fit(p, y)
    if method == "sigmoid":
        return _Platt().fit(p, y)
    return None


class CalibratedModel(BaseEstimator, ClassifierMixin):
    """Fitted classifier + calibrator learned on out-of-fold predictions + decision threshold.

    fit(X, y):
      1. out-of-fold raw probabilities with `cv` folds (no sample is scored by a model
         that saw it during training)
      2. calibrator (isotonic or sigmoid) fitted on those OOF probabilities
      3. threshold chosen on the calibrated OOF probabilities (highest one with recall >= target)
      4. the estimator is refitted on all of X
    """

    def __init__(self, estimator, method="isotonic", cv=5, target_recall=0.80):
        self.estimator = estimator
        self.method = method
        self.cv = cv
        self.target_recall = target_recall

    def fit(self, X, y):
        skf = StratifiedKFold(n_splits=self.cv, shuffle=True, random_state=RANDOM_STATE)
        oof = cross_val_predict(clone(self.estimator), X, y, cv=skf, method="predict_proba")[:, 1]
        self.oof_raw_, self.oof_y_ = oof, np.asarray(y)
        self.set_calibration(self.method)
        self.estimator_ = clone(self.estimator).fit(X, y)
        self.classes_ = np.array([0, 1])
        return self

    def set_calibration(self, method, target_recall=None):
        """(Re)fit the calibrator and threshold on the stored OOF predictions (no retraining)."""
        self.method = method
        if target_recall is not None:
            self.target_recall = target_recall
        self.calibrator_ = make_calibrator(method, self.oof_raw_, self.oof_y_)
        self.oof_prob_ = self._calibrate(self.oof_raw_)
        self.threshold_, self.oof_recall_ = choose_threshold(self.oof_y_, self.oof_prob_, self.target_recall)
        return self

    def _calibrate(self, p):
        return p if self.calibrator_ is None else np.clip(self.calibrator_.predict(p), 0, 1)

    def predict_proba(self, X):
        q = self._calibrate(self.estimator_.predict_proba(X)[:, 1])
        return np.column_stack([1 - q, q])

    def predict(self, X):
        return (self.predict_proba(X)[:, 1] >= self.threshold_).astype(int)


def risk_level(prob: float, threshold: float) -> str:
    """Three bands for the UI. Below the screening threshold = Low."""
    high_cut = max(0.65, threshold + 0.15)
    if prob < threshold:
        return "Low"
    return "High" if prob >= high_cut else "Moderate"


def full_pipeline(preprocessor, classifier):
    return Pipeline([("prep", preprocessor), ("clf", classifier)])
