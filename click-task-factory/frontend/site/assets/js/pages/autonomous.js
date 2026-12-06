// Autonomous Task Agent: Task automation using Ollama.
// Provides interface for submitting requirements, viewing plans, and monitoring execution.
import { get, post } from "../api.js";
import { h, mount, card, table, pill, ago, short, notice, empty, field, busy, toast, confirmDialog, pad, stat, fmtDate, num } from "../ui.js";
import { watchJob } from "./repos.js";

const STAGE_TONE = {
  new: "warn",
  analyzing: "accent",
  planned: "good",
  executing: "accent",
  validating: "accent",
  completed: "good",
  failed: "bad",
  cancelled: "bad",
};

function providerCard(st, { compact = false } = {}) {
  const p = st.provider;
  const conn = !p.configured ? pill("not set up", "warn") : p.connected ? pill("connected", "good") : pill("not tested", "warn");
  const rows = h("div", { class: "grid stats" },
    stat("Provider", "Ollama", "Local or self-hosted LLM"),
    stat("Model", h("span", { class: "mono", style: { "font-size": "15px" } }, p.model || "—"), "configured model"),
    stat("API URL", h("span", { class: "mono small" }, p.api_url || "http://localhost:11434"), "Ollama server endpoint"),
    stat("Connection", conn, p.last_error ? p.last_error : "run the status check"),
    stat("Allowed models", h("span", { class: "mono small" }, (p.allowed_models || []).slice(0, 3).join(", ") + "..."), "configured allowlist"));
  return card("Ollama status", h("div", { class: "stack", style: { padding: "14px 16px" } },
    p.ready ? null : notice("warn", "The Autonomous Agent cannot run yet.", p.last_error || "Check that Ollama is running and accessible"),
    compact ? null : rows,
    compact ? h("div", { class: "row" }, h("span", { class: "mono" }, p.model), conn) : null,
    h("div", { class: "small faint" }, "The autonomous agent uses Ollama for task automation. Configure OLLAMA_API_URL in .env if running on a different host.")),
  [h("a", { class: "btn sm", href: "#/settings/ai" }, "Settings → AI")]);
}

// ------------------------------------------------------------------ list + new session

export async function list({ ws, go }) {
  const [st, repos] = await Promise.all([
    get(`/workspaces/${ws}/autonomous/status`),
    get(`/workspaces/${ws}/repositories`),
  ]);
  const usable = (Array.isArray(repos) ? repos : repos.repositories || []).filter(
    (r) => r.status === "ready" && r.latest_index && r.latest_index.status === "ready"
  );
  const repoSel = h("select", { name: "repository_id", required: true },
    usable.map((r) => h("option", { value: r.id }, r.full_name)));
  const reqInput = h("textarea", {
    name: "requirements",
    placeholder: "Describe what you want the agent to do...",
    rows: 5,
    required: true,
    style: { width: "100%", "font-family": "monospace" },
  });
  const start = h("button", { class: "btn primary", type: "submit", disabled: !usable.length }, "Start autonomous task");
  const form = h("form", { class: "stack", style: { padding: "14px 16px" } },
    usable.length ? null : notice("warn", "No indexed repository.", "Import and index a repository in Repositories first."),
    field("Repository", repoSel, "The repository to work on"),
    field("Requirements", reqInput, "What should the agent do? (10-5000 characters)"),
    h("div", { class: "row" }, start));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    busy(start, async () => {
      const s = await post(`/workspaces/${ws}/autonomous/sessions`, {
        repository_id: Number(repoSel.value),
        requirements: reqInput.value.trim(),
      });
      go(`autonomous/${s.id}`);
    });
  });
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null,
      h("h1", null, "Autonomous Task Agent"),
      h("div", { class: "sub" }, "Task automation using Ollama. Analyses requirements, creates plans, and executes subtasks autonomously."))),
    providerCard(st),
    card("New autonomous task", form),
    card("How it works", pad(h("ol", { class: "small" },
      h("li", null, "You provide requirements for what you want to accomplish."),
      h("li", null, "The agent analyses the requirements and creates an execution plan with subtasks."),
      h("li", null, "Each subtask is executed autonomously (with human approval for risky operations)."),
      h("li", null, "The agent validates outputs and maintains an execution history."),
      h("li", null, "You can cancel at any time and review the full activity timeline.")))));
}

// ------------------------------------------------------------------ session page

export async function session(ctx) {
  const id = Number(ctx.params[0]);
  const [s, st] = await Promise.all([
    get(`/autonomous/sessions/${id}`),
    get(`/workspaces/${ctx.ws}/autonomous/status`),
  ]);
  const reload = () => ctx.refresh();
  const act = (btn, fn, msg) => busy(btn, async () => { await fn(); if (msg) toast(msg, "good"); reload(); });
  const button = (label, onclick, cls = "btn", disabled = false) => {
    const b = h("button", { class: cls, type: "button", disabled: disabled || !!s.active_job });
    b.textContent = label;
    b.addEventListener("click", () => onclick(b));
    return b;
  };
  const ready = st.provider.ready;

  const header = h("div", { class: "page-h" }, h("div", null,
    h("div", { class: "crumbs small" }, h("a", { href: "#/autonomous" }, "Autonomous Agent"), " / ", `session #${s.id}`),
    h("h1", null, s.title),
    h("div", { class: "sub" }, s.repository, " @ ", h("span", { class: "mono" }, short(s.base_commit)),
      " · ", pill(s.stage, STAGE_TONE[s.stage] || ""))));

  // running job
  let running = null;
  if (s.active_job) {
    const stop = button("Cancel", (b) => act(b, () => post(`/autonomous/sessions/${id}/cancel`), "Cancellation requested"), "btn danger sm");
    stop.disabled = false;
    running = card(`Running: ${s.active_job.kind}`, h("div", { style: { padding: "14px 16px" } },
      watchJob(s.active_job.id, () => reload())), [stop]);
  }

  return h("div", { class: "stack" }, header,
    ready ? null : providerCard(st, { compact: true }),
    running,
    planCard(s),
    activityCard(s));
}

function planCard(s) {
  const plan = s.plan || {};
  if (!plan.summary && s.stage === "new") {
    return null;
  }
  const subtasks = plan.subtasks || [];
  return card("Execution Plan", h("div", { class: "stack", style: { padding: "14px 16px" } },
    h("div", null, h("strong", null, "Summary:"), " ", plan.summary || "No summary"),
    subtasks.length ? h("div", null, h("strong", null, "Subtasks:"), " ", subtasks.length) : null,
    subtasks.length ? table([
      { label: "ID", key: "id" },
      { label: "Title", key: "title" },
      { label: "Status", render: (st) => pill(st.status || "pending", "warn") },
    ], subtasks, { emptyText: "No subtasks" }) : null,
    plan.risks && plan.risks.length ? h("div", null, h("strong", null, "Risks:"), " ", plan.risks.join(", ")) : null,
    plan.validation_criteria && plan.validation_criteria.length ? h("div", null, h("strong", null, "Validation:"), " ", plan.validation_criteria.join(", ")) : null));
}

function activityCard(s) {
  const steps = s.steps || [];
  if (!steps.length) {
    return card("Activity", empty("No activity yet"));
  }
  return card("Activity Timeline", h("div", { class: "stack", style: { padding: "14px 16px" } },
    steps.slice(0, 50).map((st) => h("div", { class: "row", style: { "align-items": "flex-start", "gap": "8px" } },
      h("span", { class: "faint small" }, ago(st.at)),
      pill(st.kind, st.role === "user" ? "accent" : st.role === "system" ? "warn" : ""),
      h("span", { class: st.role === "error" ? "bad" : "" }, st.content || st.kind),
      st.data && Object.keys(st.data).length ? h("span", { class: "mono small faint" }, JSON.stringify(st.data).slice(0, 100)) : null)),
    steps.length > 50 ? h("div", { class: "small faint" }, `... and ${steps.length - 50} more`) : null));
}
