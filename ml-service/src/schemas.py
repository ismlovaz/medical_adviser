"""
Pydantic v2 schemas for Smart Medical Advisor API.
Strict validation with Field constraints.
"""
from typing import List, Literal, Optional

import pandas as pd
from pydantic import BaseModel, Field, field_validator

from .preprocessing import (BASIC_INPUT, CHEST_PAIN_MAP, CLINICAL_INPUT, ECG_MAP, SEX_MAP,
                            SLOPE_MAP)


class BasicScreeningRequest(BaseModel):
    """Basic lifestyle screening - 11 features from Kaggle CVD dataset (70K rows)."""

    age: int = Field(..., ge=18, le=120, description="Age in years")
    gender: Literal[1, 2] = Field(..., description="1 = Female, 2 = Male")
    height: int = Field(..., ge=100, le=250, description="Height in cm")
    weight: float = Field(..., ge=20, le=300, description="Weight in kg")
    ap_hi: int = Field(..., ge=50, le=300, description="Systolic blood pressure")
    ap_lo: int = Field(..., ge=30, le=200, description="Diastolic blood pressure")
    cholesterol: Literal[1, 2, 3] = Field(..., description="1=normal, 2=above normal, 3=well above normal")
    gluc: Literal[1, 2, 3] = Field(..., description="1=normal, 2=above normal, 3=well above normal")
    smoke: bool = Field(..., description="Smoking status")
    alco: bool = Field(..., description="Alcohol intake")
    active: bool = Field(..., description="Physical activity")

    @field_validator("ap_lo")
    @classmethod
    def validate_bp(cls, v: int, info) -> int:
        values = info.data
        if "ap_hi" in values and v >= values["ap_hi"]:
            raise ValueError("Diastolic pressure must be lower than systolic")
        return v

    @property
    def bmi(self) -> float:
        return self.weight / ((self.height / 100) ** 2)

    def to_frame(self) -> pd.DataFrame:
        """One-row DataFrame in the model's raw input format (feature engineering happens in the pipeline)."""
        row = [self.age, self.gender, self.height, self.weight, self.ap_hi, self.ap_lo,
               self.cholesterol, self.gluc, int(self.smoke), int(self.alco), int(self.active)]
        return pd.DataFrame([row], columns=BASIC_INPUT, dtype=float)


class ClinicalScreeningRequest(BaseModel):
    """Clinical screening - 11 features from Heart Failure Prediction dataset (918 rows).

    This is a SEPARATE model with different features, not an extension of Basic.
    `cholesterol` may be omitted / null / 0 when it was not measured: the model was
    trained with an explicit "cholesterol missing" indicator.
    """

    age: int = Field(..., ge=18, le=120, description="Age in years")
    sex: Literal["M", "F"] = Field(..., description="M = Male, F = Female")
    chest_pain_type: Literal["ATA", "NAP", "ASY", "TA"] = Field(..., description="TA=Typical Angina, ATA=Atypical, NAP=Non-Anginal, ASY=Asymptomatic")
    resting_bp: int = Field(..., ge=50, le=300, description="Resting blood pressure in mm Hg")
    cholesterol: Optional[float] = Field(None, ge=0, le=700, description="Serum cholesterol in mg/dl; null or 0 = not measured")
    fasting_bs: bool = Field(..., description="Fasting blood sugar > 120 mg/dl")
    resting_ecg: Literal["Normal", "ST", "LVH"] = Field(..., description="Normal, ST-T abnormality, LV hypertrophy")
    max_hr: int = Field(..., ge=60, le=220, description="Maximum heart rate achieved")
    exercise_angina: bool = Field(..., description="Exercise-induced angina")
    oldpeak: float = Field(..., ge=-3, le=10, description="ST depression induced by exercise")
    st_slope: Literal["Up", "Flat", "Down"] = Field(..., description="Slope of peak exercise ST segment")

    @field_validator("cholesterol")
    @classmethod
    def validate_cholesterol(cls, v: Optional[float]) -> Optional[float]:
        if v is not None and 0 < v < 70:
            raise ValueError("Cholesterol must be in mg/dl (typically 100-600); use null if it was not measured")
        return v

    def to_frame(self) -> pd.DataFrame:
        row = [self.age, SEX_MAP[self.sex], CHEST_PAIN_MAP[self.chest_pain_type], self.resting_bp,
               self.cholesterol if self.cholesterol else 0.0, int(self.fasting_bs), ECG_MAP[self.resting_ecg],
               self.max_hr, int(self.exercise_angina), self.oldpeak, SLOPE_MAP[self.st_slope]]
        return pd.DataFrame([row], columns=CLINICAL_INPUT, dtype=float)


class RiskFactor(BaseModel):
    feature: str
    label: str
    value: float
    impact: float = Field(..., description="SHAP value: change in risk probability (0.05 = +5 percentage points)")
    impact_pct_points: float
    direction: Literal["increases", "decreases"]
    description: str


class PredictionResponse(BaseModel):
    """Unified response for both modes."""

    risk_score: float = Field(..., ge=0, le=1, description="Calibrated probability of cardiovascular disease")
    risk_percentage: float = Field(..., ge=0, le=100, description="Risk score as percentage")
    risk_level: Literal["Low", "Moderate", "High"] = Field(..., description="Low = below the screening threshold")
    screen_positive: bool = Field(..., description="True if risk_score >= threshold (recommend a medical check-up)")
    threshold: float = Field(..., description="Screening threshold chosen for high sensitivity")
    mode: Literal["basic", "clinical"]
    shap_values: dict = Field(..., description="SHAP contribution of every input, in probability units")
    top_factors: List[RiskFactor] = Field(..., description="Top 5 inputs by absolute SHAP value")
    base_value: float = Field(..., description="Average predicted risk over the background sample")
    model_version: str


class HealthCheckResponse(BaseModel):
    status: str
    models_loaded: dict
