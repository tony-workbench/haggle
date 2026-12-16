#!/usr/bin/env node
// Checks the page self-check in site/assets/app.js (?measure=1) without a real browser.
// jsdom has no layout, so this gives elements and lines of text made-up sizes and then expects the self-check to:
//   - report cut-off text for a normal box whose text is wider than the box,
//   - leave out a heading hidden on purpose for screen readers (.sr-only, clip 0 and 1 x 1),
//   - leave out a file input hidden the same way (opacity 0),
//   - report the smallest drawn text size (11 px here),
//   - report text wider than the window,
//   - report "null" printed as text, but not the word inside a sentence,
//   - report a positioned label drawn over a box it does not belong to (round 2: recall photo),
//     but not a label in a rail beside the boxes,
//   - report text drawn over other text,
//   - report an input whose value is wider than the box (round 2: compare page),
//   - report text squeezed to a word or two per line (round 2: compare page), but not a normal paragraph,
//   - report a short table cell (a plan name or a price) broken over two lines (round 5: help page "$29 per / month"),
//     but not a short cell on one line or a long cell that wraps as usual,
//   - report a date split across two lines (round 2: Return By),
//   - leave out text scrolled out of view inside a box with its own scroll bar,
//   - report a table that sticks out of its panel,
//   - report where the ?focus=<id> part sits, with a picture start that does not cut a line of text,
//   - leave out everything inside a closed <details> but its summary (round 3: Chrome gives that content a place
//     on the page, so labels, text, inputs, dates and tables in closed sections looked like faults), while
//     the same overlap in an open <details> and the closed section's own summary are still found, and a
//     program value printed inside a closed section is still found as broken text,
//   - leave out text made fully transparent and a link parked off the page (the skip link),
//   - report a scroll the page started by itself while loading, but not one after a click (round 3: 2 px strip).
// Run by tests/mac_dry_run.py. Needs jsdom (NODE_PATH). Exit 0 when every expectation holds.
"use strict";
const fs = require("fs");
const path = require("path");
const { JSDOM, VirtualConsole } = require("jsdom");

const repo = path.resolve(__dirname, "..");
const appJs = fs.readFileSync(path.join(repo, process.env.MEASURE_APP_JS || "site/assets/app.js"), "utf8");
const css = fs.readFileSync(path.join(repo, "site/assets/app.css"), "utf8");
const filler = "This paragraph is ordinary page text that is long enough for the self-check to count it as a real page. ".repeat(3);
const html = `<!doctype html><html lang="en"><head><style>${css}</style></head><body><main>
<h1>Checker test</h1>
<h2 id="srh" class="sr-only">Household details that are only read aloud</h2>
<label class="option">Choose a file <input id="file" class="sr-file" type="file"></label>
<div id="cut" style="overflow: hidden; white-space: nowrap; width: 50px">A long line that does not fit in its box</div>
<p id="wide" style="width: 2000px">A line wider than the window</p>
<span id="tiny" style="font-size: 11px">small print</span>
<p>${filler}</p>
<div id="nb"><strong>Why it is blocked</strong>null</div>
<p id="sentence">The clause is null and void if the form is not signed.</p>
<div class="imgbox" id="imgbox"><div class="box" id="b1" style="border: 2px solid #000"></div><div class="box" id="b2" style="border: 2px solid #000"><span id="l2" style="position: absolute">Model</span></div></div>
<ol id="rail" style="position: relative"><li id="r1" style="position: absolute; border: 2px solid #000">Product</li></ol>
<p id="t1">First line of text</p><p id="t2">Second line of text</p>
<input id="in1" value="Used coffee machine for the office"><input id="in2" value="ok">
<table><tr><td id="why">Seller asks for a renewal that you said is not acceptable here</td></tr></table>
<p id="para">${"A normal paragraph that reads as usual across the width of its column. ".repeat(4)}</p>
<div id="sb" style="overflow: auto; max-height: 50px"><p id="hid">Text scrolled out of view in its box</p></div><p id="below">Text under the scroll box</p>
<span id="dl" class="code">Delivered 2026-12-01</span>
<section class="panel" id="pn"><table id="tb"><tr><td>wide table</td></tr></table></section>
<p id="above">The line just above the result</p>
<div id="part">The result</div>
<details id="cd"><summary id="cds">Evidence (3)</summary>
  <div class="imgbox"><div id="cb" style="border: 2px solid #000"></div><span id="cl" style="position: absolute">Lot</span></div>
  <p id="ct1">Hidden first line</p><p id="ct2">Hidden second line</p>
  <input id="cin" value="A value much longer than its collapsed box">
  <table><tr><td id="csq">Words in a closed section measured as a narrow column</td></tr></table>
  <span id="ctok">Order 2026-11-30</span>
  <section class="panel" id="cpn"><table id="ctb"><tr><td>closed table</td></tr></table></section>
  <span id="cundef">undefined</span>
</details>
<p id="near">Text beside the summary</p>
<details open id="od"><summary id="ods">Open section</summary><p id="ot1">Open first line</p><p id="ot2">Open second line</p></details>
<p id="op" style="opacity: 0">Transparent text</p><p id="opx">Text under the transparent text</p>
<table><tr><td id="pr">$29 per month</td><td id="prok">$0</td><td id="lng">${"One long cell that wraps over lines as usual. ".repeat(2).trim()}</td></tr></table>
<a id="skip" class="skip" href="#main" style="position: absolute">Skip to content</a><div id="offb" style="border: 2px solid #000"></div>
</main></body></html>`;

// made-up layout: [left, top, width, height]; anything else gets a row of its own near the top
const GEOM = {
  srh: [0, 0, 1, 1], file: [0, 0, 1, 1], cut: [0, null, 50, 20], wide: [0, null, 2000, 20],
  b1: [0, 3400, 150, 22], b2: [0, 3428, 150, 22], l2: [0, 3412, 60, 16], r1: [400, 3400, 80, 18],
  in1: [0, null, 150, 38], in2: [0, null, 150, 38],
  sb: [0, 3800, 400, 50], pn: [0, 3500, 400, 100], tb: [0, 3510, 600, 40],
  part: [0, 5000, 600, 300],
  cb: [0, 6100, 150, 22], cl: [0, 6100, 60, 16], cin: [0, null, 100, 38], cpn: [0, 6200, 400, 100], ctb: [0, 6210, 600, 40],
  skip: [-999, 0, 80, 20], offb: [-999, 0, 100, 30],
};
const R = (left, top, width, height) => ({ left, top, width, height, right: left + width, bottom: top + height, x: left, y: top });
// lines of text, by the id of the element that holds the text
const LINES = {
  t1: () => [R(0, 3100, 200, 20)],
  t2: () => [R(50, 3105, 200, 20)],
  why: () => [0, 1, 2, 3, 4, 5].map((i) => R(0, 3200 + 20 * i, 60, 20)),
  para: () => [0, 1, 2].map((i) => R(0, 3700 + 20 * i, 500, 20)),
  dl: (s) => s > 0 ? [R(300, 3360, 40, 20), R(0, 3380, 50, 20)] : [R(0, 3360, 340, 20), R(0, 3380, 50, 20)],
  hid: () => [R(0, 3810, 300, 20), R(0, 3900, 300, 20)],
  below: () => [R(0, 3902, 300, 20)],
  above: () => [R(0, 4985, 300, 20)],
  part: () => [R(0, 5000, 300, 20)],
  cds: () => [R(0, 6000, 200, 20)], near: () => [R(20, 6004, 200, 20)],
  ct1: () => [R(0, 6050, 200, 20)], ct2: () => [R(30, 6052, 200, 20)],
  csq: () => [0, 1, 2, 3, 4].map((i) => R(0, 6300 + 20 * i, 50, 20)),
  ctok: () => [R(300, 6400, 40, 20), R(0, 6420, 50, 20)],
  ot1: () => [R(0, 6500, 200, 20)], ot2: () => [R(30, 6503, 200, 20)],
  op: () => [R(0, 6600, 200, 20)], opx: () => [R(10, 6602, 200, 20)],
  skip: () => [R(-999, 0, 80, 20)],
  pr: () => [R(0, 7000, 60, 20), R(0, 7020, 40, 20)],
  prok: () => [R(200, 7000, 20, 20)],
  lng: () => [0, 1, 2].map((i) => R(400, 7000 + 20 * i, 300, 20)),
};
const SCROLL = { cut: 300, srh: 300, in1: 300, cin: 400 };

const vc = new VirtualConsole();
const errors = [];
vc.on("jsdomError", (e) => errors.push(String(e && e.message || e)));
const dom = new JSDOM(html, {
  url: "http://127.0.0.1:9/test/?measure=1&focus=part", runScripts: "outside-only", pretendToBeVisual: true, virtualConsole: vc,
  beforeParse(win) {
    let order = 0;
    const tops = new WeakMap();
    win.Element.prototype.getBoundingClientRect = function () {
      if (!tops.has(this)) tops.set(this, 40 * order++);
      const g = GEOM[this.id] || [0, null, 100, 20];
      return R(g[0], g[1] === null ? tops.get(this) : g[1], g[2], g[3]);
    };
    win.Range.prototype.getClientRects = function () {
      const n = this.startContainer, p = n.nodeType === 3 ? n.parentElement : n;
      const f = p && LINES[p.id];
      return f ? f(this.startOffset, this.endOffset) : [];
    };
    Object.defineProperty(win.Element.prototype, "scrollWidth", { get() { return SCROLL[this.id] || (GEOM[this.id] || [0, 0, 100])[2]; } });
    Object.defineProperty(win.Element.prototype, "clientWidth", { get() { return (GEOM[this.id] || [0, 0, 100])[2]; } });
    Object.defineProperty(win, "innerWidth", { value: 1440 });
    Object.defineProperty(win, "innerHeight", { value: 900 });
    win.fetch = () => Promise.reject(new Error("no network in this test"));
    if (!win.Element.prototype.scrollIntoView) win.Element.prototype.scrollIntoView = function () {};   // jsdom has none
  },
});
dom.window.eval(appJs);
dom.window.dispatchEvent(new dom.window.Event("load"));
// a scroll the page starts by itself, then one after a click (only the first is a fault)
dom.window.document.getElementById("t1").scrollIntoView();
dom.window.document.dispatchEvent(new dom.window.Event("pointerdown"));
dom.window.document.getElementById("t2").scrollIntoView();

const started = Date.now();
(function wait() {
  const pre = dom.window.document.getElementById("dk-measure");
  if (!pre) {
    if (Date.now() - started > 20000) { console.log("FAIL the self-check wrote no report"); process.exit(1); }
    return setTimeout(wait, 50);
  }
  const m = JSON.parse(pre.textContent);
  const j = (k) => (m[k] || []).join(" | ");
  const cut = j("cut_text"), wide = j("wider_than_window"), over = j("overlap");
  const f = m.focus || {};
  const checks = [
    ["cut-off text found in a normal box", /#cut:/.test(cut)],
    ["sr-only heading left out of cut-off text", !/#srh/.test(cut) && !/read aloud/.test(cut)],
    ["sr-only heading and hidden file input left out of the wide check", !/#srh|#file/.test(wide)],
    ["text wider than the window found", /#wide/.test(wide)],
    ["smallest drawn text size reported as 11 px", m.min_text_px === 11],
    ["null printed as text found", (m.bad_text || []).includes("null")],
    ["null inside a sentence not counted", (m.bad_text || []).filter((x) => x === "null").length === 1 && !/void/.test(JSON.stringify(m.bad_text))],
    ["label drawn over another box found", /#l2 "Model" over #b1/.test(over)],
    ["label in a rail beside the boxes not counted", !/#r1/.test(over)],
    ["text drawn over other text found", /#t1 .* over #t2/.test(over)],
    ["value wider than its input found", /#in1: Used coffee/.test(j("input_cut")) && !/#in2/.test(j("input_cut"))],
    ["text squeezed to a word or two per line found", /#why: 6 lines for 12 words/.test(j("squeezed"))],
    ["text scrolled out of its box not counted as overlap", !/#hid/.test(over) && !/#below/.test(over)],
    ["normal paragraph not counted as squeezed", !/#para/.test(j("squeezed"))],
    ["short table cell broken over two lines found", /#pr: short cell on 2 lines: "\$29 per month"/.test(j("squeezed"))],
    ["short cell on one line and long cell that wraps not counted", !/#prok|#lng/.test(j("squeezed"))],
    ["date split across two lines found", /#dl: 2026-12-01/.test(j("split_tokens"))],
    ["table sticking out of its panel found", /#tb in #pn/.test(j("outside_panel"))],
    ["focus part found with its place", f.id === "part" && f.shown && f.top === 5000 && f.height === 300],
    ["picture start keeps off the line above the part", typeof f.safe_top === "number" && f.safe_top <= 4981 &&
      (f.bands || []).some((b) => b[0] === 4985)],
    ["closed section: label over a box not counted", !/#cl/.test(over)],
    ["closed section: text over text not counted", !/#ct1|#ct2/.test(over)],
    ["closed section: summary still counted", /#cds .* over #near|#near .* over #cds/.test(over)],
    ["closed section: input, squeezed text, split date and table not counted",
      !/#cin/.test(j("input_cut")) && !/#csq/.test(j("squeezed")) && !/#ctok|2026-11-30/.test(j("split_tokens")) && !/#ctb|#cpn/.test(j("outside_panel"))],
    ["closed section: a printed program value still found", (m.bad_text || []).includes("undefined")],
    ["open section: text over text still found", /#ot1 .* over #ot2/.test(over)],
    ["transparent text not counted", !/#op\b/.test(over)],
    ["link parked off the page not counted", !/#skip/.test(over)],
    ["scroll started by the page while loading found, scroll after a click not", /#t1 scrollIntoView/.test(j("scrolled_on_load")) && !/#t2/.test(j("scrolled_on_load"))],
    ["no script error", errors.length === 0 && m.js_errors.length === 0],
  ];
  let bad = 0;
  for (const [name, ok] of checks) { console.log((ok ? "PASS " : "FAIL ") + name); bad += ok ? 0 : 1; }
  if (bad) console.log("report: " + JSON.stringify({ cut_text: m.cut_text, wider_than_window: m.wider_than_window, min_text_px: m.min_text_px,
    bad_text: m.bad_text, overlap: m.overlap, input_cut: m.input_cut, squeezed: m.squeezed, split_tokens: m.split_tokens,
    outside_panel: m.outside_panel, scrolled_on_load: m.scrolled_on_load, focus: Object.assign({}, f, { bands: (f.bands || []).slice(0, 10) }), errors }));
  process.exit(bad ? 1 : 0);
})();
