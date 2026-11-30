// Checks that the JavaScript engine reproduces the Python model.
// node verify.mjs   (after: cd ml-service && python -m src.export_web)
import { readFileSync } from "node:fs";
import { makeEngine } from "./engine.js";

const here = new URL(".", import.meta.url);
let ok = true;
for (const mode of ["basic", "clinical"]) {
  const M = JSON.parse(readFileSync(new URL(`models/${mode}.json`, here)));
  const C = JSON.parse(readFileSync(new URL(`models/${mode}_check.json`, here)));
  const E = makeEngine(M);
  let maxP = 0;
  C.rows.forEach((r, i) => { maxP = Math.max(maxP, Math.abs(E.predict(r) - C.prob[i])); });
  let maxS = 0, maxAdd = 0;
  const t0 = performance.now();
  C.shap_rows.forEach((r, i) => {
    const { phi, base } = E.explain(r);
    phi.forEach((p, j) => { maxS = Math.max(maxS, Math.abs(p - C.shap[i][j])); });
    maxAdd = Math.max(maxAdd, Math.abs(base + phi.reduce((a, b) => a + b, 0) - E.predict(r)));
  });
  const ms = (performance.now() - t0) / C.shap_rows.length;
  const pass = maxP < 1e-5 && maxS < 1e-4 && maxAdd < 1e-9;
  ok = ok && pass;
  console.log(`${mode}: ${C.rows.length} patients, max |prob diff| ${maxP.toExponential(2)}; ` +
    `${C.shap_rows.length} SHAP explanations, max |SHAP diff vs Python| ${maxS.toExponential(2)}, additivity error ${maxAdd.toExponential(1)}; ` +
    `${ms.toFixed(0)} ms per explanation (${E.stats.xgbGroups}+${E.stats.catGroups} tree groups) -> ${pass ? "PASS" : "FAIL"}`);
}
process.exit(ok ? 0 : 1);
