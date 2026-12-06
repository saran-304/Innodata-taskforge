// Overview: real counts from the database, the state of the two things generation depends on, and the demo path.
import { get } from "../api.js";
import { h, card, table, pill, num, pad, stat, notice } from "../ui.js";

export async function overview({ ws, wsInfo, go }) {
  const o = await get(`/workspaces/${ws}/overview`);
  const t = o.tasks;
  const generated = t.by_source.generated || 0;
  const step = (n, title, text, done, link, label) => h("li", { class: done ? "done" : null },
    h("span", { class: `pill ${done ? "good" : ""}` }, done ? "done" : String(n)),
    h("div", { class: "grow" }, h("b", null, title), h("div", { class: "small muted" }, text)),
    link ? h("a", { class: `btn sm ${done ? "" : "primary"}`, href: link }, label) : null);
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("h1", null, "Overview"),
      h("div", { class: "sub" }, `${wsInfo.name} · every number is counted from this workspace's records`))),
    h("div", { class: "grid stats" },
      stat("Repositories", num(o.repositories.total), `${num(o.repositories.ready)} ready${o.repositories.importing ? ` · ${o.repositories.importing} importing` : ""}${o.repositories.error ? ` · ${o.repositories.error} failed` : ""}`),
      stat("Tasks", num(t.total), `${num(generated)} generated · ${num(t.by_source.builtin || 0)} built-in`),
      stat("Valid tasks", num(t.valid), "passed every check"),
      stat("Validation runs", num(o.validation_runs), `${num(o.generation_sessions)} generation session(s)`)),
    h("div", { class: "grid two" },
      card("Demo path", pad(h("ol", { class: "checklist" },
        step(1, "Import a repository", "A public Python repository with pytest tests, or the pinned pallets/click sample.", o.repositories.ready > 0, "#/repos?sample=1", "Try sample repository"),
        step(2, "Generate tasks", "Run the existing suite, analyse, pick candidates, generate. Needs Gemini and the Docker sandbox.", generated > 0, "#/generate", "Generate Tasks"),
        step(3, "Inspect validation", "NOP, Oracle, regression, repeat run, wrong-solution probes and duplicate check, per task.", o.validation_runs > 0, "#/validation", "Validation"),
        step(4, "Export", "Harbor packages, JSON and Markdown evidence.", (t.valid || 0) > 0, "#/exports", "Evidence & Exports")))),
      card("Readiness", pad(h("div", { class: "stack" },
        h("div", { class: "row" }, pill(o.sandbox.available ? "ready" : "unavailable", o.sandbox.available ? "good" : "bad"), h("b", null, "Test sandbox"), h("span", { class: "small muted" }, o.sandbox.detail)),
        h("div", { class: "row" }, pill(o.gemini.ready ? "ready" : "not ready", o.gemini.ready ? "good" : "warn"), h("b", null, "Gemini"),
          h("span", { class: "small muted" }, o.gemini.ready ? `model ${o.gemini.model}` : o.gemini.reason || "not configured"),
          o.gemini.ready ? null : h("a", { class: "small", href: "#/settings/ai" }, "Settings → AI providers")),
        o.sandbox.available ? null : notice("", "Without the sandbox,", "repositories can still be imported and explored, but no task can be validated. See INSTALLATION_GUIDE.md for Docker access."))))),
    card("Tasks by status", table([{ label: "Status", render: (r) => pill(r[0]) }, { label: "Tasks", num: true, render: (r) => num(r[1]) }],
      Object.entries(t.by_status).sort((a, b) => b[1] - a[1]), { emptyText: "No tasks yet." })),
    card("Recent validation runs", table([
      { label: "Run", render: (r) => h("span", { class: "mono small" }, r.run) },
      { label: "Repository", key: "repository" }, { label: "Engine", key: "engine" },
      { label: "When", render: (r) => h("span", { class: "small" }, r.generated_at) },
      { label: "Result", render: (r) => pill(r.all_valid ? "valid" : "invalid") },
    ], o.recent_runs, { emptyText: "No validation run yet.", onRow: () => go("validation") })));
}
