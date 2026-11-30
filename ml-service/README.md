# Smart Medical Advisor: ML service

FastAPI service with two calibrated cardiovascular-risk models and exact SHAP explanations.

| Mode | Data | Model | Test ROC-AUC | Test recall (screening threshold) |
|---|---|---|---|---|
| Basic | Kaggle cardio_train (70,000, cleaned to 68,584) | Stacking XGBoost + CatBoost → LR, isotonic calibration | 0.801 | 0.825 @ 0.36 |
| Clinical | heart.csv (918) | Stacking XGBoost + CatBoost → LR | 0.937 | 0.908 @ 0.52 |

## Run

```bash
pip install -r requirements-dev.txt
python -m src.train_pipeline          # trains models/basic_model_v2.joblib and clinical_model_v2.joblib
python -m pytest -q tests             # API tests
python -m uvicorn src.main:app --port 8000
```

- `http://localhost:8000/` opens the interactive demo page. It needs no database or login.
  - URL shortcuts: `#basic/1` … `#basic/3` and `#clinical/1` … `#clinical/3` load the example patients.
- `POST /predict/basic` and `POST /predict/clinical` return the risk, risk level, screening decision and SHAP values.
- `GET /model-info` returns the thresholds and held-out test metrics.
- `GET /health` is the health check.

## Files

- `src/preprocessing.py`: data cleaning and feature engineering. It is shared by training and the API, so both see identical features.
- `src/model.py`: the stacking ensemble, the `CalibratedModel` wrapper (calibration on out-of-fold predictions) and the recall-targeted threshold.
- `src/explainability.py`: exact SHAP over the whole served model, in probability units (risk = average + Σ SHAP).
- `src/train_pipeline.py`: the production training script. It reads the tuned settings from `reports/best_params.json`.
- `notebooks/model_experiments.ipynb`: every experiment:
  - baselines, tuning, feature selection and PCA
  - SMOTE, calibration and threshold
  - the final test and SHAP

  It writes `reports/results.json`, `reports/best_params.json` and `reports/figures/`.
- `demo/index.html`: the live demo page.
