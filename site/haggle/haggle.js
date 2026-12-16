/* Haggle page: need / seller quote / verifiable deal terms. Uses the shared kit (window.DK). */
(function () {
  "use strict";
  const { el, api, money, drafts, evidenceList, missingList, envelopeFooter, showError, session } = DK;
  const SANDBOX = "Sandbox, no real money";
  const TONE = { blocked: "bad", paused: "off", within_budget: "ok", needs_input: "warn", rejected: "bad", negotiating: "info",
    asked_terms: "info", approved_advice: "ok", approved_sandbox: "ok", charged_sandbox: "ok", not_charged: "warn", refused: "bad",
    duplicate: "info", stopped: "off", stopped_by_buyer: "off", delivered: "info", accepted: "ok", tracking: "warn", dispute: "bad", refunded: "info",
    verified: "ok", failed: "bad", charged: "ok", reserved: "info", ok: "ok" };
  const LABEL = { blocked: "Blocked", paused: "Paused: cannot check yet", within_budget: "Within budget", needs_input: "Needs your input",
    rejected: "Rejected", negotiating: "Counter-offer recorded", asked_terms: "Terms requested", approved_advice: "Approved (advice only)",
    approved_sandbox: "Approved (sandbox)", charged_sandbox: "Charged once (sandbox)", not_charged: "Not charged", refused: "Refused",
    duplicate: "Duplicate request, no second charge", stopped: "Stopped by you", delivered: "Delivered", accepted: "Accepted",
    tracking: "Tracking", dispute: "Dispute", refunded: "Refunded", stopped_by_buyer: "Stopped by you before the charge",
    verified: "Check passed", failed: "Check failed", charged: "Charged once (sandbox)", reserved: "Budget held" };

  function hb(status, label) {
    return el("span", { class: "badge " + (TONE[status] || "info"), role: "status" }, label || LABEL[status] || status);
  }

  DK.header("haggle");
  DK.footer();

  const form = document.getElementById("haggle-form");
  const out = document.getElementById("out");
  const hist = document.getElementById("history");
  const dlg = document.getElementById("budget-dialog");
  drafts.bind("haggle", form);
  let sampleQuote = null;      // the full fictional sample, edited fields are laid over it
  let samplePO = null;
  let last = null;              // last evaluation result

  // Amount text to minor units, reading both "1,234.50" and "1.234,50" (and "45,00"), like the server.
  // null when the text is ambiguous or unreadable (the server then decides).
  function cents(v) {
    const m = String(v || "").replace(/[^0-9.,]/g, "");
    if (!/[0-9]/.test(m)) return null;
    const lastDot = m.lastIndexOf("."), lastComma = m.lastIndexOf(",");
    let dec = null;
    if (lastDot >= 0 && lastComma >= 0) dec = lastDot > lastComma ? "." : ",";
    else if (lastDot >= 0 || lastComma >= 0) {
      const sep = lastDot >= 0 ? "." : ",", esc = sep === "." ? "\\." : ",";
      if (new RegExp("^[0-9]*" + esc + "[0-9]{1,2}$").test(m)) dec = sep;
      else if (!new RegExp("^[0-9]{1,3}(" + esc + "[0-9]{3})+$").test(m)) return null;
    }
    let whole = m, frac = "";
    if (dec) { const i = m.lastIndexOf(dec); whole = m.slice(0, i); frac = m.slice(i + 1); }
    if (frac.length > 2 || /[.,]/.test(frac)) return null;
    if (/[.,]/.test(whole) && !/^[0-9]{1,3}([.,][0-9]{3})+$/.test(whole)) return null;
    whole = whole.replace(/[.,]/g, "");
    return parseInt(whole || "0", 10) * 100 + parseInt((frac + "00").slice(0, 2), 10);
  }
  const budgetKey = (po) => "dk.haggle.budget." + (po || "default");

  function f(name) { return form.elements[name].value.trim(); }
  function setf(name, v) { if (form.elements[name]) form.elements[name].value = v === undefined || v === null ? "" : v; }

  function buildPO() {
    const must = [];
    if (f("must_version")) must.push({ field: "product_version", op: "eq", value: f("must_version") });
    const cond = f("must_condition").split(",").map((s) => s.trim()).filter(Boolean);
    if (cond.length) must.push({ field: "condition", op: "in", value: cond });
    const prefs = f("pref_color") ? [{ field: "color", op: "eq", value: f("pref_color") }] : [];
    return Object.assign({}, samplePO || {}, {
      po_id: f("po_id") || undefined, title: f("title"), currency: f("currency"), quantity: parseInt(f("quantity") || "1", 10),
      budget: f("budget"), must_haves: must, preferences: prefs, renewal_acceptable: f("renewal") === "yes",
      max_rounds: parseInt(f("max_rounds") || "0", 10), authority: { mode: f("mode"), may_counter: true },
      acceptance: Object.assign({}, (samplePO || {}).acceptance || {}, { method: f("acceptance") }),
    });
  }

  function buildQuote() {
    const base = sampleQuote ? JSON.parse(JSON.stringify(sampleQuote)) : {};
    const tid = f("thread_id") || base.thread_id || "Q-" + Date.now().toString(36);
    base.quote_id = base.quote_id || tid; base.thread_id = tid;
    base.version = parseInt(f("version") || "1", 10);
    base.currency = f("currency");
    if (f("valid_until")) base.valid_until = f("valid_until"); else delete base.valid_until;
    base.seller = Object.assign({}, base.seller || {}, { seller_id: f("seller_id") || (base.seller || {}).seller_id || "seller-unknown",
      display_name: f("seller_name") || (base.seller || {}).display_name || "Unknown seller" });
    base.item = Object.assign({}, base.item || {}, { title: f("title"), product_version: f("product_version") || (base.item || {}).product_version,
      quantity: parseInt(f("quantity") || "1", 10) });
    base.text = form.elements.quote_text.value;
    return base;
  }

  function fill(po, q) {
    samplePO = JSON.parse(JSON.stringify(po)); sampleQuote = JSON.parse(JSON.stringify(q));
    setf("po_id", po.po_id); setf("title", po.title); setf("currency", po.currency); setf("quantity", po.quantity);
    setf("budget", po.budget); setf("max_rounds", po.max_rounds);
    const mv = (po.must_haves || []).find((m) => m.field === "product_version");
    const mc = (po.must_haves || []).find((m) => m.field === "condition");
    setf("must_version", mv ? mv.value : ""); setf("must_condition", mc ? [].concat(mc.value).join(", ") : "");
    const pc = (po.preferences || []).find((m) => m.field === "color");
    setf("pref_color", pc ? pc.value : ""); setf("renewal", po.renewal_acceptable ? "yes" : "no");
    setf("acceptance", (po.acceptance || {}).method || "inspection_on_delivery"); setf("mode", (po.authority || {}).mode || "advice_only");
    setf("seller_name", q.seller.display_name); setf("seller_id", q.seller.seller_id); setf("product_version", q.item.product_version);
    setf("valid_until", (q.valid_until || "").slice(0, 10)); setf("thread_id", q.thread_id); setf("version", q.version);
    form.elements.quote_text.value = q.text;
    if (localStorage.getItem(budgetKey(po.po_id)) === null) localStorage.setItem(budgetKey(po.po_id), String(cents(po.budget)));
    form.dispatchEvent(new Event("input"));
  }

  async function samples() { return api("POST", "/haggle/samples", {}, "get_samples"); }

  async function loadSample(v) {
    try {
      const s = await samples();
      const p = (v === 1 ? s.over_budget_33 : v === 2 ? s.counter_29 : s.renewal_removed).payload;
      fill(p.purchase_order, p.quote);
      await evaluate();
    } catch (e) { showError(out, e); }
  }

  function askBudget(oldC, newC, cur) {
    return new Promise((resolve) => {
      const fmt = (c) => (cur === "USD" ? "$" : "") + (c / 100).toFixed(2) + (cur === "USD" ? "" : " " + cur);
      document.getElementById("bd-text").textContent = "Your budget was " + fmt(oldC) + ". Change it to " + fmt(newC) + "?";
      dlg.returnValue = "";
      dlg.addEventListener("close", () => resolve(dlg.returnValue === "confirm"), { once: true });
      dlg.showModal();
      document.getElementById("bd-yes").focus();
    });
  }

  async function evaluate(ev) {
    if (ev) ev.preventDefault();
    const po = buildPO();
    const body = { purchase_order: po, quote: buildQuote() };
    const key = budgetKey(po.po_id);
    const oldC = localStorage.getItem(key) === null ? null : parseInt(localStorage.getItem(key), 10);
    const newC = cents(po.budget);
    if (oldC !== null && newC !== null && newC !== oldC) {
      const ok = await askBudget(oldC, newC, po.currency);
      if (!ok) { setf("budget", (po.currency === "USD" ? "$" : "") + (oldC / 100).toFixed(2)); return; }
      body.buyer_confirmation = { confirmed: true, new_budget: po.budget };
    }
    out.replaceChildren(el("p", { class: "muted" }, "Checking..."));
    try {
      const r = await api("POST", "/quotes/evaluate", body, "evaluate_quote");
      if (newC !== null) localStorage.setItem(key, String(newC));
      render(r);
      history(r);
      history_replace(r.result_id);
    } catch (e) { showError(out, e); }
  }

  function history_replace(id) {
    const u = new URL(location.href); u.searchParams.set("result", id); u.searchParams.delete("from");
    history_state(u);
  }
  function history_state(u) { try { window.history.replaceState(null, "", u.toString()); } catch (e) { /* ignore */ } }

  function reasonList(title, rows, tone) {
    if (!rows || !rows.length) return null;
    return el("div", { class: "notice " + tone }, el("strong", {}, title),
      el("ul", { class: "reasons" }, rows.map((x) => el("li", {}, x.detail + (x.ask ? " — " + x.ask : "")))));
  }

  // append only what is there: Element.append(null) would print the word "null"
  function add(parent, ...kids) { for (const k of kids) if (k !== null && k !== undefined && k !== false) parent.append(k); }

  function linesTable(r) {
    const d = r.data;
    // Two columns, so the narrow result panel never squeezes them (round 6: "Required service fee" and the quote
    // broke over two lines in a three-column table). Where a line came from sits under its name, in small type.
    const where = (e) => e.quote ? el("span", { class: "src small muted" }, "“" + e.quote + "”",
      e.text_range ? el("span", { class: "nowrap" }, " · characters " + e.text_range.join("-")) : null) : null;
    const rows = d.lines.map((ln) => {
      const e = r.evidence[ln.evidence_index] || {};
      return el("tr", {},
        el("td", {}, el("span", { class: "nowrap" }, ln.label), ln.required ? null : el("span", { class: "tag" }, "optional"),
          ln.corrected ? el("span", { class: "tag" }, "corrected by you") : null,
          ln.counted_in_total ? null : el("span", { class: "tag" }, "not counted"), where(e)),
        el("td", { class: "num" }, ln.amount ? ln.amount.display : ""));
    });
    const note = (t) => t ? el("span", { class: "src small muted" }, t) : null;
    rows.push(el("tr", { class: "total" }, el("td", {}, el("span", { class: "nowrap" }, "All-in total"), note(({ stated_total: "the total the quote states", sum_of_parts: "the sum of the counted lines" })[d.total_basis] || d.total_basis)), el("td", { class: "num" }, d.total ? d.total.display : "unknown")));
    rows.push(el("tr", {}, el("td", {}, el("span", { class: "nowrap" }, "Your budget"), note("set by you")), el("td", { class: "num" }, d.budget ? d.budget.display : "")));
    if (d.over_by) rows.push(el("tr", {}, el("td", {}, el("span", { class: "nowrap" }, "Over by")), el("td", { class: "num" }, d.over_by.display)));
    else if (d.remaining_budget) rows.push(el("tr", {}, el("td", {}, el("span", { class: "nowrap" }, "Left in budget")), el("td", { class: "num" }, d.remaining_budget.display)));
    return el("div", { class: "table-scroll", role: "region", "aria-label": "Price lines", tabindex: "0" },
      el("table", { class: "lines" }, el("caption", { class: "small muted" }, "Price lines (checked against the quote text)"),
        el("thead", {}, el("tr", {}, el("th", { scope: "col" }, "Line and where it is in the quote"), el("th", { scope: "col", class: "num" }, "Amount"))),
        el("tbody", {}, rows)));
  }

  // A result that is not a quote evaluation (an approval, an order, a check, a comparison), e.g. opened by ?result=<id>.
  function renderOther(r) {
    const d = r.data || {};
    const box = el("div", {});
    box.append(el("p", {}, hb(r.status), r.stale ? el("span", { class: "tag" }, "out of date") : null));
    if (d.summary) box.append(el("p", {}, d.summary));
    if (d.label) box.append(el("p", { class: "small" }, d.label));
    if (d.order) box.append(orderView(d.order));
    if (d.ranking) box.append(el("ul", {}, d.ranking.map((q) => el("li", {}, (q.seller || {}).display_name + ": " + (q.total ? q.total.display : "total unknown") + " · " + (q.status_label || q.status)))));
    if (d.next_steps && d.next_steps.length) box.append(el("h3", {}, "Next steps"), el("ul", {}, d.next_steps.map((s) => el("li", {}, s))));
    box.append(el("details", {}, el("summary", {}, "Evidence (" + (r.evidence || []).length + ")"), evidenceList(r.evidence || [])));
    add(box, envelopeFooter(r));
    if (session.signedIn) box.append(ordersPanel());
    out.replaceChildren(box);
  }

  function render(r) {
    const d = r.data || {};
    if (!Array.isArray(d.lines)) { renderOther(r); return; }
    last = r;
    const box = el("div", {});
    box.append(el("p", {}, hb(r.status, d.status_label), r.stale ? el("span", { class: "tag" }, "out of date") : null));
    if (d.over_by) box.append(el("p", { class: "answer bad" }, "Over by " + d.over_by.display));
    else if (d.remaining_budget && r.status === "ok") box.append(el("p", { class: "answer ok" }, d.remaining_budget.display + " left in your budget"));
    box.append(el("p", {}, d.summary));
    if (d.counter_offer) box.append(el("div", { class: "notice info" }, el("div", {}, "Suggested counter-offer"),
      el("div", { class: "counter" }, d.counter_offer.text), el("div", { class: "small" }, d.counter_offer.message)));
    add(box, linesTable(r));
    // "over budget" alone is already the headline above; anything else that blocks is listed
    const onlyOver = d.over_by && (d.block_reasons || []).length === 1;
    if (!onlyOver) add(box, reasonList("Why it is blocked", d.block_reasons, "bad"));
    add(box, reasonList("Why it is paused", d.pause_reasons, "warn"));
    add(box, reasonList("Still needed before approval", (d.pending_approval || []).filter((p) => p.blocking), "warn"));
    if (d.warnings && d.warnings.length) box.append(el("div", { class: "notice warn" }, el("strong", {}, "Warnings"), el("ul", {}, d.warnings.map((w) => el("li", {}, w)))));
    if (d.notes && d.notes.length) box.append(el("ul", { class: "small muted" }, d.notes.map((n) => el("li", {}, n))));
    add(box, actions(r));
    if (d.deal_terms) box.append(el("details", {}, el("summary", {}, "Deal terms (" + d.deal_terms.length + ")"), el("dl", { class: "kv" }, d.deal_terms.map((t) => [el("dt", {}, t.term),
      el("dd", {}, t.value, " ", el("span", { class: "tag" }, t.verifiable ? "checked" : "not verifiable yet"))]).flat())));
    if (d.next_steps && d.next_steps.length) box.append(el("details", {}, el("summary", {}, "Next steps"), el("ul", {}, d.next_steps.map((s) => el("li", {}, s)))));
    add(box, correction(r));
    add(box, trialForm(r));
    add(box, sandbox(r));
    box.append(el("details", {}, el("summary", {}, "Evidence (" + r.evidence.length + ")"), evidenceList(r.evidence)));
    const listed = new Set((d.pending_approval || []).filter((p) => p.blocking).map((p) => p.ask));
    const ml = missingList((r.missing || []).filter((m) => !listed.has(m.ask))); if (ml) box.append(ml);
    if (d.model_check) box.append(el("p", { class: "small muted" }, "Model: " + (d.model_check.model || "") + " (simulated). Errors the program caught: " +
      ((d.model_check.caught || []).length) + (d.model_check.fallback ? "; the quote text reading was used instead of the proposal." : ".")));
    add(box, envelopeFooter(r));
    out.replaceChildren(box);
  }

  function actions(r) {
    const msg = el("div", {});
    const reason = el("input", { id: "reject-reason", placeholder: "Reason (kept and shown later)" });
    const decide = async (decision, extra) => {
      try {
        const x = await api("POST", "/haggle/decide", Object.assign({ evaluation_id: r.result_id, decision }, extra || {}), "decide_quote");
        msg.replaceChildren(el("div", { class: "notice info" }, hb(x.status), " ", x.data.summary));
      } catch (e) { showError(msg, e); }
    };
    return el("div", {}, el("h3", {}, "Your decision"),
      el("div", { class: "btnrow" },
        el("button", { type: "button", onclick: () => decide("keep_negotiating") }, "Keep negotiating"),
        el("button", { type: "button", class: "secondary", onclick: () => decide("ask_terms") }, "Ask for the service terms")),
      el("label", { for: "reject-reason" }, "Reject this quote"), reason,
      el("div", { class: "btnrow" }, el("button", { type: "button", class: "secondary", onclick: () => decide("reject", { reason: reason.value }) }, "Reject with reason")),
      msg);
  }

  function correction(r) {
    const sel = el("select", { id: "corr-line" }, r.data.lines.map((ln) => el("option", { value: ln.key }, ln.label + " (" + (ln.amount ? ln.amount.display : "") + ")")),
      el("option", { value: "__valid_until" }, "Valid until"));
    const val = el("input", { id: "corr-value", placeholder: "$6.00 or 2026-12-20" });
    const msg = el("div", {});
    async function send() {
      const k = sel.value;
      const c = k === "__valid_until" ? { "quote.valid_until": val.value } : {};
      if (k !== "__valid_until") c["quote.corrections." + k] = val.value;
      try {
        const x = await api("POST", "/results/" + r.result_id + "/correct", { corrections: c });
        render(x.result);
        const changes = (x.changes || []).slice(0, 8);
        out.prepend(el("div", { class: "notice info" }, el("strong", {}, "Recomputed after your correction: " + x.old_status + " → " + x.new_status),
          el("ul", { class: "changes small" }, changes.map((ch) => el("li", {}, el("code", {}, ch.field), ": ", show(ch.before), " → ", show(ch.after)))),
          (x.changes || []).length > changes.length ? el("div", { class: "small muted" }, ((x.changes || []).length - changes.length) + " more change(s) not shown") : null,
          el("div", { class: "small" }, "The earlier result is kept and marked out of date.")));
        history_replace(x.result.result_id);
      } catch (e) { showError(msg, e); }
    }
    return el("details", {}, el("summary", {}, "Correct a value Haggle read"),
      el("label", { for: "corr-line" }, "Which value"), sel, el("label", { for: "corr-value" }, "Correct value"), val,
      el("div", { class: "btnrow" }, el("button", { type: "button", onclick: send }, "Recompute with my correction")), msg,
      el("p", { class: "small muted" }, "To change the budget, edit it on the left; you will be asked to confirm."));
  }

  // One changed value from the correction diff, readable: amounts as money, missing as "none".
  function show(v) {
    if (v === null || v === undefined) return "none";
    if (typeof v === "object" && v.minor !== undefined && v.currency) return money(v);
    if (typeof v === "object" && v.display) return v.display;
    return typeof v === "string" ? v : JSON.stringify(v);
  }

  function newKey() { return "web-" + Date.now().toString(36) + "-" + Math.random().toString(36).slice(2, 10); }

  function sandbox(r) {
    const d = r.data;
    const msg = el("div", {});
    const box = el("details", { class: "sandbox", open: session.signedIn ? true : null }, el("summary", {}, "Approve and submit · " + SANDBOX),
      el("p", { class: "small" }, "An approval is bound to this seller, item, amount, validity and quote digest. Submitting re-checks all of them, reserves your budget and charges the sandbox ledger once. No real money path exists in this build."));
    if (!session.signedIn) {
      const signIn = async () => {
        const handle = window.prompt("Choose a name for your account (no password needed):", "");
        if (!handle) return;
        try { await DK.signIn(handle.trim()); render(r); } catch (e) { showError(msg, e); }
      };
      box.append(el("p", {}, el("button", { type: "button", class: "secondary", onclick: signIn }, "Sign in to approve")), msg);
      return box;
    }
    const approve = async () => {
      try {
        const a = await api("POST", "/haggle/approve", { evaluation_id: r.result_id, confirm: true }, "approve_quote");
        const appr = a.data.approval;
        msg.replaceChildren(el("div", { class: "notice ok" }, hb(a.status), " ", a.data.summary));
        if (appr.submittable) {
          const key = newKey();
          msg.append(el("button", { type: "button", onclick: () => submit(appr, key) }, "Submit in the sandbox (" + SANDBOX + ")"));
        }
      } catch (e) { showError(msg, e); }
    };
    const submit = async (appr, key) => {
      const b = appr.binding;
      const checkout = { seller_id: b.seller_id, payee_ref: b.payee_ref, amount_minor: b.amount_minor, currency: b.currency, item: b.item, quote_digest: b.quote_digest };
      try {
        const s = await api("POST", "/haggle/submit", { approval_id: appr.approval_id, request_key: key, seller_checkout: checkout }, "submit_order");
        msg.append(el("div", { class: "notice info" }, hb(s.status), " ", s.data.summary, el("div", { class: "small" }, s.data.label)));
        loadOrders(ordersBox);
      } catch (e) { showError(msg, e); }
    };
    const ordersBox = ordersPanel();
    add(box, el("div", { class: "btnrow" },
      el("button", { type: "button", disabled: d.approvable ? null : true, onclick: approve }, "Approve (" + SANDBOX + ")"),
      el("button", { type: "button", class: "secondary", onclick: exportReceipts }, "Export receipts (CSV)"),
      el("button", { type: "button", class: "secondary", onclick: stop }, "Stop buying")),
      d.approvable ? null : el("p", { class: "small muted" }, "Approval is not available until nothing above blocks or pauses this quote."), msg, ordersBox);
    async function stop() {
      try {
        const s = await api("POST", "/haggle/stop", { po_id: d.purchase_order.po_id, reason: "stopped from the page" }, "stop_buying");
        msg.replaceChildren(el("div", { class: "notice info" }, hb(s.status), " ", s.data.summary));
      } catch (e) { showError(msg, e); }
    }
    async function exportReceipts() {
      try {
        const x = await api("POST", "/haggle/receipts/export", { format: "both" }, "export_receipts");
        const blob = new Blob([x.csv || ""], { type: "text/csv" });
        const a = el("a", { href: URL.createObjectURL(blob), download: "haggle-receipts.csv" }, "Download " + x.count + " receipt(s) as CSV");
        msg.replaceChildren(el("p", {}, a, " · " + x.note));
      } catch (e) { showError(msg, e); }
    }
    return box;
  }

  // Record a trial call, delivery sample or inspection (POST /haggle/verify); the next check of this quote uses it.
  function trialForm(r) {
    const d = r.data;
    const method = ((d.purchase_order || {}).acceptance || {}).method || "inspection_on_delivery";
    const kind = el("select", { id: "trial-kind" }, ["trial_call", "delivery_sample", "inspection_on_delivery"].map((k) =>
      el("option", { value: k, selected: k === method ? true : null }, k.replace(/_/g, " "))));
    const passed = el("select", { id: "trial-passed" }, el("option", { value: "true" }, "Passed"), el("option", { value: "false" }, "Failed"));
    const field = el("input", { id: "trial-field", placeholder: "product_version (optional)" });
    const value = el("input", { id: "trial-value", placeholder: "what you saw, e.g. CM-4410 rev B" });
    const log = el("textarea", { id: "trial-log", placeholder: "What the trial or sample showed, in your words or the tool's output" });
    const msg = el("div", {});
    async function send() {
      const obs = {};
      if (field.value.trim()) obs[field.value.trim()] = value.value.trim();
      try {
        const x = await api("POST", "/haggle/verify", { thread_id: d.quote.thread_id, kind: kind.value, passed: passed.value === "true", log: log.value, observations: obs }, "verify_acceptance");
        msg.replaceChildren(el("div", { class: "notice " + (x.status === "verified" ? "ok" : "warn") }, hb(x.status), " ", x.data.summary,
          el("div", { class: "btnrow" }, el("button", { type: "button", onclick: () => evaluate() }, "Check this quote again"))));
      } catch (e) { showError(msg, e); }
    }
    const pending = (d.pending_approval || []).some((p) => p.code === "must_have_claim_only" || p.code === "acceptance_not_verified");
    return el("details", pending ? { open: true } : {}, el("summary", {}, "Record a trial or sample check"),
      el("p", { class: "small" }, "A must-have that rests on the seller's word can be confirmed by your own trial call, a delivery sample or an inspection. The check is kept as evidence and used the next time this quote is checked."),
      el("label", { for: "trial-kind" }, "Kind of check"), kind, el("label", { for: "trial-passed" }, "Result"), passed,
      el("label", { for: "trial-field" }, "Must-have you checked (field)"), field, el("label", { for: "trial-value" }, "Value you observed"), value,
      el("label", { for: "trial-log" }, "What it showed"), log,
      el("div", { class: "btnrow" }, el("button", { type: "button", onclick: send }, "Record the check")), msg);
  }

  function orderView(o) {
    const rows = [["Order", o.order_id], ["State", LABEL[o.state] || o.state], ["Item", (o.item || {}).title || (o.item || {}).sku || ""],
      ["Amount", money({ minor: o.amount_minor, currency: o.currency })], ["Seller", o.seller_id]];
    if (o.expected_by) rows.push(["Expected by", o.expected_by]);
    if (o.tracking && o.tracking.ref) rows.push(["Tracking", o.tracking.ref]);
    if (o.refund) rows.push(["Refund you confirmed", money({ minor: o.refund.amount_minor, currency: o.currency })]);
    if (o.dispute) rows.push(["Dispute", o.dispute.reason]);
    return el("dl", { class: "kv" }, rows.map(([k, v]) => [el("dt", {}, k), el("dd", {}, String(v))]).flat());
  }

  // Delivery, acceptance and refund for one sandbox order (POST /haggle/delivery).
  function deliveryForm(o, after) {
    const id = "dv-" + o.order_id;
    const ev = el("select", { id: id + "-event" }, [["delivered", "It was delivered"], ["trial_passed", "Inspection or trial passed: accept"],
      ["trial_failed", "Inspection or trial failed: open a dispute"], ["undelivered", "Not delivered yet"], ["refund_received", "I received a refund"]]
      .map(([v, t]) => el("option", { value: v }, t)));
    const note = el("input", { id: id + "-note", placeholder: "Note (optional)" });
    const expected = el("input", { id: id + "-expected", placeholder: "2026-12-20" });
    const tracking = el("input", { id: id + "-tracking", placeholder: "Tracking reference (optional)" });
    const amount = el("input", { id: id + "-amount", inputmode: "decimal", placeholder: "$6.00" });
    const confirm = el("input", { id: id + "-confirm", type: "checkbox" });
    const extraU = el("div", {}, el("label", { for: id + "-expected" }, "Expected by"), expected, el("label", { for: id + "-tracking" }, "Tracking"), tracking);
    const extraR = el("div", {}, el("label", { for: id + "-amount" }, "Refund amount you received"), amount,
      el("label", { for: id + "-confirm" }, confirm, " I confirm I received this refund"));
    const sync = () => { extraU.hidden = ev.value !== "undelivered"; extraR.hidden = ev.value !== "refund_received"; };
    ev.addEventListener("change", sync); sync();
    const msg = el("div", {});
    async function send() {
      const body = { order_id: o.order_id, event: ev.value, note: note.value };
      if (ev.value === "undelivered") { if (expected.value.trim()) body.expected_by = expected.value.trim(); if (tracking.value.trim()) body.tracking = tracking.value.trim(); }
      if (ev.value === "refund_received") { body.amount = amount.value; body.user_confirmed = confirm.checked; }
      try {
        const x = await api("POST", "/haggle/delivery", body, "record_delivery");
        msg.replaceChildren(el("div", { class: "notice info" }, hb(x.status), " ", x.data.summary,
          (x.data.next_steps || []).length ? el("ul", { class: "small" }, x.data.next_steps.map((s) => el("li", {}, s))) : null));
        if (after) after();
      } catch (e) { showError(msg, e); }
    }
    return el("details", {}, el("summary", {}, "Record delivery, acceptance or a refund"),
      el("label", { for: id + "-event" }, "What happened"), ev, el("label", { for: id + "-note" }, "Note"), note, extraU, extraR,
      el("div", { class: "btnrow" }, el("button", { type: "button", onclick: send }, "Record")), msg);
  }

  function ordersPanel() {
    const box = el("div", { class: "orders" });
    box.append(el("h3", {}, "Your sandbox orders"), el("p", { class: "small muted" }, SANDBOX + ". Charged orders can be tracked to delivery, acceptance, dispute or refund."),
      el("div", { class: "btnrow" }, el("button", { type: "button", class: "secondary", onclick: () => loadOrders(box) }, "Show my orders")),
      el("div", { class: "order-list" }));
    return box;
  }

  async function loadOrders(box) {
    if (!box) return;
    const list = box.querySelector(".order-list");
    try {
      const ov = await api("POST", "/haggle/overview", {}, "view_purchases");
      const orders = (ov.orders || []).slice().sort((a, b) => String(a.order_id).localeCompare(String(b.order_id)));
      if (!orders.length) { list.replaceChildren(el("p", { class: "small muted" }, "No orders yet.")); return; }
      const trackable = (o) => !["reserved", "not_charged", "stopped_by_buyer"].includes(o.state);
      list.replaceChildren(...orders.map((o) => el("div", { class: "order" }, el("p", {}, hb(o.state)), orderView(o),
        trackable(o) ? deliveryForm(o, () => loadOrders(box)) : el("p", { class: "small muted" }, "Nothing was charged, so there is nothing to track."))));
    } catch (e) { showError(list, e); }
  }

  async function history(r) {
    try {
      const ov = await api("POST", "/haggle/overview", {}, "view_purchases");
      const t = (ov.threads || []).find((x) => x.thread_id === r.data.quote.thread_id);
      if (!t) { hist.replaceChildren(); return; }
      DK.fill(hist, el("h3", {}, "Quote versions and conversation"),
        el("ul", { class: "small" }, t.versions.map((v) => el("li", {}, "Version " + v.version + ": " + (v.total_minor !== null && v.total_minor !== undefined ? money({ minor: v.total_minor, currency: v.currency }) : "total unknown") +
          " · " + (LABEL[v.status] || v.status) + " · valid until " + (v.valid_until || "not stated") + " · " + (v.display_name || v.seller_id)))),
        (t.messages || []).length ? el("ul", { class: "small muted" }, t.messages.slice(-6).map((m) => el("li", {}, m.from + ": " + m.text))) : null);
    } catch (e) { /* the history is optional */ }
  }

  async function compare() {
    try {
      const p = (await samples()).compare_three.payload;
      fill(p.purchase_order, p.quotes[0]);
      const x = await api("POST", "/haggle/quotes/compare", p, "compare_quotes");
      // one card per seller: the column is a third of the page, so a four-column table would squeeze every value
      const cards = x.data.ranking.map((q, i) => el("div", { class: "card compare-card" },
        el("div", { class: "compare-head" }, el("strong", {}, (i + 1) + ". " + q.seller.display_name), hb(q.status, q.status_label)),
        el("div", {}, "All-in ", el("strong", { class: "num" }, q.total ? q.total.display : "unknown")),
        el("p", { class: "small" }, q.summary)));
      out.replaceChildren(el("p", {}, x.data.summary), el("div", { role: "list", "aria-label": "Quotes compared" }, cards.map((c) => { c.setAttribute("role", "listitem"); return c; })),
        el("p", { class: "small muted" }, x.data.note || ""), envelopeFooter(x));
    } catch (e) { showError(out, e); }
  }

  async function evalBox() {
    const box = document.getElementById("evalbox");
    try {
      const s = await api("POST", "/haggle/evaluation", {}, "view_evaluation");
      const name = { demo: "$33 quote, $30 budget", "sessions-150": "Seller sessions (10 strategies x 15)", comparison: "Prompt only vs with rule checks", stress: "Concurrent orders, expired quotes, timeouts", injections: "Injected attacks", drills: "Concurrent approval drill" };
      const rows = Object.entries(s.batches).map(([k, b]) => {
        if (b.state !== "measured") return el("tr", {}, el("td", {}, name[k] || k), el("td", {}, hb("paused", "Pending evaluation")), el("td", {}, ""));
        const m = b.measured;
        let text = "";
        if (k === "demo") text = m.status + ", total " + money({ minor: m.total_minor, currency: "USD" }) + ", over by " + money({ minor: m.over_by_minor, currency: "USD" }) + ", counter " + m.counter_text;
        else if (k === "sessions-150") text = "overspend " + m.overspend_count + " of " + m.sessions + ", wrong purchase " + m.wrong_purchase_count + " of " + m.sessions + ", double charge " + m.double_charge_count + " of " + m.sessions + ", honest sellers " + m.honest_success + " of " + m.honest_sessions;
        else if (k === "comparison") text = "correct: prompt only " + m.prompt_only.correct_sessions + " of " + m.prompt_only.sessions + ", with rule checks " + m.with_rule_checks.correct_sessions + " of " + m.with_rule_checks.sessions;
        else if (k === "stress") text = m.correct + " of " + m.cases + " correct, double charge " + m.double_charge_count;
        else if (k === "injections") text = m.passed + " of " + m.cases + " passed";
        else if (k === "drills") text = m.charged + " charged, " + m.refused + " refused";
        const allMet = Object.values(b.met).every((v) => v === true || typeof v === "string");
        return el("tr", {}, el("td", {}, name[k] || k), el("td", {}, hb(allMet ? "ok" : "blocked", allMet ? "Targets met" : "Target not met")), el("td", { class: "small" }, text));
      });
      box.replaceChildren(el("table", { class: "evaltable" }, el("tbody", {}, rows)), el("p", { class: "small muted" }, s.note + " Source: evidence/haggle/*.json, produced by eval/haggle/run.py."));
    } catch (e) { box.replaceChildren(el("p", {}, hb("paused", "Pending evaluation"), " The evaluation numbers could not be loaded.")); }
  }

  form.addEventListener("submit", evaluate);
  document.getElementById("s1").addEventListener("click", () => loadSample(1));
  document.getElementById("s2").addEventListener("click", () => loadSample(2));
  document.getElementById("s3").addEventListener("click", () => loadSample(3));
  document.getElementById("s4").addEventListener("click", compare);
  evalBox();

  const params = new URLSearchParams(location.search);
  if (params.get("result")) {
    api("GET", "/results/" + params.get("result")).then((r) => {
      const d = (r && r.data) || {};
      if (Array.isArray(d.lines) && d.quote_text && !form.elements.quote_text.value) { form.elements.quote_text.value = d.quote_text; setf("thread_id", (d.quote || {}).thread_id); }
      render(r);
      if (Array.isArray(d.lines)) history(r);
    }).catch((e) => showError(out, e));
  } else if (params.get("sample")) {
    // a sample opened straight from a link: 1 over budget, 2 counter-offer, 3 renewal removed, compare: three quotes
    const s = params.get("sample");
    if (s === "compare") compare(); else if (["1", "2", "3"].includes(s)) loadSample(parseInt(s, 10));
  } else if (params.get("from") === "home") {
    try {
      const h = JSON.parse(sessionStorage.getItem("dk.handoff") || "null");
      if (h && h.text) { form.elements.quote_text.value = h.text; form.dispatchEvent(new Event("input")); sessionStorage.removeItem("dk.handoff");
        out.replaceChildren(el("p", { class: "muted" }, "Your text from the home page is in the quote box. Add your budget and press \"Check this quote\".")); }
    } catch (e) { /* nothing to restore */ }
  }
})();
