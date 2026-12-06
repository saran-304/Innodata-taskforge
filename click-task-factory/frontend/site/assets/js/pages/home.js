import { get } from "../api.js";
import { h, stat, card, table, pill, ago, notice, empty, num } from "../ui.js";

export async function dashboard({ ws, wsInfo, go }) {
  const [d, tasks, approvals] = await Promise.all([
    get(`/workspaces/${ws}/dashboard`),
    get(`/workspaces/${ws}/dev-tasks`),
    get(`/workspaces/${ws}/approvals`),
  ]);
  const m = d.metrics;
  const open = tasks.tasks.filter((t) => !["completed", "cancelled"].includes(t.status));
  const pending = approvals.filter((a) => a.status === "granted");
  const isAdmin = ["owner", "admin"].includes(wsInfo.role);

  const start = m.repositories === 0 ? card("Get started", h("div", { style: { padding: "4px 16px 16px" } },
    empty("No repositories in this workspace yet", "Import a public GitHub repository by URL, link a GitHub App installation for private repositories, or register the built-in Click task factory.",
      h("a", { class: "btn primary", href: "#/repos" }, "Import a repository"),
      h("a", { class: "btn", href: "#/settings/github" }, "Connect GitHub"),
      isAdmin ? h("a", { class: "btn", href: "#/factory" }, "Register the Click factory") : null))) : null;

  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("h1", null, "Dashboard"), h("div", { class: "sub" }, `${wsInfo.name} · every number below is counted from this workspace's records`))),
    start,
    h("div", { class: "grid stats" },
      stat("Repositories", num(m.repositories), `${num(m.repositories_analysed)} analysed`),
      stat("Open development tasks", num(open.length), `${num(tasks.tasks.length)} in total`),
      stat("Factory tasks", num(m.tasks), `${num(m.tasks_quality_accepted)} passed the quality gate`),
      stat("Harbor-validated tasks", num(m.validated_tasks), `${num(m.validation_runs)} validation runs`),
      stat("Failed validations", num(m.failed_validations)),
      stat("Jobs queued or running", num(m.jobs_running)),
      stat("Active approvals", num(pending.length), "remote write approvals not yet used")),
    d.benchmarks.available ? null : notice("", "Benchmark Center:", d.benchmarks.reason),
    h("div", { class: "grid two" },
      card("Recent activity", table([
        { label: "Action", render: (a) => h("span", { class: "mono" }, a.action) },
        { label: "By", render: (a) => a.by || "system" },
        { label: "When", render: (a) => ago(a.at) },
      ], d.recent_activity, { emptyText: "No activity yet." })),
      card("Recent jobs", table([
        { label: "Job", render: (j) => h("span", { class: "mono" }, j.kind) },
        { label: "Status", render: (j) => pill(j.status) },
        { label: "Started", render: (j) => ago(j.started_at || j.created_at) },
      ], d.recent_jobs, { emptyText: "No background jobs yet.", onRow: (j) => go(`reports/jobs?job=${j.id}`) }))),
    open.length ? card("Open development tasks", table([
      { label: "Task", render: (t) => h("span", null, h("span", { class: "faint mono" }, t.key, " "), t.title) },
      { label: "Repository", render: (t) => t.repository },
      { label: "Status", render: (t) => pill(t.status) },
      { label: "Priority", render: (t) => pill(t.priority, t.priority === "urgent" || t.priority === "high" ? "bad" : "") },
    ], open.slice(0, 8), { onRow: (t) => go(`task/${t.id}`) })) : null);
}
