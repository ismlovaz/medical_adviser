"""
SHAP explainability for Smart Medical Advisor.

The served model is a calibrated stacking ensemble (XGBoost + CatBoost -> logistic
regression -> isotonic/sigmoid calibration) with feature engineering inside the
pipeline. TreeExplainer can only explain one tree model, and in log-odds units, so
its numbers would not match the risk percentage shown to the user.

We therefore explain the *whole* served model with SHAP's model-agnostic
ExactExplainer in probability space, over the raw inputs the user typed. With 11
inputs, all 2^11 feature coalitions are evaluated, so the values are the exact
(interventional) Shapley values: deterministic, and ~0.1 s per patient.

    risk(patient) = base_value + sum(shap_values)

where base_value is the average predicted risk over a background sample of the
training data. Each value is the change in risk probability (e.g. +0.12 = +12
percentage points) caused by that input.
"""
from typing import Any, Dict, List

import numpy as np
import pandas as pd
import shap

FEATURE_LABELS = {
    # Basic mode (Kaggle cardio_train)
    "age": "Age", "gender": "Sex", "height": "Height", "weight": "Weight",
    "ap_hi": "Systolic blood pressure", "ap_lo": "Diastolic blood pressure",
    "cholesterol": "Cholesterol level", "gluc": "Glucose level", "smoke": "Smoking",
    "alco": "Alcohol intake", "active": "Physical activity",
    # Clinical mode (heart.csv)
    "Age": "Age", "Sex": "Sex", "ChestPainType": "Chest pain type",
    "RestingBP": "Resting blood pressure", "Cholesterol": "Serum cholesterol",
    "FastingBS": "Fasting blood sugar > 120 mg/dl", "RestingECG": "Resting ECG",
    "MaxHR": "Maximum heart rate", "ExerciseAngina": "Exercise-induced angina",
    "Oldpeak": "ST depression (Oldpeak)", "ST_Slope": "ST segment slope",
}


class RiskExplainer:
    """Exact SHAP over the full served model, in probability units."""

    def __init__(self, model, background: pd.DataFrame):
        self.model = model
        self.columns = list(background.columns)
        self._masker = shap.maskers.Independent(background.values, max_samples=len(background))
        self._explainer = shap.ExactExplainer(self._predict, self._masker)
        self.base_value = float(np.mean(self._predict(background.values)))

    def _predict(self, A) -> np.ndarray:
        return self.model.predict_proba(pd.DataFrame(np.asarray(A, dtype=float), columns=self.columns))[:, 1]

    def shap_matrix(self, X: pd.DataFrame) -> np.ndarray:
        """SHAP values for many rows (used for global plots in the notebook)."""
        return self._explainer(X[self.columns].values, silent=True).values

    def explain(self, x: pd.DataFrame, top_k: int = 5) -> Dict[str, Any]:
        values = self.shap_matrix(x)[0]
        shap_dict = {name: round(float(v), 4) for name, v in zip(self.columns, values)}
        ranked = sorted(shap_dict.items(), key=lambda kv: abs(kv[1]), reverse=True)[:top_k]
        top_factors: List[Dict[str, Any]] = []
        for name, impact in ranked:
            direction = "increases" if impact > 0 else "decreases"
            label = FEATURE_LABELS.get(name, name)
            top_factors.append({
                "feature": name,
                "label": label,
                "value": float(x.iloc[0][name]),
                "impact": round(impact, 4),
                "impact_pct_points": round(impact * 100, 1),
                "direction": direction,
                "description": f"{label} {direction} the risk by {abs(impact) * 100:.1f} percentage points",
            })
        return {"shap_values": shap_dict, "base_value": round(self.base_value, 4), "top_factors": top_factors}
