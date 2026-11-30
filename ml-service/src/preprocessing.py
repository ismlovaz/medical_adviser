"""
Data loading, cleaning and feature engineering for the Smart Medical Advisor models.

Both the training pipeline and the FastAPI service import this module, so the
features the model sees at inference time are built by exactly the same code as
during training (no train/serve skew).

Model input format (one row per patient, numeric, column names fixed):
  Basic    : BASIC_INPUT     (11 raw columns of the Kaggle cardio_train dataset, age in years)
  Clinical : CLINICAL_INPUT  (11 raw columns of heart.csv, categoricals ordinal-coded with the
             maps below; Cholesterol may be 0 / NaN = "not measured")
All derived features are computed *inside* the sklearn Pipeline.
"""
import os
from typing import Tuple

import numpy as np
import pandas as pd
from sklearn.compose import ColumnTransformer
from sklearn.impute import SimpleImputer
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import FunctionTransformer, OneHotEncoder, StandardScaler

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")

# =============================================================================
# BASIC MODE (Kaggle Cardiovascular Disease dataset, 70,000 rows)
# =============================================================================
BASIC_INPUT = ["age", "gender", "height", "weight", "ap_hi", "ap_lo",
               "cholesterol", "gluc", "smoke", "alco", "active"]
BASIC_ENGINEERED = ["bmi", "pulse_pressure", "mean_arterial_pressure"]
BASIC_TARGET = "cardio"

# Physiologically plausible ranges. Rows outside them are data-entry errors
# (e.g. ap_hi = 16020, ap_lo = -70, height = 55 cm) and are removed before training.
BASIC_VALID_RANGES = {
    "height": (120, 220),
    "weight": (30, 200),
    "ap_hi": (80, 250),
    "ap_lo": (40, 160),
}


def load_cardio(path: str = None) -> pd.DataFrame:
    path = path or os.path.join(DATA_DIR, "cardio_train.csv")
    return pd.read_csv(path, sep=";")


def clean_cardio(df: pd.DataFrame, verbose: bool = True) -> Tuple[pd.DataFrame, dict]:
    """Convert age to years, drop duplicates and physiologically impossible rows."""
    df = df.copy()
    report = {"rows_raw": len(df)}
    df = df.drop(columns=["id"], errors="ignore")
    df["age"] = df["age"] / 365.25                       # dataset stores age in days

    n = len(df)
    df = df.drop_duplicates()
    report["duplicates_removed"] = n - len(df)

    mask = pd.Series(True, index=df.index)
    for col, (lo, hi) in BASIC_VALID_RANGES.items():
        mask &= df[col].between(lo, hi)
    mask &= df["ap_lo"] < df["ap_hi"]                    # diastolic must be below systolic
    report["implausible_removed"] = int((~mask).sum())
    df = df[mask].reset_index(drop=True)
    report["rows_clean"] = len(df)
    if verbose:
        print(f"cardio: {report['rows_raw']} rows -> removed {report['duplicates_removed']} duplicates "
              f"and {report['implausible_removed']} implausible rows -> {report['rows_clean']} rows")
    return df, report


def add_basic_features(X) -> pd.DataFrame:
    """BMI, pulse pressure and mean arterial pressure from the raw inputs."""
    X = pd.DataFrame(X, columns=BASIC_INPUT).astype(float)
    X["bmi"] = X["weight"] / (X["height"] / 100.0) ** 2
    X["pulse_pressure"] = X["ap_hi"] - X["ap_lo"]
    X["mean_arterial_pressure"] = X["ap_lo"] + X["pulse_pressure"] / 3.0
    return X


def as_basic_frame(X) -> pd.DataFrame:
    """Raw inputs only (used for the 'no engineered features' experiment)."""
    return pd.DataFrame(X, columns=BASIC_INPUT).astype(float)


def basic_feature_names(engineered: bool = True) -> list:
    return BASIC_INPUT + (BASIC_ENGINEERED if engineered else [])


def make_basic_preprocessor(engineered: bool = True, scale: bool = False) -> Pipeline:
    steps = []
    if engineered:
        steps.append(("features", FunctionTransformer(add_basic_features, validate=False)))
    else:
        steps.append(("features", FunctionTransformer(as_basic_frame, validate=False)))
    if scale:
        steps.append(("scale", StandardScaler()))
    return Pipeline(steps)


def split_basic(df: pd.DataFrame):
    return df[BASIC_INPUT].copy(), df[BASIC_TARGET].values


# =============================================================================
# CLINICAL MODE (Heart Failure Prediction dataset, 918 rows)
# =============================================================================
CLINICAL_INPUT = ["Age", "Sex", "ChestPainType", "RestingBP", "Cholesterol", "FastingBS",
                  "RestingECG", "MaxHR", "ExerciseAngina", "Oldpeak", "ST_Slope"]
CLINICAL_TARGET = "HeartDisease"

# Ordinal codes used by both training and the API.
SEX_MAP = {"F": 0, "M": 1}
CHEST_PAIN_MAP = {"TA": 0, "ATA": 1, "NAP": 2, "ASY": 3}
ECG_MAP = {"Normal": 0, "ST": 1, "LVH": 2}
ANGINA_MAP = {"N": 0, "Y": 1}
SLOPE_MAP = {"Up": 0, "Flat": 1, "Down": 2}

CLINICAL_NOMINAL = ["ChestPainType", "RestingECG", "ST_Slope"]          # one-hot encoded
CLINICAL_NUMERIC = ["Age", "Sex", "RestingBP", "Cholesterol", "FastingBS", "MaxHR",
                    "ExerciseAngina", "Oldpeak", "Cholesterol_missing"]


def load_heart(path: str = None) -> pd.DataFrame:
    path = path or os.path.join(DATA_DIR, "heart.csv")
    return pd.read_csv(path)


def encode_heart(df: pd.DataFrame) -> pd.DataFrame:
    """Ordinal-code the text categoricals of heart.csv (same codes as the API)."""
    df = df.copy()
    df["Sex"] = df["Sex"].map(SEX_MAP)
    df["ChestPainType"] = df["ChestPainType"].map(CHEST_PAIN_MAP)
    df["RestingECG"] = df["RestingECG"].map(ECG_MAP)
    df["ExerciseAngina"] = df["ExerciseAngina"].map(ANGINA_MAP)
    df["ST_Slope"] = df["ST_Slope"].map(SLOPE_MAP)
    return df


def split_clinical(df: pd.DataFrame):
    df = encode_heart(df)
    return df[CLINICAL_INPUT].astype(float).copy(), df[CLINICAL_TARGET].values


def mark_missing_clinical(X) -> pd.DataFrame:
    """Cholesterol = 0 and RestingBP = 0 mean "not measured" in heart.csv.

    172 of 918 patients (19 %) have Cholesterol = 0, and most of them have heart
    disease, so the fact that it is missing is itself informative. We keep that
    signal in a `Cholesterol_missing` flag and let the imputer (fitted on the
    training split only) fill the value itself.
    """
    X = pd.DataFrame(X, columns=CLINICAL_INPUT).astype(float)
    chol_missing = X["Cholesterol"].isna() | (X["Cholesterol"] <= 0)
    X["Cholesterol_missing"] = chol_missing.astype(float)
    X.loc[chol_missing, "Cholesterol"] = np.nan
    X.loc[X["RestingBP"] <= 0, "RestingBP"] = np.nan
    return X


def make_clinical_preprocessor(one_hot: bool = True, scale: bool = False) -> Pipeline:
    num_steps = [("impute", SimpleImputer(strategy="median"))]
    if scale:
        num_steps.append(("scale", StandardScaler()))
    if one_hot:
        cat = OneHotEncoder(handle_unknown="ignore", sparse_output=False)
        ct = ColumnTransformer([("num", Pipeline(num_steps), CLINICAL_NUMERIC),
                                ("cat", cat, CLINICAL_NOMINAL)], verbose_feature_names_out=False)
    else:
        ct = ColumnTransformer([("num", Pipeline(num_steps), CLINICAL_NUMERIC),
                                ("cat", "passthrough", CLINICAL_NOMINAL)], verbose_feature_names_out=False)
    return Pipeline([("missing", FunctionTransformer(mark_missing_clinical, validate=False)),
                     ("columns", ct)])
