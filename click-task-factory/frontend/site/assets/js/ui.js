// DOM helpers. Text is always set with textContent: repository content and API data never become markup.
export function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  if (attrs) {
    for (const [k, v] of Object.entries(attrs)) {
      if (v === undefined || v === null || v === false) continue;
      if (k === "class") el.className = v;
      else if (k === "style") Object.entries(v).forEach(([p, val]) => el.style.setProperty(p, val));
      else if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
      else if (k === "dataset") Object.assign(el.dataset, v);
      else if (v === true) el.setAttribute(k, "");
      else el.setAttribute(k, String(v));
    }
  }
  append(el, children);
  return el;
}

function append(el, children) {
  for (const c of children.flat(Infinity)) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
}

export function mount(target, ...children) { target.replaceChildren(); append(target, children); return target; }

export const fmtDate = (s) => (s ? new Date(s).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" }) : "—");
export const ago = (s) => {
  if (!s) return "—";
  const sec = Math.round((Date.now() - new Date(s).getTime()) / 1000);
  if (sec < 60) return "just now";
  if (sec < 3600) return `${Math.floor(sec / 60)} min ago`;
  if (sec < 86400) return `${Math.floor(sec / 3600)} h ago`;
  return `${Math.floor(sec / 86400)} d ago`;
};
export const short = (sha) => (sha ? sha.slice(0, 10) : "—");
export const bytes = (n) => (n == null ? "—" : n < 1024 ? `${n} B` : n < 1048576 ? `${(n / 1024).toFixed(1)} KB` : `${(n / 1048576).toFixed(1)} MB`);
export const num = (n) => (n == null ? "—" : Number(n).toLocaleString());

const TONES = {
  good: ["succeeded", "ready", "validated", "active", "passed", "completed", "granted", "quality_accepted", "connected", "valid"],
  warn: ["queued", "running", "cloning", "pending", "in_progress", "testing", "review", "needs_approval", "suspended", "interrupted", "medium", "used", "planned"],
  bad: ["failed", "error", "quality_rejected", "removed", "revoked", "expired", "high", "cancelled", "invalid"],
  accent: ["ai_running", "ready_", "backlog"],
};
export function pill(text, tone) {
  const t = tone || Object.keys(TONES).find((k) => TONES[k].includes(String(text))) || "";
  return h("span", { class: `pill ${t}` }, String(text).replace(/_/g, " "));
}

export function notice(kind, title, ...body) { return h("div", { class: `notice ${kind || ""}` }, title ? h("b", null, title, " ") : null, ...body); }
export function card(title, body, actions) {
  return h("section", { class: "card flush" }, title ? h("div", { class: "card-h" }, h("h2", null, title), h("div", { class: "right row" }, actions)) : null,
    h("div", { class: "card-b" }, body));
}
export function pad(...children) { return h("div", { style: { padding: "14px 16px" } }, ...children); }
export function empty(title, text, ...actions) { return h("div", { class: "empty" }, h("b", null, title), h("p", null, text), actions.length ? h("div", { class: "row", style: { "justify-content": "center" } }, actions) : null); }
export function loading(text = "Loading…") { return h("div", { class: "loading", role: "status" }, text); }

export function table(columns, rows, { onRow, emptyText = "Nothing here yet." } = {}) {
  if (!rows.length) return h("div", { class: "empty" }, emptyText);
  return h("div", { class: "table-wrap" }, h("table", { class: "t" },
    h("thead", null, h("tr", null, columns.map((c) => h("th", { class: c.num ? "num" : null }, c.label)))),
    h("tbody", null, rows.map((r) => h("tr", { class: onRow ? "link" : null, onclick: onRow ? () => onRow(r) : null },
      columns.map((c) => h("td", { class: c.num ? "num" : null }, c.render ? c.render(r) : r[c.key])))))));
}

export function stat(label, value, sub) { return h("div", { class: "card stat" }, h("div", { class: "k" }, label), h("div", { class: "v" }, value), sub ? h("div", { class: "d" }, sub) : null); }

export function bars(rows, { label, value, display }) {
  const max = Math.max(...rows.map(value), 0) || 1;
  return h("div", { class: "bars" }, rows.map((r) => {
    const v = value(r);
    return h("div", { class: "bar-row", title: `${label(r)}: ${display(r)}` },
      h("span", { class: "mono" }, label(r)),
      h("div", { class: "bar-track" }, h("div", { class: "bar-fill", style: { width: `${Math.max(1, (v / max) * 100)}%` } })),
      h("span", { class: "num muted" }, display(r)));
  }));
}

let toastBox;
export function toast(text, kind = "") {
  toastBox = toastBox || document.body.appendChild(h("div", { class: "toasts", role: "status", "aria-live": "polite" }));
  const t = toastBox.appendChild(h("div", { class: `toast ${kind}` }, text));
  setTimeout(() => t.remove(), kind === "bad" ? 8000 : 4000);
}

export function confirmDialog(title, text, { confirmLabel = "Confirm", danger = false, typed } = {}) {
  return new Promise((resolve) => {
    const input = typed ? h("input", { placeholder: typed, "aria-label": `Type ${typed} to confirm` }) : null;
    const ok = h("button", { class: `btn ${danger ? "danger" : "primary"}`, type: "button" }, confirmLabel);
    const dlg = h("dialog", null, h("h2", null, title), h("p", { class: "muted" }, text),
      typed ? h("p", { class: "small muted" }, "Type ", h("code", null, typed), " to confirm.") : null, input,
      h("div", { class: "row", style: { "margin-top": "16px", "justify-content": "flex-end" } },
        h("button", { class: "btn", type: "button", onclick: () => { dlg.close(); resolve(false); } }, "Cancel"), ok));
    if (typed) { ok.disabled = true; input.addEventListener("input", () => { ok.disabled = input.value !== typed; }); }
    ok.addEventListener("click", () => { dlg.close(); resolve(true); });
    dlg.addEventListener("close", () => { dlg.remove(); resolve(false); });
    document.body.append(dlg); dlg.showModal();
  });
}

/** Run an async action from a button: disables it, reports errors as toasts. */
export async function busy(btn, fn) {
  const label = btn ? btn.textContent : "";
  if (btn) { btn.disabled = true; btn.textContent = "Working…"; }
  try { return await fn(); } catch (e) { toast(e.message || String(e), "bad"); return undefined; }
  finally { if (btn) { btn.disabled = false; btn.textContent = label; } }
}

export function formData(form) { return Object.fromEntries(new FormData(form).entries()); }
export function field(label, input, hint) { return h("label", { class: "field" }, h("span", null, label), input, hint ? h("div", { class: "small faint" }, hint) : null); }
