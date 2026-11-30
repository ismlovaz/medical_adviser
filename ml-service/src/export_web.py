"""
Export the trained models to JSON for the static, in-browser demo (web-demo/).

Run from ml-service/ after training:   python -m src.export_web

For each mode it writes web-demo/models/<mode>.json with everything the JavaScript
engine (web-demo/engine.js) needs to reproduce the served model exactly:
  preprocessing constants, XGBoost trees, CatBoost oblivious trees, the stacking
  logistic regression, the calibrator, the screening threshold, the 100-patient
  SHAP background, and the held-out test metrics.
It also writes web-demo/models/<mode>_check.json: random patients with the Python
probabilities and SHAP values, used by web-demo/verify.mjs to prove the JS engine
gives the same numbers.
"""
import json
import os
import tempfile

import joblib
import numpy as np
import pandas as pd

from .explainability import RiskExplainer
from .preprocessing import CLINICAL_NOMINAL, CLINICAL_NUMERIC

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_DIR = os.path.join(os.path.dirname(BASE_DIR), "web-demo", "models")


def export_xgb(model, feature_names):
    booster = model.get_booster()
    cfg = json.loads(booster.save_config())
    bs = cfg["learner"]["learner_model_param"]["base_score"].strip("[]")
    base_prob = float(bs)
    trees = []
    index = {name: i for i, name in enumerate(feature_names)}
    for dump in booster.get_dump(dump_format="json"):
        root = json.loads(dump)
        nodes = {}

        def walk(n):
            nodes[n["nodeid"]] = n
            for c in n.get("children", []):
                walk(c)

        walk(root)
        size = max(nodes) + 1
        feat = [-1] * size; thr = [0.0] * size; yes = [0] * size; no = [0] * size; miss = [0] * size; leaf = [0.0] * size
        for nid, n in nodes.items():
            if "leaf" in n:
                leaf[nid] = float(n["leaf"])
            else:
                f = n["split"]
                feat[nid] = index[f] if f in index else int(f.lstrip("f"))
                thr[nid] = float(n["split_condition"]); yes[nid] = n["yes"]; no[nid] = n["no"]; miss[nid] = n["missing"]
        trees.append({"f": feat, "t": thr, "y": yes, "n": no, "m": miss, "l": leaf})
    return {"base_margin": float(np.log(base_prob / (1 - base_prob))), "trees": trees}


def export_catboost(model):
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "cb.json")
        model.save_model(p, format="json")
        cb = json.load(open(p))
    floats = cb["features_info"]["float_features"]
    flat = {ff["feature_index"]: ff["flat_feature_index"] for ff in floats}
    trees = []
    for t in cb["oblivious_trees"]:
        trees.append({"f": [flat[s["float_feature_index"]] for s in t["splits"]], "b": [float(s["border"]) for s in t["splits"]], "v": [float(v) for v in t["leaf_values"]]})
    scale, bias = cb["scale_and_bias"]
    return {"scale": float(scale), "bias": float(bias[0] if isinstance(bias, list) else bias), "trees": trees}


def export_mode(mode):
    art = joblib.load(os.path.join(BASE_DIR, "models", f"{mode}_model_v2.joblib"))
    cm = art["model"]
    pipe = cm.estimator_
    prep, stack = pipe.named_steps["prep"], pipe.named_steps["clf"]
    xgb_m, cat_m = stack.estimators_
    if mode == "basic":
        feature_names = list(prep.transform(art["background"].iloc[:1]).columns)
        prep_json = {"type": "basic", "features": feature_names}
    else:
        ct = prep.named_steps["columns"]
        feature_names = list(ct.get_feature_names_out())
        imp = ct.named_transformers_["num"].named_steps["impute"].statistics_
        cats = ct.named_transformers_["cat"].categories_
        prep_json = {"type": "clinical", "features": feature_names, "numeric": CLINICAL_NUMERIC, "impute": [float(v) for v in imp],
                     "nominal": CLINICAL_NOMINAL, "categories": [[float(c) for c in cc] for cc in cats]}
    cal = cm.calibrator_
    calib = None if cal is None else {"type": "isotonic", "x": [float(v) for v in cal.X_thresholds_], "y": [float(v) for v in cal.y_thresholds_]}
    explainer = RiskExplainer(cm, art["background"])
    out = {
        "mode": mode, "version": art["version"], "input_columns": art["input_columns"], "prep": prep_json,
        "xgb": export_xgb(xgb_m, feature_names), "cat": export_catboost(cat_m),
        "stack": {"coef": [float(c) for c in stack.final_estimator_.coef_[0]], "intercept": float(stack.final_estimator_.intercept_[0])},
        "calibrator": calib, "threshold": art["threshold"], "calibration": art["calibration"],
        "background": art["background"][art["input_columns"]].astype(float).values.tolist(), "base_value": explainer.base_value,
        "metrics": art["metrics"], "trained_at": art["trained_at"],
    }
    os.makedirs(OUT_DIR, exist_ok=True)
    json.dump(out, open(os.path.join(OUT_DIR, f"{mode}.json"), "w"), separators=(",", ":"))

    # verification vectors: perturbed background rows + a few edge cases
    rng = np.random.default_rng(0)
    bg = art["background"][art["input_columns"]].astype(float)
    rows = bg.sample(60, random_state=1, replace=True).reset_index(drop=True)
    if mode == "basic":
        rows["age"] = rng.integers(18, 91, len(rows)); rows["ap_hi"] = rng.integers(95, 200, len(rows))
        rows["ap_lo"] = np.minimum(rows["ap_hi"] - 10, rng.integers(55, 130, len(rows))); rows["weight"] = rng.integers(45, 150, len(rows))
    else:
        rows["Age"] = rng.integers(18, 91, len(rows)); rows.loc[::4, "Cholesterol"] = 0.0
        rows["Oldpeak"] = np.round(rng.uniform(-1, 6, len(rows)), 1); rows["MaxHR"] = rng.integers(60, 203, len(rows))
    probs = cm.predict_proba(rows)[:, 1]
    shap_rows = rows.iloc[:12]
    shap_vals = explainer.shap_matrix(shap_rows)
    json.dump({"rows": rows.values.tolist(), "prob": probs.tolist(), "shap_rows": shap_rows.values.tolist(), "shap": shap_vals.tolist(), "base_value": explainer.base_value},
              open(os.path.join(OUT_DIR, f"{mode}_check.json"), "w"))
    size = os.path.getsize(os.path.join(OUT_DIR, f"{mode}.json")) / 1e6
    print(f"{mode}: {len(out['xgb']['trees'])} xgb trees, {len(out['cat']['trees'])} catboost trees, {size:.2f} MB")


if __name__ == "__main__":
    for m in ("basic", "clinical"):
        export_mode(m)
