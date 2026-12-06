import { get, post } from "../api.js";
import { h, card, table, pill, ago, fmtDate, notice, pad, busy, toast, num } from "../ui.js";
import { watchJob } from "./repos.js";

const TABS = [["jobs", "Jobs"], ["audit", "Audit log"], ["usage", "Usage"], ["exports", "Exports"]];

export async function reports(ctx) {
  const tab = ctx.params[0] || "jobs";
  const isAdmin = ["owner", "admin"].includes(ctx.wsInfo.role);
  const nav = h("div", { class: "tabs", role: "tablist" }, TABS.map(([k, label]) =>
    h("a", { href: `#/reports/${k}`, role: "tab", class: k === tab ? "active" : null, "aria-selected": k === tab ? "true" : "false" }, label)));
  const body = await ({ jobs, audit, usage, exports }[tab] || jobs)(ctx, isAdmin);
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("h1", null, "Reports"), h("div", { class: "sub" }, "Background jobs, audit trail and usage, read from this workspace's records."))),
    nav, body);
}

async function jobs({ ws, query, go, refresh }) {
  const rows = await get(`/workspaces/${ws}/jobs`);
  let detail = null;
  if (query.job) {
    const j = await get(`/jobs/${encodeURIComponent(query.job)}`);
    const retry = ["failed", "interrupted"].includes(j.status) ? h("button", { class: "btn sm" }, "Retry") : null;
    retry && retry.addEventListener("click", () => busy(retry, async () => {
      const n = await post(`/jobs/${j.id}/retry`); toast("Job queued again.", "good"); go(`reports/jobs?job=${n.id}`);
    }));
    detail = card(`Job ${j.kind}`, pad(h("div", { class: "stack" },
      h("div", { class: "row small" }, pill(j.status), `attempts ${j.attempts}`, `created ${fmtDate(j.created_at)}`, j.finished_at ? `finished ${fmtDate(j.finished_at)}` : null),
      j.error ? notice("bad", "Error:", j.error) : null,
      ["queued", "running"].includes(j.status) ? watchJob(j.id, () => refresh()) : h("pre", { class: "log" }, j.log || "(no log output)"))),
    [retry, h("a", { class: "btn sm ghost", href: "#/reports/jobs" }, "Close")]);
  }
  return h("div", { class: "stack" }, detail,
    card("Recent jobs (last 100)", table([{ label: "Kind", render: (j) => h("span", { class: "mono" }, j.kind) },
      { label: "Target", render: (j) => h("span", { class: "small faint" }, j.params.full_name || j.params.repository_id || "—") },
      { label: "Status", render: (j) => pill(j.status) }, { label: "Attempts", num: true, key: "attempts" },
      { label: "Created", render: (j) => ago(j.created_at) }, { label: "Finished", render: (j) => ago(j.finished_at) }],
    rows, { onRow: (j) => go(`reports/jobs?job=${j.id}`), emptyText: "No background jobs in this workspace yet." })));
}

async function audit({ ws }, isAdmin) {
  if (!isAdmin) return notice("", "The audit log is visible to workspace owners and admins.");
  const rows = await get(`/workspaces/${ws}/audit?limit=200`);
  return card("Audit log (latest 200)", table([{ label: "When", render: (a) => fmtDate(a.at) },
    { label: "Action", render: (a) => h("span", { class: "mono" }, a.action) }, { label: "By", render: (a) => a.by || "system" },
    { label: "Target", render: (a) => a.target_type ? `${a.target_type} ${a.target_id ?? ""}` : "—" },
    { label: "Details", render: (a) => h("span", { class: "small faint mono" }, a.details && Object.keys(a.details).length ? JSON.stringify(a.details) : "") }],
  rows, { emptyText: "No audit events." }));
}

async function usage({ ws }) {
  const u = await get(`/workspaces/${ws}/usage`);
  return h("div", { class: "stack" },
    notice("", "Billing:", u.billing),
    card(`Plan: ${u.plan}`, table([{ label: "Limit", key: "k" }, { label: "Value", num: true, render: (r) => num(r.v) }],
      [{ k: "repositories (in use)", v: u.repositories }, ...Object.entries(u.limits).map(([k, v]) => ({ k: k.replace(/_/g, " "), v }))])),
    card("Recorded usage", table([{ label: "Kind", render: (r) => h("span", { class: "mono" }, r.kind) }, { label: "Quantity", num: true, render: (r) => num(r.quantity) },
      { label: "Events", num: true, render: (r) => num(r.events) }], u.usage, { emptyText: "No usage recorded yet." })));
}

async function exports() {
  return card("Exports", pad(h("div", { class: "stack" },
    h("p", null, "Harbor task packages and the submission archive for the built-in Click factory are exported from the factory dashboard (Export stage)."),
    h("div", { class: "row" }, h("a", { class: "btn", href: "/factory" }, "Open the factory dashboard")),
    h("p", { class: "small faint" }, "Report exports for imported repositories (PDF/Markdown) are not implemented yet."))));
}
