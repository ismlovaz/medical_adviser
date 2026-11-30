// Smart Medical Advisor - in-browser inference engine.
// Reproduces the Python pipeline exported by ml-service/src/export_web.py:
//   preprocessing -> XGBoost + CatBoost -> stacking logistic regression -> calibration
// and computes exact (interventional) SHAP values over the 100-patient background,
// exactly like shap.ExactExplainer with an Independent masker on the server.
// Works in the browser, in Web Workers and in Node (verify.mjs).

const sigmoid = (z) => 1 / (1 + Math.exp(-z));
const f32 = Math.fround;

export function makeEngine(M) {
  const P = M.prep;
  const nIn = M.input_columns.length;
  const nF = P.features.length;
  const feat = new Float64Array(nF);

  // ---- preprocessing: raw input row (input_columns order) -> model features
  let prep;
  if (P.type === "basic") {
    prep = (r) => {
      for (let i = 0; i < nIn; i++) feat[i] = r[i];
      const h = r[2] / 100, pp = r[4] - r[5];          // height, ap_hi - ap_lo
      feat[nIn] = r[3] / (h * h);                       // bmi
      feat[nIn + 1] = pp;                               // pulse pressure
      feat[nIn + 2] = r[5] + pp / 3;                    // mean arterial pressure
      return feat;
    };
  } else {
    // input: Age, Sex, ChestPainType, RestingBP, Cholesterol, FastingBS, RestingECG, MaxHR, ExerciseAngina, Oldpeak, ST_Slope
    const col = Object.fromEntries(M.input_columns.map((c, i) => [c, i]));
    const numSrc = P.numeric.map((c) => (c === "Cholesterol_missing" ? -1 : col[c]));
    const nomSrc = P.nominal.map((c) => col[c]);
    const nNum = P.numeric.length;
    prep = (r) => {
      const chol = r[col.Cholesterol];
      const cholMissing = !(chol > 0);                  // NaN or <= 0 means "not measured"
      for (let j = 0; j < nNum; j++) {
        let v;
        if (numSrc[j] === -1) v = cholMissing ? 1 : 0;
        else {
          v = r[numSrc[j]];
          if (P.numeric[j] === "Cholesterol" && cholMissing) v = NaN;
          if (P.numeric[j] === "RestingBP" && !(v > 0)) v = NaN;
          if (Number.isNaN(v)) v = P.impute[j];
        }
        feat[j] = v;
      }
      let k = nNum;
      for (let g = 0; g < nomSrc.length; g++) {
        const v = r[nomSrc[g]], cats = P.categories[g];
        for (let c = 0; c < cats.length; c++) feat[k++] = v === cats[c] ? 1 : 0;
      }
      return feat;
    };
  }

  // ---- XGBoost (float32 comparisons, like the C++ predictor)
  const xt = M.xgb.trees.map((t) => ({ f: Int32Array.from(t.f), t: Float32Array.from(t.t), y: Int32Array.from(t.y), n: Int32Array.from(t.n), m: Int32Array.from(t.m), l: Float64Array.from(t.l) }));
  const xBase = M.xgb.base_margin;
  function xgbProb(x) {
    let s = 0;
    for (let k = 0; k < xt.length; k++) {
      const T = xt[k];
      let node = 0;
      while (T.f[node] !== -1) {
        const v = x[T.f[node]];
        node = Number.isNaN(v) ? T.m[node] : (f32(v) < T.t[node] ? T.y[node] : T.n[node]);
      }
      s += T.l[node];
    }
    return sigmoid(xBase + s);
  }

  // ---- CatBoost oblivious trees: bit j of the leaf index = (x[f_j] > border_j)
  const ct = M.cat.trees.map((t) => ({ f: Int32Array.from(t.f), b: Float32Array.from(t.b), v: Float64Array.from(t.v) }));
  const cScale = M.cat.scale, cBias = M.cat.bias;
  function catProb(x) {
    let s = 0;
    for (let k = 0; k < ct.length; k++) {
      const T = ct[k];
      let idx = 0;
      for (let j = 0; j < T.f.length; j++) if (f32(x[T.f[j]]) > T.b[j]) idx |= 1 << j;
      s += T.v[idx];
    }
    return sigmoid(cScale * s + cBias);
  }

  // ---- stacking + calibration
  const [c0, c1] = M.stack.coef, c2 = M.stack.intercept;
  const cal = M.calibrator;
  function calibrate(p) {
    if (!cal) return p;
    const X = cal.x, Y = cal.y, n = X.length;
    if (p <= X[0]) return Y[0];
    if (p >= X[n - 1]) return Y[n - 1];
    let lo = 0, hi = n - 1;                              // binary search, then linear interpolation (np.interp)
    while (hi - lo > 1) { const mid = (lo + hi) >> 1; if (X[mid] <= p) lo = mid; else hi = mid; }
    const t = (p - X[lo]) / (X[hi] - X[lo]);
    return Math.min(1, Math.max(0, Y[lo] + t * (Y[hi] - Y[lo])));
  }
  function predict(raw) {
    const x = prep(raw);
    return calibrate(sigmoid(c0 * xgbProb(x) + c1 * catProb(x) + c2));
  }

  // ---- exact SHAP
  const bg = M.background, B = bg.length;
  const row = new Float64Array(nIn);
  // value of every coalition mask in [m0, m1): mean prediction with features in the mask taken from x
  function coalitionValues(x, m0, m1) {
    const out = new Float64Array(m1 - m0);
    for (let m = m0; m < m1; m++) {
      let s = 0;
      for (let b = 0; b < B; b++) {
        const g = bg[b];
        for (let i = 0; i < nIn; i++) row[i] = (m >> i) & 1 ? x[i] : g[i];
        s += predict(row);
      }
      out[m - m0] = s / B;
    }
    return out;
  }
  // ---- fast exact SHAP (same numbers, ~50x faster).
  // Each tree reads only a few raw inputs (its dependency mask D). For a background
  // row b, the tree output under coalition m therefore depends only on (m & D), so we
  // tabulate it over the subsets of D once and add it to all 2^n coalitions.
  // Trees with the same D are grouped. The non-linear part (sigmoids, stacking,
  // calibration) is applied per (coalition, background row) at the end, as before.
  const featDeps = new Int32Array(nF);
  if (P.type === "basic") {
    for (let i = 0; i < nIn; i++) featDeps[i] = 1 << i;
    featDeps[nIn] = (1 << 2) | (1 << 3);                // bmi <- height, weight
    featDeps[nIn + 1] = (1 << 4) | (1 << 5);            // pulse pressure <- ap_hi, ap_lo
    featDeps[nIn + 2] = (1 << 4) | (1 << 5);            // mean arterial pressure <- ap_hi, ap_lo
  } else {
    const col = Object.fromEntries(M.input_columns.map((c, i) => [c, i]));
    let k = 0;
    for (const c of P.numeric) featDeps[k++] = 1 << (c === "Cholesterol_missing" ? col.Cholesterol : col[c]);
    P.nominal.forEach((c, g) => { for (let j = 0; j < P.categories[g].length; j++) featDeps[k++] = 1 << col[c]; });
  }
  function groupTrees(trees, featsOf) {
    const groups = new Map();
    trees.forEach((T, idx) => {
      let D = 0;
      for (const f of featsOf(T)) D |= featDeps[f];
      if (!groups.has(D)) groups.set(D, []);
      groups.get(D).push(idx);
    });
    return [...groups.entries()].map(([D, idx]) => {
      const subs = [];                                   // all submasks of D
      for (let s = D; ; s = (s - 1) & D) { subs.push(s); if (s === 0) break; }
      return { D, idx, subs };
    });
  }
  const xGroups = groupTrees(xt, (T) => Array.from(T.f).filter((f) => f >= 0));
  const cGroups = groupTrees(ct, (T) => Array.from(T.f));
  function xgbTree(T, x) {
    let node = 0;
    while (T.f[node] !== -1) { const v = x[T.f[node]]; node = Number.isNaN(v) ? T.m[node] : (f32(v) < T.t[node] ? T.y[node] : T.n[node]); }
    return T.l[node];
  }
  function catTree(T, x) {
    let idx = 0;
    for (let j = 0; j < T.f.length; j++) if (f32(x[T.f[j]]) > T.b[j]) idx |= 1 << j;
    return T.v[idx];
  }
  const NM = 1 << nIn;
  const table = new Float64Array(NM);
  function fastCoalitionValues(x) {
    const v = new Float64Array(NM);
    const accX = new Float64Array(NM), accC = new Float64Array(NM);
    for (let b = 0; b < B; b++) {
      const g = bg[b];
      accX.fill(0); accC.fill(0);
      for (const [groups, trees, evalTree, acc] of [[xGroups, xt, xgbTree, accX], [cGroups, ct, catTree, accC]]) {
        for (const G of groups) {
          for (const s of G.subs) {                      // tree outputs for every subset of D
            for (let i = 0; i < nIn; i++) row[i] = (s >> i) & 1 ? x[i] : g[i];
            const fx = prep(row);
            let sum = 0;
            for (const k of G.idx) sum += evalTree(trees[k], fx);
            table[s] = sum;
          }
          const D = G.D;
          for (let m = 0; m < NM; m++) acc[m] += table[m & D];
        }
      }
      for (let m = 0; m < NM; m++) {
        const p = sigmoid(c0 * sigmoid(xBase + accX[m]) + c1 * sigmoid(cScale * accC[m] + cBias) + c2);
        v[m] += calibrate(p);
      }
    }
    for (let m = 0; m < NM; m++) v[m] /= B;
    return v;
  }
  function explain(x) {
    const v = fastCoalitionValues(x);
    return shapleyFromValues(v, nIn);
  }
  const stats = { xgbGroups: xGroups.length, catGroups: cGroups.length,
    tableEvalsPerRow: xGroups.reduce((a, G) => a + G.subs.length * G.idx.length, 0) + cGroups.reduce((a, G) => a + G.subs.length * G.idx.length, 0) };
  return { predict, coalitionValues, fastCoalitionValues, explain, nInputs: nIn, background: bg, meta: M, stats };
}

// Shapley values from all 2^n coalition values (v[mask])
export function shapleyFromValues(v, n) {
  const fact = [1];
  for (let i = 1; i <= n; i++) fact[i] = fact[i - 1] * i;
  const w = new Float64Array(n);
  for (let s = 0; s < n; s++) w[s] = (fact[s] * fact[n - s - 1]) / fact[n];
  const phi = new Float64Array(n);
  const total = 1 << n;
  for (let m = 0; m < total; m++) {
    let size = 0;
    for (let t = m; t; t &= t - 1) size++;
    for (let i = 0; i < n; i++) if (!((m >> i) & 1)) phi[i] += w[size] * (v[m | (1 << i)] - v[m]);
  }
  return { phi: Array.from(phi), base: v[0], value: v[total - 1] };
}
