// Generate Tasks: the 11-step task factory for imported Python/pytest repositories.
// Every step is a server job or a person's decision; every verdict shown comes from the server's sandbox runs.
import { get, post } from "../api.js";
import { h, mount, card, table, pill, ago, short, num, notice, empty, busy, toast, pad, field } from "../ui.js";
import { watchJob } from "./repos.js";

export const GATES = [
  ["static", "Static checks"], ["nop", "NOP"], ["oracle", "Oracle"], ["regression", "Regression"],
  ["deterministic", "Repeat run"], ["wrong_solutions", "Wrong solutions"], ["duplicate", "Duplicate"],
];

export function gatePills(gates) {
  return h("div", { class: "row", style: { gap: "4px" } }, GATES.map(([k, label]) => {
    const st = (gates || {})[k] || "not_run";
    const tone = st === "passed" || st === "not_applicable" ? "good" : st === "failed" || st === "error" ? "bad" : "";
    return h("span", { class: `pill ${tone}`, title: `${label}: ${st.replace(/_/g, " ")}` }, label);
  }));
}

function prereqs(st) {
  const out = [];
  if (!st.sandbox.available) out.push(notice("bad", "The test sandbox is not available:", st.sandbox.detail,
    ". Tasks cannot be validated without Docker. With Docker Compose, start the stack with the sandbox override (see INSTALLATION_GUIDE.md)."));
  if (!st.provider.ready) out.push(notice("warn", "Gemini is not ready:", st.provider.reason || "run the connection test",
    ". Steps 1–2 work without it; analysis, discovery and generation need it. ", h("a", { href: "#/settings/ai" }, "Open Settings → AI providers")));
  return out;
}

// ------------------------------------------------------------------ list + start

export async function list({ ws, go, query }) {
  const [sessions, repos, st] = await Promise.all([get(`/workspaces/${ws}/factory/sessions`), get(`/workspaces/${ws}/repositories`),
    get(`/workspaces/${ws}/factory/status`)]);
  const ready = repos.filter((r) => r.status === "ready" && r.source !== "builtin" && r.latest_index && r.latest_index.status === "ready");
  const sel = h("select", { name: "repository_id", "aria-label": "Repository", required: true },
    ready.map((r) => h("option", { value: r.id, selected: String(r.id) === query.repo }, `${r.full_name} (${r.default_branch || "default branch"})`)));
  const ref = h("input", { name: "ref", placeholder: "branch, tag or commit (default: the latest indexed commit)", "aria-label": "Starting commit", class: "grow" });
  const btn = h("button", { class: "btn primary", type: "submit", disabled: !ready.length }, "Start");
  const form = h("form", { class: "row" }, sel, ref, btn);
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    busy(btn, async () => {
      const s = await post(`/workspaces/${ws}/factory/sessions`, { repository_id: Number(sel.value), ref: ref.value.trim() });
      go(`generate/${s.id}`);
    });
  });
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("h1", null, "Generate Tasks"),
      h("div", { class: "sub" }, "Turn a real repository into coding tasks: specification, reference implementation, feature tests and regression tests, validated in an isolated sandbox."))),
    prereqs(st),
    card("1. Choose a repository and starting commit", pad(ready.length ? form
      : empty("No indexed repository yet", "Import a public Python repository (or the sample) and wait for indexing to finish.",
        h("a", { class: "btn primary", href: "#/repos?sample=1" }, "Try sample repository"), h("a", { class: "btn", href: "#/repos" }, "Import a repository")),
    h("p", { class: "small faint", style: { "margin-top": "8px" } }, `Supported: ${st.supports.join(", ")}. The starting commit must be indexed.`))),
    card("How a task is made", pad(h("ol", { class: "flow" }, st.workflow.map(([, label]) => h("li", null, label))),
      h("p", { class: "small muted" }, `A task is VALID only when every check passes in the server's own sandbox runs (network disabled). The model's own claims are never used as evidence. A failed task can go back to the model ${st.repairs} time(s) with the server's report; the checks never change.`))),
    card(`Sessions (${sessions.sessions.length})`, table([
      { label: "Repository", render: (s) => h("span", null, h("b", null, s.repository), " @ ", h("span", { class: "mono" }, short(s.base_commit))) },
      { label: "Stage", render: (s) => pill(s.stage) },
      { label: "Tasks", num: true, render: (s) => `${s.task_counts.valid} valid / ${s.task_counts.total}` },
      { label: "Running", render: (s) => s.active_job ? pill("running") : "—" },
      { label: "Updated", render: (s) => ago(s.updated_at) },
    ], sessions.sessions, { onRow: (s) => go(`generate/${s.id}`), emptyText: "No task-generation sessions yet." })));
}

// ------------------------------------------------------------------ session (the 11 steps)

function stepStates(s) {
  const env = s.environment;
  const job = s.active_job ? s.active_job.kind : "";
  const tasks = s.tasks || [];
  const last = (t) => (t.attempts && t.attempts.length ? t.attempts[t.attempts.length - 1].gates : null);
  const gateState = (keys) => {
    const done = tasks.map(last).filter(Boolean);
    if (!done.length) return job === "factory.generate" ? "running" : "todo";
    const ok = done.filter((g) => keys.every((k) => ["passed", "not_applicable"].includes(g[k]))).length;
    return ok === done.length ? "done" : ok ? "partial" : "failed";
  };
  return {
    repository: "done",
    environment: job === "factory.baseline" ? "running" : env ? (env.usable ? "done" : "failed") : "todo",
    analyse: job === "agent.analyse" ? "running" : s.analysis && s.analysis.summary ? "done" : "todo",
    discover: job === "factory.discover" ? "running" : (s.candidates || []).length ? "done" : "todo",
    select: tasks.length ? "done" : (s.candidates || []).length ? "current" : "todo",
    generate: job === "factory.generate" ? "running" : tasks.length ? (tasks.some((t) => t.status === "failed") ? "partial" : "done") : "todo",
    static: gateState(["static"]), nop: gateState(["nop"]), oracle: gateState(["oracle", "regression", "deterministic"]),
    wrong_solutions: gateState(["wrong_solutions", "duplicate"]),
    package: tasks.some((t) => t.has_package) ? "done" : tasks.length ? "failed" : "todo",
  };
}

const STEP_TONE = { done: "good", running: "warn", failed: "bad", partial: "warn", current: "accent", todo: "" };

export async function session(ctx) {
  const id = Number(ctx.params[0]);
  const [s, st] = await Promise.all([get(`/factory/sessions/${id}`), get(`/workspaces/${ctx.ws}/factory/status`)]);
  const reload = () => ctx.refresh();
  const act = (btn, fn, msg) => busy(btn, async () => { await fn(); if (msg) toast(msg, "good"); reload(); });
  const busyNow = !!s.active_job;
  const button = (label, onclick, cls = "btn", disabled = false) => {
    const b = h("button", { class: cls, type: "button", disabled: disabled || busyNow }, label);
    b.addEventListener("click", () => onclick(b)); return b;
  };
  const run = (action, label) => (b) => act(b, () => post(`/factory/sessions/${id}/run/${action}`), `${label} started`);
  const states = stepStates(s);
  const ready = st.provider.ready;

  const header = h("div", { class: "page-h" }, h("div", null,
    h("div", { class: "crumbs" }, h("a", { href: "#/generate" }, "Generate Tasks"), " / ", `session #${s.id}`),
    h("h1", null, s.repository),
    h("div", { class: "sub" }, "starting commit ", h("span", { class: "mono" }, short(s.base_commit)), " · ", pill(s.stage),
      ` · model ${s.model || "—"} · ${num(s.tokens.input)} in / ${num(s.tokens.output)} out tokens`)));

  const stepper = h("ol", { class: "stepper", "aria-label": "Workflow" }, s.workflow.map(([k, label], i) =>
    h("li", { class: `st-${states[k] || "todo"}` }, h("span", { class: `pill ${STEP_TONE[states[k]] || ""}` }, String(i + 1)),
      h("span", null, label), h("span", { class: "small faint" }, (states[k] || "todo").replace("todo", "not started")))));

  let running = null;
  if (s.active_job) {
    const stop = h("button", { class: "btn danger sm", type: "button" }, "Cancel");
    stop.addEventListener("click", () => act(stop, () => post(`/factory/sessions/${id}/cancel`), "Cancellation requested"));
    running = card(`Running: ${s.active_job.kind}`, pad(watchJob(s.active_job.id, () => reload())), [stop]);
  }
  const lastJob = (s.jobs || [])[0];
  const lastFail = !s.active_job && lastJob && ["failed", "cancelled", "interrupted"].includes(lastJob.status)
    ? notice(lastJob.status === "failed" ? "bad" : "warn", `Last step (${lastJob.kind}) ${lastJob.status}:`, lastJob.error || "") : null;

  // next action
  let next;
  const envOk = s.environment && s.environment.usable;
  if (!envOk) next = [h("p", null, "Run the repository's existing test suite at the starting commit in the sandbox. This records which tests pass before any change (the regression baseline). No AI is used."),
    button(s.environment ? "Run the test suite again" : "Run the existing test suite", run("environment", "Test environment"), "btn primary", !st.sandbox.available)];
  else if (!(s.analysis && s.analysis.summary)) next = [h("p", null, "Gemini reads the repository through read-only tools and summarises its architecture."),
    button("Analyse repository", run("analyse", "Analysis"), "btn primary", !ready)];
  else if (!(s.candidates || []).length) next = [h("p", null, "Gemini proposes 3–8 varied task candidates, each grounded in files that exist at the starting commit."),
    button("Discover task candidates", run("discover", "Discovery"), "btn primary", !ready)];
  else next = [h("p", null, "Select up to 5 candidates below and generate them. Each is generated in its own isolated clone and validated by the server."),
    button("Discover more candidates", run("discover", "Discovery"), "btn", !ready)];

  return h("div", { class: "stack" }, header, prereqs(st), stepper, running, lastFail,
    card("Next step", pad(h("div", { class: "stack" }, next))),
    environmentCard(s), analysisCard(s), candidatesCard(s, { id, act, busyNow, ready }), tasksCard(s, ctx.go), activityCard(s));
}

function environmentCard(s) {
  const e = s.environment;
  if (!e) return null;
  const counts = Object.entries(e.counts || {}).map(([k, v]) => `${v} ${k}`).join(", ") || "—";
  return card("2. Test environment (starting commit)", pad(h("div", { class: "stack" },
    h("div", { class: "row" }, pill(e.usable ? "ready" : "failed"), h("span", null, `Existing suite: ${e.status} · ${counts} · ${e.test_count} tests · ${e.duration_s} s`)),
    e.reason ? notice("bad", "Reason:", e.reason) : null,
    h("dl", { class: "kv" },
      h("dt", null, "Command"), h("dd", { class: "mono" }, e.command || "—"),
      h("dt", null, "Sandbox"), h("dd", null, `${e.image} · network ${e.network} · ${e.limits ? `${e.limits.cpus} CPU, ${e.limits.memory} memory, ${e.limits.timeout_s} s timeout` : ""}`),
      h("dt", null, "Dependencies"), h("dd", null, (e.requirements || []).join(", ") || "—",
        e.install && (e.install.failed || []).length ? h("div", { class: "small", style: { color: "var(--bad)" } }, "Not installable as wheels: ", e.install.failed.map((f) => f.requirement).join(", ")) : null),
      h("dt", null, "Ran"), h("dd", null, ago(e.ran_at))),
    (e.not_passing || []).length ? h("details", null, h("summary", null, `${e.not_passing.length} test(s) not passing at the starting commit (excluded from the regression set)`),
      h("ul", { class: "mono small" }, e.not_passing.map((t) => h("li", null, t)))) : null,
    e.output_tail ? h("details", null, h("summary", null, "Sandbox output"), h("pre", { class: "log" }, e.output_tail)) : null)));
}

function analysisCard(s) {
  const a = s.analysis || {};
  if (!a.summary) return null;
  return card("3. Repository analysis (Gemini, evidence-checked)", pad(h("div", { class: "stack" },
    h("p", { style: { "white-space": "pre-wrap" } }, a.summary),
    a.architecture ? h("details", null, h("summary", null, "Architecture"), h("p", { class: "muted", style: { "white-space": "pre-wrap" } }, a.architecture)) : null,
    (a.findings || []).length ? h("details", null, h("summary", null, `${a.findings.length} finding(s)`),
      h("ul", null, a.findings.map((f) => h("li", null, pill(f.severity), " ", f.title, " ", h("span", { class: "mono faint small" }, (f.evidence || []).map((e) => e.path + (e.line ? `:${e.line}` : "")).join(", ")))))) : null)));
}

function candidatesCard(s, { id, act, busyNow, ready }) {
  const cands = s.candidates || [];
  if (!cands.length && !(s.analysis && s.analysis.summary)) return null;
  const generated = new Set((s.tasks || []).map((t) => t.candidate_id));
  const chosen = new Set();
  const count = h("span", null, "0 selected");
  const gen = h("button", { class: "btn primary", type: "button", disabled: true }, "Generate selected");
  const sync = () => { count.textContent = `${chosen.size} selected`; gen.disabled = busyNow || !ready || chosen.size === 0 || chosen.size > 5; };
  gen.addEventListener("click", () => act(gen, () => post(`/factory/sessions/${id}/generate`, { candidate_ids: [...chosen] }), "Generation started"));
  const rows = cands.map((c) => {
    const box = h("input", { type: "checkbox", "aria-label": `Select ${c.title}`, disabled: busyNow });
    box.addEventListener("change", () => { box.checked ? chosen.add(c.id) : chosen.delete(c.id); sync(); });
    return h("label", { class: "cand" }, box, h("div", { class: "grow" },
      h("div", { class: "row" }, h("b", null, c.title), pill(c.category, "accent"), pill(c.difficulty), generated.has(c.id) ? pill("generated", "good") : null,
        c.by ? h("span", { class: "small faint" }, `added by ${c.by}`) : null),
      h("p", { class: "muted", style: { margin: "4px 0" } }, c.summary),
      c.testability ? h("div", { class: "small faint" }, "How it is tested: ", c.testability) : null,
      (c.evidence || []).length ? h("div", { class: "small mono faint" }, c.evidence.map((e) => e.path + (e.line ? `:${e.line}` : "")).join(" · ")) : null));
  });
  const title = h("input", { name: "title", placeholder: "Task title", required: true, minlength: 5 });
  const summary = h("textarea", { name: "summary", placeholder: "What should the solver build or fix? (at least 20 characters)", required: true, minlength: 20 });
  const cat = h("select", { name: "category" }, ["feature", "bugfix", "enhancement", "validation", "error-handling", "api", "refactor", "performance"].map((x) => h("option", null, x)));
  const add = h("button", { class: "btn", type: "submit", disabled: busyNow }, "Add candidate");
  const form = h("form", { class: "stack" }, field("Title", title), field("Description", summary), field("Category", cat), add);
  form.addEventListener("submit", (ev) => { ev.preventDefault(); act(add, () => post(`/factory/sessions/${id}/candidates`, { title: title.value, summary: summary.value, category: cat.value }), "Candidate added"); });
  return card("4–5. Task candidates", pad(h("div", { class: "stack" },
    cands.length ? h("div", { class: "cands" }, rows) : empty("No candidates yet", "Run discovery, or describe a task of your own below."),
    h("div", { class: "row" }, gen, count, h("span", { class: "small faint" }, "At most 5 per run. Generation uses several Gemini requests per task.")),
    h("details", null, h("summary", null, "Describe a task of your own"), h("div", { style: { "margin-top": "10px" } }, form)))));
}

function tasksCard(s, go) {
  const tasks = s.tasks || [];
  if (!tasks.length) return null;
  return card("6–11. Generated tasks and server validation", table([
    { label: "Task", render: (t) => h("span", null, h("b", null, t.title), h("div", { class: "small faint mono" }, t.slug)) },
    { label: "Status", render: (t) => pill(t.status) },
    { label: "Checks (latest attempt)", render: (t) => t.attempts.length ? gatePills(t.attempts[t.attempts.length - 1].gates) : h("span", { class: "small faint" }, t.error || "—") },
    { label: "Attempts", num: true, render: (t) => t.attempts.length },
    { label: "Package", render: (t) => t.has_package ? pill("ready", "good") : "—" },
  ], tasks, { onRow: (t) => go(`ftask/${t.id}`) }));
}

function activityCard(s) {
  const steps = (s.steps || []).slice().reverse().slice(0, 120);
  return card("Activity (server record)", h("div", { style: { "max-height": "420px", overflow: "auto" } }, table([
    { label: "When", render: (x) => h("span", { class: "small" }, ago(x.at)) },
    { label: "Kind", render: (x) => pill(x.kind, x.kind === "error" ? "bad" : x.kind === "test" ? "accent" : "") },
    { label: "Detail", render: (x) => h("span", { class: x.kind === "tool_call" ? "mono small" : "small" }, x.content) },
  ], steps, { emptyText: "No activity yet." })));
}
