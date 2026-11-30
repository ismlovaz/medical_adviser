# Smart Medical Advisor: static web demo

**Live:** https://okkotsu13-smart-medical-advisor.static.hf.space (Hugging Face static Space `okkotsu13/smart-medical-advisor`)

The trained models run entirely in the browser, with no Python server. That's why this version can be hosted for free on any static host (Hugging Face static Spaces, Netlify, GitHub Pages).

| File | Purpose |
|---|---|
| `models/basic.json`, `models/clinical.json` | Trained models exported by `ml-service/src/export_web.py`. Contains the preprocessing constants, XGBoost trees, CatBoost oblivious trees, the stacking LR, the calibrator, the threshold, the 100-patient SHAP background and the test metrics. |
| `engine.js` | Reproduces the Python pipeline and computes exact SHAP values (per-tree subset tables, ~0.3–0.5 s). |
| `shap-worker.js` | Runs the SHAP computation in a Web Worker, so the sliders stay smooth. |
| `index.html` | Built from `ml-service/demo/index.html` by `build_page.py`. |
| `verify.mjs` | Checks the JS engine against Python on 120 patients and 24 explanations (max difference ~1e-7). |

## Update after retraining

```bash
cd ml-service && python -m src.train_pipeline && python -m src.export_web
cd ../web-demo && node verify.mjs && python build_page.py
hf upload okkotsu13/smart-medical-advisor . . --repo-type space --include "index.html" --include "engine.js" --include "shap-worker.js" --include "models/basic.json" --include "models/clinical.json"
```

Local preview: `python -m http.server 8090`, then open http://localhost:8090.
