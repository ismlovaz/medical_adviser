# What changed: ML polish for the final project (branch `ml-polish`)

**Summary.** The ML part was rebuilt around one leak-free pipeline. We ran every experiment promised in the proposal, fixed six real bugs, made the probabilities calibrated and the explanations exact, and added a live demo:
- **Live demo:** https://okkotsu13-smart-medical-advisor.static.hf.space
- **All experiments:** `ml-service/notebooks/model_experiments.ipynb`

## 1. Results (held-out 15% test set, used once)

| | Proposal (prototype) | Now |
|---|---|---|
| Clinical ROC-AUC | 0.938 | **0.937** (95% CI 0.890–0.973) |
| Clinical accuracy / recall | 0.87 / 0.84 | **0.899 / 0.908** |
| Basic ROC-AUC | 0.798 | **0.801** |
| Basic recall | 0.69 | **0.825** (threshold 0.36) |
| Probabilities | not checked | calibrated (Brier: Basic 0.181, Clinical 0.091) |

The Basic AUC is capped near 0.80 by its 11 coarse inputs; every model we tried lands there.

## 2. Bugs found and fixed

1. **Clinical predictions used wrong inputs.** `analyzer.ts` sent `cholesterolLevel` (the 1–3 category) as cholesterol in mg/dl, and `fasting_bs` was always false (`glucoseLevel > 120` with values 1–3). The form also asked for `majorVessels` and `thalassemia`, which come from the UCI Cleveland dataset, not heart.csv.
   **Fix:** the form now asks for serum cholesterol in mg/dl (optional) and fasting blood sugar. The API rejects 1–3 values sent as mg/dl.
2. **In Docker, the ML service never ran.** Compose ran `uvicorn main:app` (it should be `src.main:app`), mounted the source over `/app`, and no model was ever trained. The app therefore silently fell back to Gemini guessing the risk.
   **Fix:** the models are trained during the image build, the entry point is correct, and the frontend waits for the ML health check.
3. **Train/serve skew.** `Cholesterol = 0` (172 patients, i.e. "not measured") was median-imputed using the whole dataset, which is a leak. The API then sent the raw 0 to the model.
   **Fix:** one shared sklearn Pipeline with a `Cholesterol_missing` flag and imputation fitted on the training fold only. 88% of those patients are sick, so the flag carries real signal.
4. **SHAP didn't match the risk shown to users.** TreeExplainer explained only the XGBoost base model, in log-odds, and the results page never displayed the factors.
   **Fix:** exact SHAP of the whole calibrated model in probability units (see 3.6), plus a "What drives your risk" chart on the results page.
5. **The risk level came from the LLM.** Gemini chose Low/Moderate/High.
   **Fix:** the level now comes from the model's validated threshold. Gemini only writes the text.
6. **Crash on current scikit-learn.** `CalibratedClassifierCV(cv="prefit")` was removed in scikit-learn 1.6+.
   **Fix:** a new `CalibratedModel` wrapper, and all versions are pinned.

## 3. ML pipeline changes (`ml-service/src/`)

### 3.1 Preprocessing (`preprocessing.py`, new; shared by training and the API)
- **Basic:**
  - Age is converted from days to years.
  - 24 duplicates and 1,392 physiologically impossible rows are removed: BP from −150 to 16,020, height 55 cm, diastolic ≥ systolic. 68,584 rows remain.
  - Three engineered features: BMI, pulse pressure and mean arterial pressure.
- **Clinical:**
  - The `Cholesterol_missing` flag, plus median imputation inside the pipeline.
  - One-hot encoding of ChestPainType, RestingECG and ST_Slope.

### 3.2 Model (`model.py`, new)
- The same architecture as before: stacking of XGBoost + CatBoost → logistic regression. Hyperparameters are tuned (randomized search), with stronger regularisation.
- **SMOTE was removed.** It gave no AUC gain: 0.9349 without vs 0.9344 with.

### 3.3 Calibration
- `CalibratedModel` builds 5-fold out-of-fold predictions, fits a calibrator on them, then refits the model on the full development set.
- The method is chosen by cross-validated Brier score:
  - Basic uses **isotonic** calibration.
  - Clinical uses **none**, because the stacking LR is already calibrated.

### 3.4 Screening threshold
The threshold is chosen on out-of-fold data, never the test set: the highest threshold that still gives ≥ 80% recall (Basic) or ≥ 90% (Clinical). That gives **0.36 and 0.52**. This is what fixed Basic recall (0.69 → 0.825).

### 3.5 Experiments (`notebooks/model_experiments.ipynb`, executed; outputs in `reports/`)

| Experiment | Result |
|---|---|
| Baselines: LR, KNN, SVM, DT, RF, XGB, CatBoost, Stacking | Basic: all ≈ 0.79–0.80. Clinical: the top 5 are within ±0.03 CV noise |
| Hyperparameter tuning | Clinical stacking 0.924 → 0.935 CV AUC. Basic unchanged (data ceiling) |
| Feature selection (SelectKBest) and PCA | Never helps: −0.016 to −0.019 AUC. PCA also hurts trees |
| SMOTE | No gain, so removed |
| Calibration | Isotonic for Basic, none for Clinical |

### 3.6 Explainability (`explainability.py`)
- SHAP `ExactExplainer` over the **full served model** (stacking + calibration), with a 100-patient background. It enumerates all 2¹¹ coalitions, so the values are exact and deterministic and take about 0.1 s per patient.
- The values add up to the risk the user sees: `risk = average risk + Σ SHAP`. Each value is in percentage points.

### 3.7 Training (`train_pipeline.py`, rewritten)
- Reads the tuned settings from `reports/best_params.json`.
- Saves `models/{basic,clinical}_model_v2.joblib`, containing the model, threshold, metrics and SHAP background.

## 4. API changes (`main.py`, `schemas.py`)

**Response:** `/predict/*` now also returns:
- `risk_level`
- `screen_positive`
- `threshold`
- richer `top_factors`: `label`, `value`, `impact_pct_points`

**New endpoints:**
- `GET /model-info`: versions, thresholds and test metrics
- `GET /`: the interactive demo page

**Clinical input:** `cholesterol` is now optional; `null` or `0` means "not measured".

**Tests:** `tests/test_api.py`, 4 tests, all passing. They cover SHAP additivity, missing cholesterol and input validation.

## 5. Frontend (small, targeted)

- **Clinical step 3:** "Angiography" (vessels, thalassemia) is replaced by "Blood tests" (`cholesterolMgDl`, `fastingBS`), with English and Korean labels.
- **`analyzer.ts`:** sends the correct clinical fields and uses the ML `risk_level`.
- **`submit-screening.ts`:** saves `restingBP`, `cholesterolMgDl`, `fastingBS` and `topFactors`, which already exist in the Prisma schema.
- **Results page:** a new SHAP factor chart.
- `tsc --noEmit` passes. The full app has not been run end to end yet; that needs Postgres and `GEMINI_API_KEY`.

## 6. Demo and deployment

- **Offline demo:** `ml-service/demo/index.html`, served at `http://localhost:8000/`. It has sliders, example patients (`#basic/3` = "Mr. Lee") and an age-range warning.
- **Online demo:** `web-demo/`. The models are exported to JSON (`src/export_web.py`) and run in the browser with exact SHAP in a Web Worker. `verify.mjs` checks it against Python (max difference ≈ 1e-7). Free Hugging Face Docker Spaces now need PRO, which is why the online version runs in the browser.

## 7. How to run

```bash
cd ml-service
pip install -r requirements-dev.txt
python -m src.train_pipeline        # ~2 min, writes models/
python -m pytest -q tests
python -m uvicorn src.main:app --port 8000   # API + demo at http://localhost:8000
docker compose up --build           # full app (needs frontend/.env with GEMINI_API_KEY)
```
