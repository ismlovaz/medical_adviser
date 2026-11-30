"""Build web-demo/index.html (static, runs the model in the browser) from ml-service/demo/index.html.

python web-demo/build_page.py
The server demo and the static demo share the same page; only the data source differs:
- predictions: engine.js in the browser instead of POST /predict/<mode>
- explanations: exact SHAP in a Web Worker (shap-worker.js)
- model info: models/<mode>.json instead of GET /model-info
"""
import os

HERE = os.path.dirname(os.path.abspath(__file__))
SRC = os.path.join(os.path.dirname(HERE), "ml-service", "demo", "index.html")
OUT = os.path.join(HERE, "index.html")
s = open(SRC, encoding="utf-8").read()


def rep(a, b):
    global s
    assert a in s, a[:80]
    s = s.replace(a, b)


# 1. prediction: in-browser engine + SHAP worker
rep('''async function predict() {
  const my = ++seq;
  try {
    const r = await fetch(`/predict/${mode}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(state[mode]) });
    const body = await r.json();
    if (my !== seq) return;
    if (!r.ok) { document.getElementById("error").textContent = JSON.stringify(body.detail); return; }
    document.getElementById("error").textContent = "";
    show(body);
  } catch (e) { document.getElementById("error").textContent = "Cannot reach the API: " + e; }
}''', '''// ---- in-browser model (same numbers as the Python API; see verify.mjs) ----
let engines = null, worker = null;
const SEX = { F: 0, M: 1 }, CP = { TA: 0, ATA: 1, NAP: 2, ASY: 3 }, ECG = { Normal: 0, ST: 1, LVH: 2 }, SLOPE = { Up: 0, Flat: 1, Down: 2 };
function toRaw(m, s) {          // same order and coding as schemas.py to_frame()
  if (m === "basic") return [s.age, s.gender, s.height, s.weight, s.ap_hi, s.ap_lo, s.cholesterol, s.gluc, +s.smoke, +s.alco, +s.active];
  return [s.age, SEX[s.sex], CP[s.chest_pain_type], s.resting_bp, s.cholesterol ? s.cholesterol : 0, +s.fasting_bs, ECG[s.resting_ecg], s.max_hr, +s.exercise_angina, s.oldpeak, SLOPE[s.st_slope]];
}
function riskLevel(p, t) { const hi = Math.max(0.65, t + 0.15); return p < t ? "Low" : (p >= hi ? "High" : "Moderate"); }
function validate(m, s) {
  if (m === "basic" && s.ap_lo >= s.ap_hi) return "Diastolic pressure must be lower than systolic";
  return "";
}
async function predict() {
  const my = ++seq;
  if (!engines) return;
  const err = validate(mode, state[mode]);
  document.getElementById("error").textContent = err;
  if (err) return;
  const E = engines[mode], M = E.meta, raw = toRaw(mode, state[mode]);
  const p = E.predict(raw);
  show({ risk_score: p, risk_percentage: Math.round(p * 1000) / 10, risk_level: riskLevel(p, M.threshold), screen_positive: p >= M.threshold,
         threshold: M.threshold, base_value: M.base_value, shap_values: null, top_factors: [] });
  document.getElementById("bars").style.opacity = 0.45;
  worker.postMessage({ id: my, mode, raw });
}
function onShap(e) {
  const d = e.data;
  if (d.id !== seq || d.mode !== mode) return;
  const E = engines[mode], M = E.meta, p = d.value;
  const shap = Object.fromEntries(M.input_columns.map((c, i) => [c, d.phi[i]]));
  const top = Object.entries(shap).sort((a, b) => Math.abs(b[1]) - Math.abs(a[1])).slice(0, 5)
    .map(([k, v]) => ({ feature: k, label: LABELS[k] || k, impact: v, impact_pct_points: Math.round(v * 1000) / 10 }));
  show({ risk_score: p, risk_percentage: Math.round(p * 1000) / 10, risk_level: riskLevel(p, M.threshold), screen_positive: p >= M.threshold,
         threshold: M.threshold, base_value: d.base, shap_values: shap, top_factors: top });
  document.getElementById("bars").style.opacity = 1;
}''')

# 2. show(): the risk part renders at once, the explanation part when SHAP arrives
rep('''  const top = b.top_factors[0];
  document.getElementById("equation").innerHTML =''', '''  if (!b.shap_values) { document.getElementById("equation").innerHTML = "Computing the explanation…"; return; }
  const top = b.top_factors[0];
  document.getElementById("equation").innerHTML =''')

# 3. model info and start-up: load the exported models instead of calling the API
rep('''fetch("/model-info").then(r => r.json()).then(j => { modelInfo = j; renderMetrics(); });''',
    '''Promise.all([import("./engine.js"), fetch("models/basic.json").then(r => r.json()), fetch("models/clinical.json").then(r => r.json())])
  .then(([lib, b, c]) => {
    engines = { basic: lib.makeEngine(b), clinical: lib.makeEngine(c) };
    modelInfo = Object.fromEntries([["basic", b], ["clinical", c]].map(([k, j]) => [k, { version: j.version, threshold: j.threshold, calibration: j.calibration, metrics: j.metrics }]));
    worker = new Worker("shap-worker.js", { type: "module" });
    worker.onmessage = onShap;
    renderMetrics(); predict();
  })
  .catch(e => { document.getElementById("error").textContent = "Could not load the model: " + e; });''')

# 4. wording
rep('''<footer>Educational project - a screening aid, not a medical diagnosis.</footer>''',
    '''<footer>Educational project - a screening aid, not a medical diagnosis. The model runs entirely in your browser: no data leaves your device.</footer>''')
open(OUT, "w", encoding="utf-8").write(s)
print("wrote", OUT)
