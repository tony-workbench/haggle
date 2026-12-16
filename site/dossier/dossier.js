(function () {
  const { el, api, badge, header, footer, showError } = DK;
  header("");
  footer();
  const NAMES = { haggle: "Haggle", fineprint: "Fine Print", policybook: "Store Policy Book", returnby: "Return By",
                  recallcheck: "Recall Check", subscriptions: "your subscription record" };
  const pending = document.getElementById("pending");
  const list = document.getElementById("list");
  const detail = document.getElementById("detail");

  function fieldTable(fields) {
    return el("table", {}, el("thead", {}, el("tr", {}, el("th", { scope: "col" }, "Field"), el("th", { scope: "col" }, "Value"))),
      el("tbody", {}, Object.entries(fields).map(([k, v]) => el("tr", {}, el("td", {}, k.replace(/_/g, " ")), el("td", {}, String(v))))));
  }

  async function decide(h, accept) {
    try {
      await api("POST", "/links/" + h.handoff_id + "/" + (accept ? "accept" : "decline"), {});
      await load();
    } catch (e) { showError(pending, e); }
  }

  async function unlink(h, dossierId) {
    try {
      await api("POST", "/links/" + h.handoff_id + "/unlink", {});
      await show(dossierId);
    } catch (e) { showError(detail, e); }
  }

  async function download(h, out) {
    try {
      const doc = await api("GET", "/links/" + h.handoff_id + "/export");
      const blob = new Blob([JSON.stringify(doc, null, 2) + "\n"], { type: "application/json" });
      const a = el("a", { href: URL.createObjectURL(blob), download: doc.from_product + "-to-" + doc.to_product + ".json" });
      document.body.append(a);
      a.click();
      a.remove();
      out.replaceChildren(el("p", { class: "muted small" }, "Downloaded. Open it in " + (NAMES[doc.to_product] || doc.to_product)
        + " on the page Your purchases and links."));
    } catch (e) { showError(out, e); }
  }

  function linkItem(h, id) {
    const out = el("div", { "aria-live": "polite" });
    return el("li", {}, badge(h.state), " to ", NAMES[h.to_product] || h.to_product, fieldTable(h.fields),
      h.state === "accepted" ? el("div", { class: "row" },
        el("button", { type: "button", class: "secondary", onclick: () => download(h, out) }, "Download hand-off file"),
        el("button", { type: "button", class: "secondary", onclick: () => unlink(h, id) }, "Unlink")) : null, out);
  }

  async function show(id) {
    try {
      const d = await api("GET", "/dossiers/" + id);
      detail.replaceChildren(el("div", { class: "panel" },
        el("h3", {}, d.dossier.title),
        el("h4", {}, "Records in this purchase"),
        d.items.length ? el("ul", { class: "plain" }, d.items.map((i) => el("li", {},
          el("strong", {}, NAMES[i.product] || i.product), " · ", i.role, i.unlinked_at ? " · unlinked" : "",
          " · ", el("a", { href: "/" + i.product + "/?result=" + encodeURIComponent(i.result_id) }, "open")))) : el("p", { class: "muted" }, "Nothing yet."),
        el("h4", {}, "Links between products"),
        d.handoffs.length ? el("ul", { class: "plain" }, d.handoffs.map((h) => linkItem(h, id))) :
          el("p", { class: "muted" }, "No links yet."),
        await attachForm(id, d.items)));
    } catch (e) { showError(detail, e); }
  }

  async function attachForm(id, items) {
    const have = new Set(items.filter((i) => !i.unlinked_at).map((i) => i.result_id));
    let saved = [];
    try { saved = (await api("GET", "/results")).filter((r) => r.access === "own" && !have.has(r.result_id)); }
    catch (e) { return el("p", { class: "muted" }, "Saved results could not be loaded: " + (e.message || e)); }
    if (!saved.length) return el("p", { class: "muted" }, "No other saved results to add.");
    const pick = el("select", { id: "attach-result" }, saved.map((r) => el("option", { value: r.result_id },
      (NAMES[r.product] || r.product) + " · " + (r.status || "") + " · " + r.result_id)));
    const out = el("div", { "aria-live": "polite" });
    const f = el("form", { class: "panel" }, el("h4", {}, "Add a saved result"),
      el("label", { for: "attach-result" }, "Saved result"), pick,
      el("div", { class: "row", style: "margin-top:10px" }, el("button", { type: "submit" }, "Add to this purchase")), out);
    f.addEventListener("submit", async (ev) => {
      ev.preventDefault();
      try { await api("POST", "/dossiers/" + id + "/attach", { result_id: pick.value }); await show(id); }
      catch (e) { showError(out, e); }
    });
    return f;
  }

  async function load() {
    try {
      const out = await api("GET", "/dossiers");
      pending.replaceChildren(out.pending_links.length ? el("div", {}, out.pending_links.map((h) => el("div", { class: "panel" },
        el("h3", {}, "Link this to " + (NAMES[h.to_product] || h.to_product) + "?"),
        el("p", {}, "Only these fields would pass from " + (NAMES[h.from_product] || "the earlier result") + ". Nothing passes until you say yes."),
        fieldTable(h.fields),
        el("div", { class: "row" },
          el("button", { type: "button", onclick: () => decide(h, true) }, "Yes, link it"),
          el("button", { type: "button", class: "secondary", onclick: () => decide(h, false) }, "No, keep them separate"))))) :
        el("p", { class: "muted" }, "Nothing is waiting for you."));
      list.replaceChildren(out.dossiers.length ? el("ul", { class: "plain" }, out.dossiers.map((d) => el("li", {},
        el("button", { type: "button", class: "link", onclick: () => show(d.dossier_id) }, d.title), " · " + d.items + " records"))) :
        el("p", { class: "muted" }, "No purchase records yet. Results you save from any product can be gathered here."));
    } catch (e) { showError(pending, e); }
  }

  document.getElementById("carry").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const out = document.getElementById("carry-out");
    const f = document.getElementById("handoff-file").files[0];
    if (!f) { out.replaceChildren(el("p", { class: "muted" }, "Choose a hand-off file first.")); return; }
    try {
      const doc = JSON.parse(await f.text());
      const res = await api("POST", "/handoffs/import", { file: doc });
      out.replaceChildren(el("p", {}, "Read the hand-off from " + (NAMES[res.from_product] || res.from_product)
        + ". Its fields wait for your yes under Waiting for your decision."));
      await load();
    } catch (e) { showError(out, e.name === "SyntaxError" ? new Error("This file is not a hand-off file (not JSON).") : e); }
  });

  document.getElementById("new").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const title = document.getElementById("title").value.trim();
    if (!title) return;
    try {
      const out = await api("POST", "/dossiers", { title });
      document.getElementById("title").value = "";
      await load();
      await show(out.dossier_id);
    } catch (e) { showError(list, e); }
  });
  load();
})();
