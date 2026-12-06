import { get, post, patch, put, del } from "../api.js";
import { h, card, table, pill, ago, fmtDate, notice, pad, busy, toast, field, formData, confirmDialog, empty } from "../ui.js";

const TABS = [["profile", "Profile"], ["security", "Sessions & password"], ["github", "GitHub"], ["ai", "AI providers"], ["workspace", "Workspace & members"], ["plan", "Plan"]];

export async function settings(ctx) {
  const tab = ctx.params[0] || "profile";
  const nav = h("div", { class: "tabs", role: "tablist" }, TABS.map(([k, label]) =>
    h("a", { href: `#/settings/${k}`, role: "tab", class: k === tab ? "active" : null, "aria-selected": k === tab ? "true" : "false" }, label)));
  const body = await ({ profile, security, github, ai, workspace, plan }[tab] || profile)(ctx);
  return h("div", { class: "stack" }, h("div", { class: "page-h" }, h("div", null, h("h1", null, "Settings"))), nav, body);
}

const isAdmin = (ctx) => ["owner", "admin"].includes(ctx.wsInfo.role);
const form = (fields, label, onSubmit) => {
  const btn = h("button", { class: "btn primary", type: "submit" }, label);
  const f = h("form", { class: "stack" }, fields, h("div", null, btn));
  f.addEventListener("submit", (e) => { e.preventDefault(); busy(btn, () => onSubmit(formData(f), f)); });
  return f;
};

async function profile({ state, reloadMe, refresh }) {
  const me = state.me;
  return card("Profile", pad(form([
    field("E-mail", h("input", { value: me.email, disabled: true })),
    field("Display name", h("input", { name: "display_name", value: me.display_name, required: true, maxlength: 80 })),
  ], "Save", async (d) => { await patch("/auth/me", d); await reloadMe(); toast("Profile saved.", "good"); refresh(); })));
}

async function security({ refresh }) {
  const sessions = await get("/auth/sessions");
  const revoke = h("button", { class: "btn sm", disabled: sessions.length < 2 }, "Sign out other sessions");
  revoke.addEventListener("click", () => busy(revoke, async () => { const r = await post("/auth/sessions/revoke-others"); toast(`${r.revoked} session(s) signed out.`, "good"); refresh(); }));
  return h("div", { class: "stack" },
    card("Active sessions", table([{ label: "Device", render: (s) => h("span", { class: "small" }, s.user_agent || "unknown") }, { label: "IP", key: "ip" },
      { label: "Signed in", render: (s) => fmtDate(s.created_at) }, { label: "Last seen", render: (s) => ago(s.last_seen_at) },
      { label: "", render: (s) => s.current ? pill("this session", "good") : "" }], sessions), [revoke]),
    card("Change password", pad(form([
      field("Current password", h("input", { type: "password", name: "current_password", required: true, autocomplete: "current-password" })),
      field("New password", h("input", { type: "password", name: "new_password", required: true, minlength: 10, autocomplete: "new-password" }), "At least 10 characters with letters and digits."),
    ], "Change password", async (d, f) => { await post("/auth/password/change", d); f.reset(); toast("Password changed.", "good"); }))));
}

// ------------------------------------------------------------------ GitHub

function permRow(i) {
  const s = i.summary;
  return h("div", { class: "row small" }, pill(s.connection, s.connection === "development" ? "warn" : ""),
    `code: ${s.write_code ? "read & write" : s.read_code ? "read" : "none"}`, `pull requests: ${s.pull_requests ? "write" : "no write"}`,
    `administration: ${s.administration || "none"}`);
}

async function github(ctx) {
  const { ws, refresh } = ctx;
  const admin = isAdmin(ctx);
  const [app, installs, oauth] = await Promise.all([get("/github/app/status"), get(`/workspaces/${ws}/github/installations`), get("/github/status")]);
  const startFlow = (path) => async () => { const r = await post(`/workspaces/${ws}${path}`); location.assign(r.url); };
  const install = h("button", { class: "btn primary", disabled: !app.configured || !admin }, installs.length ? "Install on another account" : "Install the GitHub App");
  const link = h("button", { class: "btn", disabled: !app.configured || !admin }, "Link an existing installation");
  install.addEventListener("click", () => busy(install, startFlow("/github/app/install")));
  link.addEventListener("click", () => busy(link, startFlow("/github/app/link")));

  const instCard = (i) => {
    const sync = h("button", { class: "btn sm", disabled: !admin || !app.configured }, "Sync");
    sync.addEventListener("click", () => busy(sync, async () => { await post(`/workspaces/${ws}/github/installations/${i.id}/sync`); toast("Installation synced from GitHub.", "good"); refresh(); }));
    const unlink = h("button", { class: "btn sm danger", disabled: !admin }, "Unlink");
    unlink.addEventListener("click", async () => {
      if (!(await confirmDialog(`Unlink ${i.account}?`, "This workspace stops using this installation. Imported repositories stay, but private ones can no longer be fetched. The App stays installed on GitHub until you uninstall it there.", { confirmLabel: "Unlink", danger: true }))) return;
      await busy(unlink, async () => { await del(`/workspaces/${ws}/github/installations/${i.id}`); toast("Unlinked. Uninstall it on GitHub if you no longer need it.", "good"); refresh(); });
    });
    return h("div", { class: "card", style: { padding: "14px 16px" } },
      h("div", { class: "row" }, h("b", { class: "grow" }, i.account, h("span", { class: "faint small" }, ` · ${i.account_type} · installation ${i.github_installation_id}`)), pill(i.status)),
      h("div", { class: "small muted", style: { margin: "6px 0" } }, `Repositories: ${i.repository_selection === "all" ? "all repositories of this account" : "selected repositories only"} · last sync ${ago(i.last_synced_at)}`),
      permRow(i),
      h("div", { class: "row", style: { "margin-top": "10px" } }, h("a", { class: "btn sm", href: i.manage_url, target: "_blank", rel: "noopener" }, "Manage on GitHub"), sync, unlink));
  };

  const oauthBox = oauth.oauth_configured || oauth.connected ? card("GitHub account (OAuth)", pad(oauth.connected
    ? h("div", { class: "row" }, h("span", { class: "grow" }, "Signed in to GitHub as ", h("b", null, oauth.login), h("span", { class: "faint small" }, ` · ${oauth.scopes || "no scopes"}`)),
      (() => { const b = h("button", { class: "btn sm danger" }, "Disconnect"); b.addEventListener("click", () => busy(b, async () => { await del("/github/connection"); toast("GitHub account disconnected.", "good"); refresh(); })); return b; })())
    : h("div", { class: "row" }, h("span", { class: "grow muted" }, "Connect your GitHub account to import public repositories with your rate limit."),
      (() => { const b = h("button", { class: "btn sm" }, "Connect"); b.addEventListener("click", () => busy(b, async () => { const r = await post("/github/connect?access=public"); location.assign(r.authorize_url); })); return b; })()))) : null;

  return h("div", { class: "stack" },
    app.configured ? null : notice("warn", "GitHub App not configured on this server.", "An operator must create a GitHub App and set GITHUB_APP_ID, GITHUB_APP_SLUG, GITHUB_APP_CLIENT_ID, GITHUB_APP_CLIENT_SECRET, GITHUB_APP_PRIVATE_KEY_FILE and GITHUB_APP_WEBHOOK_SECRET (see DEPLOYMENT.md). Until then only public repositories can be imported by URL."),
    card("GitHub App", pad(h("div", { class: "stack" },
      h("p", { class: "muted" }, "DEVFACTORY reaches only the repositories you choose when installing the App, with the permissions you approve on GitHub. It never requests repository administration. Write access (branches, pushes, pull requests) is used only after a separate approval in DEVFACTORY for each action."),
      h("div", { class: "row" }, install, link, app.configured ? h("span", { class: "small faint" }, `App: ${app.slug} · webhook ${app.webhook_configured ? "configured" : "not configured"}`) : null),
      admin ? null : h("p", { class: "small faint" }, "Only workspace owners and admins can link installations.")))),
    card("Linked installations", installs.length ? pad(h("div", { class: "stack" }, installs.map(instCard)))
      : pad(empty("No installation linked", "After installing the App on GitHub you are sent back here; DEVFACTORY then asks GitHub which installations your account can access and links only those."))),
    oauthBox);
}

// ------------------------------------------------------------------ AI providers

async function ai(ctx) {
  const { ws, refresh } = ctx;
  const admin = isAdmin(ctx);
  const p = await get(`/workspaces/${ws}/ai/providers`);
  const stored = Object.fromEntries(p.workspace.map((x) => [x.provider, x]));
  const providerCard = (name) => {
    const row = stored[name];
    const gem = name === "gemini" ? p.gemini_server || {} : null;
    const test = h("button", { class: "btn sm", type: "button", disabled: !(row || gem?.key_present) || !admin }, "Run connection test");
    test.addEventListener("click", () => busy(test, async () => {
      const r = await post(`/workspaces/${ws}/ai/providers/${name}/test`);
      toast(r.connected ? `${name}: connection test passed.` : `${name}: test failed — ${r.last_error || r.result.error_kind || "unknown error"}`, r.connected ? "good" : "bad"); refresh();
    }));
    const remove = h("button", { class: "btn sm danger", type: "button", disabled: !row || !admin }, "Delete key");
    remove.addEventListener("click", async () => {
      if (!(await confirmDialog(`Delete the ${name} key?`, "The encrypted key is removed from this workspace.", { confirmLabel: "Delete", danger: true }))) return;
      await busy(remove, async () => { await del(`/workspaces/${ws}/ai/providers/${name}`); toast("Key deleted.", "good"); refresh(); });
    });
    const status = !row ? pill("no key") : row.last_test_ok == null ? pill("not tested", "warn") : pill(row.last_test_ok ? "connected" : "failed");
    return h("div", { class: "card", style: { padding: "14px 16px" } },
      h("div", { class: "row" }, h("b", { class: "grow" }, name), status),
      row ? h("div", { class: "small muted", style: { margin: "6px 0" } }, `Key ${row.key_hint} · model ${row.model || "default"} · tested ${ago(row.last_tested_at)}`,
        row.last_error ? h("div", { class: "small", style: { color: "var(--bad)" } }, row.last_error) : null) : null,
      admin ? form([
        field(row ? "Replace API key" : "API key", h("input", { type: "password", name: "api_key", required: true, minlength: 10, autocomplete: "off", spellcheck: "false" }), "Stored encrypted on the server; never sent back to the browser."),
        gem ? field("Model", h("select", { name: "model" }, (gem.allowed_models || []).map((m) => h("option", { value: m, selected: m === (row?.model || gem.default_model) }, m))),
          "Only models on the server's allowed list (GEMINI_ALLOWED_MODELS); DEVFACTORY never switches to another model.")
          : field("Model (optional)", h("input", { name: "model", value: row?.model || "", placeholder: "provider default" })),
      ], "Save key", async (d, f) => { await put(`/workspaces/${ws}/ai/providers/${name}`, d); f.reset(); toast("Key saved. Run the connection test.", "good"); refresh(); }) : null,
      gem ? h("div", { class: "small faint", style: { margin: "6px 0" } }, "Used by the AI Engineer (AI Agents). ",
        gem.key_present ? "A server key (GEMINI_API_KEY) is present: you can test without saving a workspace key. " : "No server key is set. ",
        "Free-tier use depends on the Google Cloud project of the key.") : null,
      h("div", { class: "row", style: { "margin-top": "10px" } }, test, remove));
  };
  return h("div", { class: "stack" },
    notice(p.mode === "ai" ? "good" : "warn", "Mode:", p.mode),
    admin ? null : notice("", "Only workspace owners and admins can manage provider keys."),
    h("div", { class: "grid two" }, p.supported.map(providerCard)),
    card("Planned providers", pad(h("p", { class: "muted" }, `${p.planned.join(", ")}: adapters are not implemented yet, so they cannot be configured. `,
      "Server-level keys (environment variables) present: ", ((p.server_environment || {}).providers || []).filter((x) => x.key_present).map((x) => x.name).join(", ") || "none", "."))));
}

// ------------------------------------------------------------------ workspace

async function workspace(ctx) {
  const { ws, state, reloadMe, refresh, go } = ctx;
  const w = await get(`/workspaces/${ws}`);
  const admin = ["owner", "admin"].includes(w.my_role);
  const roles = ["owner", "admin", "member", "viewer"];
  const roleSelect = (m) => {
    const s = h("select", { "aria-label": `Role of ${m.email}`, disabled: !admin }, roles.map((r) => h("option", { value: r, selected: r === m.role }, r)));
    s.addEventListener("change", async () => {
      const ok = await busy(null, async () => { await patch(`/workspaces/${ws}/members/${m.user_id}`, { role: s.value }); return true; });
      if (!ok) { s.value = m.role; return; }
      toast("Role changed.", "good"); await reloadMe(); refresh();
    });
    return s;
  };
  const removeBtn = (m) => {
    const self = m.user_id === state.me.id;
    if (!admin && !self) return "";
    const b = h("button", { class: "btn sm danger" }, self ? "Leave" : "Remove");
    b.addEventListener("click", async () => {
      if (!(await confirmDialog(self ? `Leave ${w.name}?` : `Remove ${m.email}?`, self ? "You lose access to this workspace." : "They lose access to this workspace and its repositories.", { confirmLabel: self ? "Leave" : "Remove", danger: true }))) return;
      await busy(b, async () => { await del(`/workspaces/${ws}/members/${m.user_id}`); toast("Done.", "good"); await reloadMe(); if (self) { localStorage.removeItem("df-ws"); go("dashboard"); location.reload(); } else refresh(); });
    });
    return b;
  };
  return h("div", { class: "stack" },
    card(`Members of ${w.name}`, table([{ label: "Name", render: (m) => h("span", null, m.display_name, h("div", { class: "small faint" }, m.email)) },
      { label: "Role", render: roleSelect }, { label: "", render: removeBtn }], w.members)),
    admin ? card("Add a member", pad(form([
      field("E-mail of an existing DEVFACTORY account", h("input", { type: "email", name: "email", required: true })),
      field("Role", h("select", { name: "role" }, ["member", "viewer", "admin"].concat(w.my_role === "owner" ? ["owner"] : []).map((r) => h("option", { value: r }, r)))),
    ], "Add member", async (d, f) => { await post(`/workspaces/${ws}/members`, d); f.reset(); toast("Member added.", "good"); refresh(); }),
    h("p", { class: "small faint", style: { "margin-top": "8px" } }, "E-mail invitations are not implemented: the person signs up first, then an admin adds them here."))) : null,
    card("Create another workspace", pad(form([field("Workspace name", h("input", { name: "name", required: true, maxlength: 80 }))], "Create workspace",
      async (d) => { const n = await post("/workspaces", d); localStorage.setItem("df-ws", n.id); await reloadMe(); toast(`Workspace ${n.name} created.`, "good"); location.hash = "#/dashboard"; location.reload(); }))));
}

async function plan({ ws }) {
  const u = await get(`/workspaces/${ws}/usage`);
  return h("div", { class: "stack" },
    notice("warn", "Billing is not implemented.", "Plans are planned tiers that set usage limits; there is no payment processing and no paid subscription."),
    card(`Current plan: ${u.plan}`, table([{ label: "Limit", key: "k" }, { label: "Value", num: true, key: "v" }],
      Object.entries(u.limits).map(([k, v]) => ({ k: k.replace(/_/g, " "), v: String(v) })))),
    h("p", { class: "small faint" }, "Usage details are in ", h("a", { href: "#/reports/usage" }, "Reports → Usage"), "."));
}
