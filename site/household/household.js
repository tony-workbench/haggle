(function () {
  const { el, api, session, header, footer, showError } = DK;
  header("");
  footer();
  const NAMES = Object.fromEntries(DK.PRODUCTS);
  const mine = document.getElementById("mine");
  const detail = document.getElementById("detail");
  const need = document.getElementById("need");

  if (!session.signedIn) {
    need.replaceChildren(el("div", { class: "notice warn" }, "Sign in first: a household belongs to signed-in accounts.",
      el("div", {}, el("button", { type: "button", class: "secondary", onclick: () => DK.signIn(window.prompt("Your account name:") || "").then(() => location.reload()).catch((e) => showError(need, e)) }, "Sign in"))));
  }

  async function load() {
    try {
      const out = await api("GET", "/households");
      mine.replaceChildren(out.households.length ? el("ul", { class: "plain" }, out.households.map((h) => el("li", {},
        el("button", { type: "button", class: "link", onclick: () => show(h.household_id) }, h.name), " · you are " + h.role))) :
        el("p", { class: "muted" }, "You are not in a household yet."));
    } catch (e) { showError(mine, e); }
  }

  async function show(id) {
    try {
      const h = await api("GET", "/households/" + id);
      const can = new Set(h.can);
      const results = can.has("share") ? await api("GET", "/results") : [];
      const own = results.filter((r) => r.access === "own" && !r.stale);
      const kids = [el("h3", {}, h.name + " (you are " + h.your_role + ")"),
        el("h4", {}, "People"),
        el("ul", { class: "plain" }, h.members.map((m) => el("li", {}, m.handle + " · " + m.role,
          can.has("remove_members") && m.role !== "owner" ? el("button", { type: "button", class: "secondary", onclick: () => act("/households/remove", { household_id: id, handle: m.handle }, id) }, "Remove") : null))),
        el("h4", {}, "Shared"),
        h.shares.length ? el("ul", { class: "plain" }, h.shares.map((s) => el("li", {},
          (s.kind === "product" ? "All of " + (NAMES[s.ref] || s.ref) : "Result " + s.ref) + " · shared by " + s.shared_by,
          s.shared_by === session.handle ? el("button", { type: "button", class: "secondary", onclick: () => act("/households/unshare", { share_id: s.share_id }, id) }, "Stop sharing") : null)))
          : el("p", { class: "muted" }, "Nothing shared yet."),
        el("h4", {}, "Shared to-dos"),
        h.todos.today.length ? el("ul", { class: "plain" }, h.todos.today.map((t) => el("li", { class: "todo" }, el("span", {}, el("strong", {}, t.title), " ", el("span", { class: "muted small" }, t.detail)),
          can.has("add") ? el("button", { type: "button", class: "secondary", onclick: () => act("/households/todos/done", { household_id: id, todo_id: t.todo_id }, id) }, "Mark handled") : null)))
          : el("p", { class: "muted" }, "Nothing to handle.")];
      if (can.has("add")) {
        const f = el("form", { class: "row" }, el("label", { for: "todo-title", class: "sr-only" }, "New shared to-do"),
          el("input", { id: "todo-title", type: "text", placeholder: "Add a shared to-do" }), el("button", { type: "submit" }, "Add"));
        f.addEventListener("submit", (ev) => { ev.preventDefault(); act("/households/todos", { household_id: id, title: f.querySelector("input").value }, id); });
        kids.push(f);
      }
      if (can.has("share")) {
        const sel = el("select", { id: "share-what" }, el("option", { value: "" }, "Pick a result or a product area"),
          DK.PRODUCTS.map(([slug, name]) => el("option", { value: "product:" + slug }, "All of " + name)),
          own.map((r) => el("option", { value: "result:" + r.result_id }, (NAMES[r.product] || r.product) + " · " + (r.status || "") + " · " + r.result_id)));
        const f = el("form", { class: "panel" }, el("label", { for: "share-what" }, "Share with this household"), sel,
          el("div", { class: "row", style: "margin-top:10px" }, el("button", { type: "submit" }, "Share")));
        f.addEventListener("submit", (ev) => {
          ev.preventDefault();
          const [kind, ref] = sel.value.split(":");
          if (!ref) return;
          act("/households/share", kind === "product" ? { household_id: id, product: ref } : { household_id: id, result_id: ref }, id);
        });
        kids.push(f);
      }
      if (can.has("invite")) {
        const role = el("select", { id: "inv-role" }, el("option", { value: "member" }, "Member: can share and add to-dos"), el("option", { value: "viewer" }, "Viewer: read only"));
        const out = el("div", { "aria-live": "polite" });
        const f = el("form", { class: "panel" }, el("label", { for: "inv-role" }, "Invite someone"), role,
          el("div", { class: "row", style: "margin-top:10px" }, el("button", { type: "submit" }, "Make an invite code")), out);
        f.addEventListener("submit", async (ev) => {
          ev.preventDefault();
          try { const r = await api("POST", "/households/invite", { household_id: id, role: role.value }); out.replaceChildren(el("p", {}, "Code: ", el("strong", {}, r.code), " · " + r.note)); }
          catch (e) { showError(out, e); }
        });
        kids.push(f);
      }
      kids.push(el("button", { type: "button", class: "secondary", onclick: () => act("/households/leave", { household_id: id }, null) }, "Leave this household"));
      detail.replaceChildren(el("div", { class: "panel" }, kids));
    } catch (e) { showError(detail, e); }
  }

  async function act(path, body, reshow) {
    try {
      await api("POST", path, body);
      await load();
      if (reshow) await show(reshow); else detail.replaceChildren();
    } catch (e) { showError(detail, e); }
  }

  document.getElementById("create").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { const h = await api("POST", "/households", { name: document.getElementById("hh-name").value }); await load(); await show(h.household_id); }
    catch (e) { showError(mine, e); }
  });
  document.getElementById("join").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try { const h = await api("POST", "/households/accept", { code: document.getElementById("hh-code").value.trim() }); await load(); await show(h.household_id); }
    catch (e) { showError(mine, e); }
  });
  if (session.signedIn) load(); else mine.replaceChildren(el("p", { class: "muted" }, "Sign in to see your households."));
})();
