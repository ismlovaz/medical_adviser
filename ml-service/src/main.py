"""
Smart Medical Advisor - ML Microservice
FastAPI application serving two calibrated cardiovascular risk models with SHAP explanations.
"""
import logging
import os
from contextlib import asynccontextmanager
from typing import Any, Dict

import joblib
import pandas as pd
from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse

from .explainability import RiskExplainer
from .model import risk_level
from .schemas import (BasicScreeningRequest, ClinicalScreeningRequest, HealthCheckResponse,
                      PredictionResponse)

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS_DIR = os.path.join(BASE_DIR, "models")
DEMO_PAGE = os.path.join(BASE_DIR, "demo", "index.html")
MODEL_FILES = {"basic": "basic_model_v2.joblib", "clinical": "clinical_model_v2.joblib"}

artifacts: Dict[str, Dict[str, Any]] = {}
explainers: Dict[str, RiskExplainer] = {}


def load_models() -> None:
    for mode, filename in MODEL_FILES.items():
        path = os.path.join(MODELS_DIR, filename)
        if not os.path.exists(path):
            logger.warning("%s model not found at %s - run `python -m src.train_pipeline`", mode, path)
            continue
        art = joblib.load(path)
        artifacts[mode] = art
        explainers[mode] = RiskExplainer(art["model"], art["background"])
        logger.info("%s model loaded: %s (threshold %.2f)", mode, art["version"], art["threshold"])


@asynccontextmanager
async def lifespan(app: FastAPI):
    load_models()
    yield
    artifacts.clear()
    explainers.clear()


app = FastAPI(
    title="Smart Medical Advisor - ML API",
    description="Cardiovascular risk prediction: calibrated XGBoost + CatBoost stacking with SHAP explanations",
    version="2.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=os.getenv("CORS_ORIGINS", "http://localhost:3000,http://127.0.0.1:3000").split(","),
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/", include_in_schema=False)
async def demo_page():
    """Interactive demo page (no database / login needed): http://localhost:8000/"""
    return FileResponse(DEMO_PAGE)


@app.get("/health", response_model=HealthCheckResponse)
async def health_check():
    return HealthCheckResponse(status="healthy", models_loaded={m: m in artifacts for m in MODEL_FILES})


@app.get("/model-info")
async def model_info():
    """Versions, thresholds and held-out test metrics of the loaded models."""
    return {
        mode: {k: art[k] for k in ("version", "threshold", "calibration", "target_recall", "metrics", "trained_at")}
        for mode, art in artifacts.items()
    }


def _predict(mode: str, x: pd.DataFrame) -> PredictionResponse:
    if mode not in artifacts:
        raise HTTPException(status_code=503, detail=f"{mode} model not loaded")
    art = artifacts[mode]
    prob = float(art["model"].predict_proba(x)[0, 1])
    explanation = explainers[mode].explain(x)
    return PredictionResponse(
        risk_score=prob,
        risk_percentage=round(prob * 100, 1),
        risk_level=risk_level(prob, art["threshold"]),
        screen_positive=prob >= art["threshold"],
        threshold=art["threshold"],
        mode=mode,
        model_version=art["version"],
        **explanation,
    )


@app.post("/predict/basic", response_model=PredictionResponse)
def predict_basic(request: BasicScreeningRequest):
    """Basic lifestyle screening (Kaggle cardio_train model)."""
    try:
        return _predict("basic", request.to_frame())
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Basic prediction error")
        raise HTTPException(status_code=500, detail=f"Prediction failed: {e}")


@app.post("/predict/clinical", response_model=PredictionResponse)
def predict_clinical(request: ClinicalScreeningRequest):
    """Clinical screening (heart.csv model)."""
    try:
        return _predict("clinical", request.to_frame())
    except HTTPException:
        raise
    except Exception as e:
        logger.exception("Clinical prediction error")
        raise HTTPException(status_code=500, detail=f"Prediction failed: {e}")


if __name__ == "__main__":
    import uvicorn
    uvicorn.run("src.main:app", host="0.0.0.0", port=8000)
