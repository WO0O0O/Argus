// Test helper (node): reads {fn, args} or {rule: {...}} as JSON on stdin and prints the result of the pure functions in app/static/replay.js.
const C = require("../../app/static/replay.js");
let raw = "";
process.stdin.on("data", (d) => (raw += d));
process.stdin.on("end", () => {
  const q = JSON.parse(raw);
  if (q.rule) {
    const r = q.rule, calls = { channels: [], rsi: [], ema: [] };
    const ctx = {
      channelsAt: (t) => { calls.channels.push(t); return r.channels; },
      rsiAt: (t) => { calls.rsi.push(t); return r.rsi; },
      emaSide: (t) => { calls.ema.push(t); return r.ema; },
    };
    const out = C.runRule(r.bars, r.step, ctx, r.p, r.prof);
    out.calls = calls;
    console.log(JSON.stringify(out));
  } else console.log(JSON.stringify(C[q.fn].apply(null, q.args)));
});
