// Background thread for the exact SHAP computation (~0.3-0.5 s), so the page stays smooth.
// Only the newest request is computed; older ones that are still queued are skipped.
import { makeEngine } from "./engine.js";

const ready = Promise.all(["basic", "clinical"].map((m) =>
  fetch(`models/${m}.json`).then((r) => r.json()).then((j) => [m, makeEngine(j)]))).then(Object.fromEntries);

let pending = null, busy = false;
self.onmessage = (e) => {
  pending = e.data;
  if (!busy) { busy = true; setTimeout(run, 0); }
};
async function run() {
  const E = await ready;
  while (pending) {
    const { id, mode, raw } = pending;
    pending = null;
    const r = E[mode].explain(raw);
    self.postMessage({ id, mode, phi: r.phi, base: r.base, value: r.value });
    await new Promise((res) => setTimeout(res, 0));      // let newer requests arrive
  }
  busy = false;
}
