"""API tests. Run from ml-service/ after training:  python -m pytest -q"""
import pytest
from fastapi.testclient import TestClient

from src.main import app

BASIC = {"age": 65, "gender": 2, "height": 165, "weight": 100, "ap_hi": 160, "ap_lo": 100,
         "cholesterol": 3, "gluc": 3, "smoke": True, "alco": True, "active": False}
HEALTHY_BASIC = {"age": 30, "gender": 1, "height": 168, "weight": 60, "ap_hi": 110, "ap_lo": 70,
                 "cholesterol": 1, "gluc": 1, "smoke": False, "alco": False, "active": True}
CLINICAL = {"age": 55, "sex": "M", "chest_pain_type": "ASY", "resting_bp": 140, "cholesterol": 289,
            "fasting_bs": False, "resting_ecg": "Normal", "max_hr": 122, "exercise_angina": True,
            "oldpeak": 1.5, "st_slope": "Flat"}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        health = c.get("/health").json()
        if not all(health["models_loaded"].values()):
            pytest.skip("models not trained - run `python -m src.train_pipeline` first")
        yield c


def _check_response(r):
    assert r.status_code == 200, r.text
    body = r.json()
    assert 0 <= body["risk_score"] <= 1
    assert body["risk_level"] in {"Low", "Moderate", "High"}
    assert body["screen_positive"] == (body["risk_score"] >= body["threshold"])
    assert len(body["top_factors"]) == 5
    # SHAP additivity: baseline + contributions = served probability (rounding tolerance)
    assert abs(body["base_value"] + sum(body["shap_values"].values()) - body["risk_score"]) < 0.01
    return body


def test_health_and_model_info(client):
    info = client.get("/model-info").json()
    assert set(info) == {"basic", "clinical"}
    assert info["basic"]["metrics"]["screening"]["roc_auc"] > 0.75
    assert info["clinical"]["metrics"]["screening"]["roc_auc"] > 0.85


def test_basic_high_vs_low_risk(client):
    high = _check_response(client.post("/predict/basic", json=BASIC))
    low = _check_response(client.post("/predict/basic", json=HEALTHY_BASIC))
    assert high["risk_score"] > low["risk_score"]
    assert high["screen_positive"] and not low["screen_positive"]


def test_clinical_with_and_without_cholesterol(client):
    measured = _check_response(client.post("/predict/clinical", json=CLINICAL))
    missing = _check_response(client.post("/predict/clinical", json={**CLINICAL, "cholesterol": None}))
    zero = _check_response(client.post("/predict/clinical", json={**CLINICAL, "cholesterol": 0}))
    assert missing["risk_score"] == pytest.approx(zero["risk_score"])   # 0 and null both mean "not measured"
    assert measured["mode"] == "clinical"


def test_validation_errors(client):
    # the old frontend bug: sending the 1-3 cholesterol category as mg/dl
    assert client.post("/predict/clinical", json={**CLINICAL, "cholesterol": 2}).status_code == 422
    assert client.post("/predict/basic", json={**BASIC, "ap_lo": 170}).status_code == 422   # diastolic >= systolic
