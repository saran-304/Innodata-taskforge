// AI Engineer: sessions, workflow stages, approvals, diffs, server test runs, chat and activity.
// Everything shown comes from the API; nothing here simulates progress or results.
import { get, post } from "../api.js";
import { h, mount, card, table, pill, ago, short, notice, empty, field, busy, toast, confirmDialog, pad, stat, fmtDate, num } from "../ui.js";
import { watchJob } from "./repos.js";

const FLOW = [
  ["new", "Repository"], ["analysed", "Analysis"], ["discovered", "Features"], ["planned", "Plan"],
  ["plan_approved", "Plan approved"], ["implemented", "Code + tests"], ["change_approved", "Change approved"],
  ["committed", "Committed"], ["pushed", "Pushed"], ["pr_opened", "Pull request"],
];
const STAGE_INDEX = Object.fromEntries(FLOW.map(([k], i) => [k, i]));
STAGE_INDEX.change_rejected = STAGE_INDEX.implemented;
STAGE_INDEX.closed = -1;

const sevTone = (s) => ({ critical: "bad", high: "bad", medium: "warn", low: "" }[s] || "");

function providerCard(st, { compact = false } = {}) {
  const p = st.provider;
  const conn = !p.configured ? pill("not set up", "warn") : p.connected ? pill("connected", "good") : pill(p.last_tested_at ? "test failed" : "not tested", p.last_tested_at ? "bad" : "warn");
  const rows = h("div", { class: "grid stats" },
    stat("Provider", "Gemini", "Google Gen AI SDK"),
    stat("Model", h("span", { class: "mono", style: { "font-size": "15px" } }, p.model || "—"), "configured model only, no fallback"),
    stat("Connection", conn, p.last_tested_at ? `tested ${ago(p.last_tested_at)}` : "run the test in Settings → AI"),
    stat("Key", p.key_source ? (p.key_source === "server" ? "Server" : "Workspace") : "None",
      p.key_source === "workspace" ? "stored encrypted on the server" : p.server_key_present ? "GEMINI_API_KEY is set" : "no server key"),
    stat("Test sandbox", st.sandbox.available ? pill("available", "good") : pill("unavailable", "bad"), st.sandbox.detail));
  return card("Gemini and sandbox status", h("div", { class: "stack", style: { padding: "14px 16px" } },
    p.ready ? null : notice("warn", "The AI Engineer cannot run yet.", p.reason || ""),
    p.last_error ? notice("bad", "Last Gemini error:", p.last_error) : null,
    compact ? null : rows,
    compact ? h("div", { class: "row" }, h("span", null, "Gemini ", h("span", { class: "mono" }, p.model)), conn,
      st.sandbox.available ? pill("sandbox ok", "good") : pill("sandbox unavailable", "bad")) : null,
    st.sandbox.available ? null : notice("warn", "Tests cannot run.", "Without Docker on the worker, test runs are reported as not run; nothing is marked as passed."),
    h("div", { class: "small faint" }, "Free-tier use depends on the Google Cloud project of the key. DEVFACTORY only calls the configured model from the allowed list (",
      (p.allowed_models || []).join(", "), ") and never switches to another model or retries quota errors.")),
  [h("a", { class: "btn sm", href: "#/settings/ai" }, "Settings → AI")]);
}

// ------------------------------------------------------------------ list + new session

export async function list({ ws, go }) {
  const [st, sessions, repos] = await Promise.all([get(`/workspaces/${ws}/agent/status`), get(`/workspaces/${ws}/agent/sessions`),
    get(`/workspaces/${ws}/repositories`)]);
  const usable = (Array.isArray(repos) ? repos : repos.repositories || []).filter((r) => r.status === "ready" && r.latest_index && r.latest_index.status === "ready");
  const repoSel = h("select", { name: "repository_id", required: true }, usable.map((r) => h("option", { value: r.id }, r.full_name)));
  const ref = h("input", { name: "ref", placeholder: "default branch", class: "mono" });
  const title = h("input", { name: "title", placeholder: "optional" });
  const start = h("button", { class: "btn primary", type: "submit", disabled: !usable.length }, "Start session");
  const form = h("form", { class: "stack", style: { padding: "14px 16px" } },
    usable.length ? null : notice("warn", "No indexed repository.", "Import and index a repository in Repositories first."),
    h("div", { class: "row" }, field("Repository", repoSel), field("Branch or commit", ref, "must be indexed"), field("Title", title)),
    h("div", { class: "row" }, start));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    busy(start, async () => {
      const s = await post(`/workspaces/${ws}/agent/sessions`, { repository_id: Number(repoSel.value), ref: ref.value.trim(), title: title.value.trim() });
      go(`agent/${s.id}`);
    });
  });
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("h1", null, "AI Agents · AI Engineer"),
      h("div", { class: "sub" }, "Analyses a repository, proposes features, plans, writes code in an isolated branch and runs the tests. People approve every step that reaches the repository."))),
    providerCard(st),
    card("New AI Engineer session", form),
    card("Sessions", table([{ label: "Session", render: (s) => h("span", null, h("span", { class: "faint mono" }, `#${s.id} `), s.title) },
      { label: "Repository", key: "repository" }, { label: "Stage", render: (s) => pill(s.stage, stageTone(s.stage)) },
      { label: "Running", render: (s) => s.active_job ? pill(s.active_job.status) : "" }, { label: "Model", render: (s) => h("span", { class: "mono small" }, s.model) },
      { label: "Updated", render: (s) => ago(s.updated_at) }], sessions.sessions, { onRow: (s) => go(`agent/${s.id}`), emptyText: "No sessions yet." })),
    card("How it works", pad(h("ol", { class: "small" },
      h("li", null, "Analysis and feature discovery read the indexed commit through typed tools; every finding and suggestion must cite files that exist."),
      h("li", null, "You choose a suggestion (or describe your own request); the AI writes a plan; you approve it, which creates a Task Manager task."),
      h("li", null, "The AI edits a separate clone on a devfactory/ai-… branch. The repository mirror and the default branch are never written."),
      h("li", null, "The server runs the tests itself in a Docker sandbox without network, before and after the change, and shows the real output."),
      h("li", null, "You approve or reject the exact diff. Committing, pushing and opening a pull request each need your explicit action; push and pull requests also need an approval and GitHub App write permission.")))));
}

const stageTone = (s) => (["pr_opened", "pushed", "committed", "change_approved"].includes(s) ? "good" : s === "change_rejected" || s === "closed" ? "bad" : "warn");

// ------------------------------------------------------------------ session page

export async function session(ctx) {
  const id = Number(ctx.params[0]);
  const [s, st] = await Promise.all([get(`/agent/sessions/${id}`), get(`/workspaces/${ctx.ws}/agent/status`)]);
  const reload = () => ctx.refresh();
  const act = (btn, fn, msg) => busy(btn, async () => { await fn(); if (msg) toast(msg, "good"); reload(); });
  const run = (action, body) => (btn) => act(btn, () => post(`/agent/sessions/${id}/run/${action}`, body), `${action} started`);
  const button = (label, onclick, cls = "btn", disabled = false) => { const b = h("button", { class: cls, type: "button", disabled: disabled || !!s.active_job }); b.textContent = label; b.addEventListener("click", () => onclick(b)); return b; };
  const ready = st.provider.ready;

  const header = h("div", { class: "page-h" }, h("div", null,
    h("div", { class: "crumbs small" }, h("a", { href: "#/agents" }, "AI Agents"), " / ", `session #${s.id}`),
    h("h1", null, s.title),
    h("div", { class: "sub" }, s.repository, " @ ", h("span", { class: "mono" }, short(s.base_commit)), " · ", pill(s.stage, stageTone(s.stage)),
      s.branch ? [" · branch ", h("span", { class: "mono" }, s.branch)] : null,
      s.dev_task ? [" · task ", h("a", { href: `#/task/${s.dev_task.id}` }, s.dev_task.key), " ", pill(s.dev_task.status)] : null,
      ` · ${num(s.tokens.input)} in / ${num(s.tokens.output)} out tokens`)),
    h("div", { class: "right row" }, s.stage !== "closed" ? button("Close session", async (b) => {
      if (await confirmDialog("Close this session?", "The session's local work tree (unpushed commits included) is deleted. Pushed branches and pull requests are not affected.", { confirmLabel: "Close", danger: true }))
        act(b, () => post(`/agent/sessions/${id}/close`), "Session closed");
    }, "btn danger sm") : null));

  const stepper = h("div", { class: "row", style: { "flex-wrap": "wrap", gap: "6px" } }, FLOW.map(([k, label], i) => {
    const cur = STAGE_INDEX[s.stage];
    return h("span", { class: `pill ${i < cur ? "good" : i === cur ? "accent" : ""}`, title: k }, `${i + 1}. ${label}`);
  }));

  // running job
  let running = null;
  if (s.active_job) {
    const stop = button("Cancel", (b) => act(b, () => post(`/agent/sessions/${id}/cancel`), "Cancellation requested"), "btn danger sm");
    stop.disabled = false;
    running = card(`Running: ${s.active_job.kind}`, h("div", { style: { padding: "14px 16px" } },
      watchJob(s.active_job.id, () => reload())), [stop]);
  }
  const lastJob = (s.jobs || [])[0];
  const lastFail = !s.active_job && lastJob && ["failed", "cancelled", "interrupted"].includes(lastJob.status)
    ? notice(lastJob.status === "failed" ? "bad" : "warn", `Last step ${lastJob.kind} ${lastJob.status}:`, lastJob.error || "") : null;

  return h("div", { class: "stack" }, header, stepper,
    ready ? null : providerCard(st, { compact: true }),
    running, lastFail,
    nextAction(s, { button, run, act, ready, id }),
    analysisCard(s), suggestionsCard(s, { button, act, id }), planCard(s, { button, act, id }),
    changeCard(s, { button, act, id }),
    h("div", { class: "grid two" }, chatCard(s, { id, reload, ready }), activityCard(s)));
}

function nextAction(s, { button, run, act, ready, id }) {
  const items = [];
  const need = ready ? null : notice("warn", "Gemini is not ready.", "Set up and test the provider in Settings → AI.");
  const fb = h("textarea", { placeholder: "What should change? (optional)", rows: 2 });
  switch (s.stage) {
    case "new":
      items.push(h("p", null, "Start by letting the AI inspect the repository at this commit."), button("Analyse repository", run("analyse"), "btn primary", !ready));
      break;
    case "analysed":
    case "discovered":
      items.push(h("p", null, s.stage === "analysed" ? "Next: discover improvements and features that fit this project." : "Choose a suggestion below, or describe your own request, then create a plan."),
        h("div", { class: "row" }, button("Discover features", run("discover"), "btn primary", !ready), button("Re-analyse", run("analyse"), "btn", !ready),
          s.selected?.title ? button(`Create plan for “${s.selected.title}”`, run("plan"), "btn primary", !ready) : null));
      break;
    case "planned":
      items.push(h("p", null, "Review the plan below. Approving it creates a task and lets the AI implement it in an isolated branch."));
      break;
    case "plan_approved":
      items.push(h("p", null, "The plan is approved. The AI will edit a separate clone on a devfactory/ai-… branch, then the server runs the tests."),
        button("Implement in isolated branch", run("implement"), "btn primary", !ready));
      break;
    case "change_rejected":
      items.push(h("p", null, "The change was rejected. Ask the AI to revise it with your feedback."), fb,
        h("div", { class: "row" }, button("Revise implementation", (b) => run("implement", { text: fb.value })(b), "btn primary", !ready)));
      break;
    case "implemented":
      items.push(h("p", null, "Review the diff, the server's test run and the advisory AI review below, then approve or reject the exact change."));
      break;
    case "change_approved":
      items.push(h("p", null, "Commit the approved change on the session branch (local work tree only; nothing is pushed)."),
        button("Commit locally", async (b) => {
          if (await confirmDialog("Commit the approved change?", `A commit is created on ${s.branch} in the session's own clone. The repository on GitHub is not changed.`, { confirmLabel: "Commit" }))
            act(b, () => post(`/agent/sessions/${id}/commit`), "Committed");
        }, "btn primary"));
      break;
    case "committed":
      items.push(h("p", null, "Pushing creates the branch on GitHub. It needs your approval for this exact commit and branch, and a GitHub App installation with contents: write. The default branch is never written."),
        button("Approve and push branch", (b) => remote(b, s, "push", `/agent/sessions/${id}/push`, act), "btn primary"));
      break;
    case "pushed":
      items.push(h("p", null, `Branch ${s.branch} is on GitHub. Opening a pull request needs your approval and pull_requests: write. It is never merged by DEVFACTORY.`),
        button("Approve and open pull request", (b) => remote(b, s, "open_pr", `/agent/sessions/${id}/pull-request`, act), "btn primary"));
      break;
    case "pr_opened":
      items.push(notice("good", "Pull request opened:", h("a", { href: s.change.pull_request?.url, target: "_blank", rel: "noopener" }, `#${s.change.pull_request?.number}`), " — review and merge it on GitHub."));
      break;
    case "closed":
      items.push(notice("", "This session is closed."));
      break;
    default:
  }
  return card("Next step", h("div", { class: "stack", style: { padding: "14px 16px" } }, need, items));
}

async function remote(btn, s, action, url, act) {
  const what = action === "push" ? `push commit ${short(s.change.head_commit)} to the new branch ${s.branch}` : `open a pull request from ${s.branch} into ${s.default_branch}`;
  if (!await confirmDialog(action === "push" ? "Approve and push?" : "Approve and open a pull request?",
    `You approve DEVFACTORY to ${what} on ${s.repository}. The approval is bound to this commit and branch, used once, and checked again when the job runs.`,
    { confirmLabel: "Approve", danger: false })) return;
  act(btn, async () => {
    await post(`/repositories/${s.repository_id}/approvals`, { action, target_branch: s.branch, subject_hash: s.change.head_commit, scope: "once", ttl_minutes: 30, dev_task_id: s.dev_task?.id ?? null });
    return post(url);
  }, action === "push" ? "Push started" : "Pull request requested");
}

const evidence = (s, items) => h("span", { class: "small" }, (items || []).map((e, i) => [i ? ", " : "",
  h("a", { class: "mono", href: `#/repo/${s.repository_id}/files?path=${encodeURIComponent(e.path)}${e.line ? `&line=${e.line}` : ""}&commit=${s.base_commit}` }, e.line ? `${e.path}:${e.line}` : e.path)]));

function analysisCard(s) {
  const a = s.analysis || {};
  if (!a.summary) return null;
  const f = a.facts || {};
  return card("Repository analysis", h("div", { class: "stack", style: { padding: "14px 16px" } },
    h("p", null, a.summary),
    a.architecture ? h("div", null, h("b", null, "Architecture. "), a.architecture) : null,
    h("div", { class: "small muted" }, "From the index (not the model): ",
      (f.languages || []).map((l) => `${l.language} ${Math.round(l.share * 100)}%`).join(", ") || "no code languages", " · ",
      (f.frameworks || []).map((x) => x.framework).join(", ") || "no known framework", " · ", `${a.dependency_count || 0} dependencies`, " · ",
      `${f.tests?.test_files ?? 0} test files`, " · ", `${f.file_count ?? 0} files`),
    a.components?.length ? table([{ label: "Component", key: "name" }, { label: "Path", render: (c) => evidence(s, [{ path: c.path }]) }, { label: "Purpose", key: "purpose" }], a.components) : null,
    table([{ label: "Severity", render: (x) => pill(x.severity, sevTone(x.severity)) }, { label: "Category", render: (x) => h("span", { class: "tag" }, x.category.replace("_", " ")) },
      { label: "Finding", render: (x) => h("div", null, h("b", null, x.title), h("div", { class: "small muted" }, x.detail)) }, { label: "Evidence", render: (x) => evidence(s, x.evidence) }],
    a.findings || [], { emptyText: "No findings were reported." }),
    a.validation?.dropped_findings ? notice("warn", `${a.validation.dropped_findings} finding(s) were discarded`, "because they cited files that do not exist at this commit.") : null,
    a.test_assessment ? h("div", { class: "small" }, h("b", null, "Tests. "), a.test_assessment) : null,
    h("div", { class: "small faint" }, `Generated by ${a.model} at commit ${short(a.commit)}. AI analysis can be wrong; follow the evidence links.`)));
}

function suggestionsCard(s, { button, act, id }) {
  if (!["analysed", "discovered", "planned"].includes(s.stage) && !s.suggestions?.length) return null;
  const own = h("textarea", { placeholder: "Describe a feature or fix you want instead…", rows: 2 });
  const selectable = ["analysed", "discovered", "planned"].includes(s.stage);
  const rows = (s.suggestions || []).map((x) => h("div", { class: "card", style: { padding: "12px 14px", border: s.selected?.id === x.id ? "2px solid var(--accent)" : null } },
    h("div", { class: "row" }, h("b", null, x.title), h("span", { class: "tag" }, x.kind), pill(`${x.complexity} complexity`, x.complexity === "high" ? "bad" : x.complexity === "medium" ? "warn" : ""),
      h("div", { class: "right" }, selectable ? button(s.selected?.id === x.id ? "Selected" : "Select", (b) => act(b, () => post(`/agent/sessions/${id}/select`, { suggestion_id: x.id }), "Selected"), "btn sm", s.selected?.id === x.id) : null)),
    h("p", { class: "small" }, x.rationale), x.risks ? h("div", { class: "small muted" }, h("b", null, "Risks: "), x.risks) : null,
    h("div", { class: "small" }, "Evidence: ", evidence(s, x.evidence))));
  return card("Suggested improvements", h("div", { class: "stack", style: { padding: "14px 16px" } },
    rows.length ? rows : h("div", { class: "muted small" }, "Run “Discover features” to get suggestions."),
    selectable ? h("div", { class: "stack" }, field("Or your own request", own),
      h("div", null, button("Use my request", (b) => { if (own.value.trim()) act(b, () => post(`/agent/sessions/${id}/select`, { request: own.value.trim() }), "Selected"); }, "btn sm"))) : null,
    s.selected?.source === "user_request" ? notice("", "Selected request:", s.selected.title) : null));
}

function planCard(s, { button, act, id }) {
  const p = s.plan || {};
  if (!p.title) return null;
  const reason = h("textarea", { placeholder: "Reason (optional)", rows: 2 });
  const decide = s.stage === "planned" ? h("div", { class: "stack" }, reason, h("div", { class: "row" },
    button("Approve plan", (b) => act(b, () => post(`/agent/sessions/${id}/plan/approve`), "Plan approved"), "btn primary"),
    button("Reject plan", (b) => act(b, () => post(`/agent/sessions/${id}/plan/reject`, { text: reason.value }), "Plan rejected"), "btn danger"))) : null;
  return card(`Development plan: ${p.title}`, h("div", { class: "stack", style: { padding: "14px 16px" } },
    h("p", null, p.summary),
    p.subtasks?.length ? h("div", null, h("b", null, "Subtasks"), h("ol", { class: "small" }, p.subtasks.map((x) => h("li", null, x)))) : null,
    table([{ label: "File", render: (f) => h("span", { class: "mono" }, f.path) }, { label: "Action", render: (f) => h("span", { class: "tag" }, f.action) }, { label: "Why", key: "reason" }], p.files || []),
    h("div", null, h("b", null, "Acceptance criteria"), h("ul", { class: "small" }, (p.acceptance_criteria || []).map((x) => h("li", null, x)))),
    p.tests?.length ? h("div", null, h("b", null, "Tests"), h("ul", { class: "small" }, p.tests.map((t) => h("li", null, t.path ? [h("span", { class: "mono" }, t.path), ": "] : null, t.description)))) : null,
    p.risks?.length ? h("div", null, h("b", null, "Risks"), h("ul", { class: "small" }, p.risks.map((x) => h("li", null, x)))) : null,
    decide));
}

function testBlock(title, t) {
  if (!t) return null;
  const counts = t.counts && Object.keys(t.counts).length ? Object.entries(t.counts).map(([k, v]) => `${v} ${k}`).join(", ") : "";
  return h("div", { class: "stack" }, h("div", { class: "row" }, h("b", null, title), pill(t.status, t.status === "passed" ? "good" : ["failed", "error", "timeout"].includes(t.status) ? "bad" : "warn"),
    h("span", { class: "small" }, counts), t.duration_s != null ? h("span", { class: "small faint" }, `${t.duration_s} s`) : null),
  t.reason ? h("div", { class: "small muted" }, t.reason) : null,
  t.command ? h("div", { class: "small faint mono" }, `${t.command} · network ${t.network} · ${t.image} · ${t.limits?.cpus} CPU, ${t.limits?.memory}`) : null,
  t.install?.failed?.length ? notice("warn", "Some requirements had no wheel and were not installed:", t.install.failed.map((f) => f.requirement).join(", ")) : null,
  t.output ? h("details", null, h("summary", { class: "small" }, "Output"), h("pre", { class: "log" }, t.output)) : null);
}

function changeCard(s, { button, act, id }) {
  const c = s.change || {};
  if (!c.files?.length) return null;
  const diffBox = h("pre", { class: "log", style: { "max-height": "60vh" } }, "Loading diff…");
  get(`/agent/sessions/${id}/diff`).then((d) => {
    diffBox.replaceChildren(...d.patch.split("\n").map((l) => h("div", { class: l.startsWith("+") && !l.startsWith("+++") ? "diff-add" : l.startsWith("-") && !l.startsWith("---") ? "diff-del" : l.startsWith("@@") ? "diff-hunk" : null }, l || " ")));
    if (d.truncated) diffBox.prepend(h("div", { class: "diff-hunk" }, "(patch truncated)"));
  }).catch((e) => { diffBox.textContent = e.message; });
  const fb = h("textarea", { placeholder: "What should be changed? (sent to the AI if you ask it to revise)", rows: 2 });
  const decide = s.stage === "implemented" ? h("div", { class: "stack" }, fb, h("div", { class: "row" },
    button("Approve this change", async (b) => {
      if (await confirmDialog("Approve the change?", `You approve exactly this diff (${c.files.length} file(s), server tests: ${s.tests?.after?.status || "not run"}). Nothing is committed or pushed yet.`, { confirmLabel: "Approve" }))
        act(b, () => post(`/agent/sessions/${id}/change/approve`, { patch_sha256: c.patch_sha256 }), "Change approved");
    }, "btn primary"),
    button("Reject", (b) => act(b, () => post(`/agent/sessions/${id}/change/reject`, { text: fb.value }), "Change rejected"), "btn danger"))) : null;
  const r = s.review || {};
  const t = s.tests || {};
  return h("div", { class: "stack" },
    card("Code change preview", h("div", { class: "stack", style: { padding: "14px 16px" } },
      c.summary ? h("p", null, h("b", null, "AI summary. "), c.summary) : null,
      table([{ label: "File", render: (f) => h("span", { class: "mono" }, f.path) }, { label: "Status", render: (f) => h("span", { class: "tag" }, { A: "added", M: "modified", D: "deleted", R: "renamed" }[f.status] || f.status) },
        { label: "Added", num: true, render: (f) => h("span", { class: "diff-add" }, `+${f.added ?? "?"}`) }, { label: "Removed", num: true, render: (f) => h("span", { class: "diff-del" }, `-${f.deleted ?? "?"}`) }], c.files),
      c.static_checks?.length ? h("div", { class: "small" }, h("b", null, "Static checks (parse only, on the server): "),
        c.static_checks.map((x, i) => [i ? " · " : "", h("span", { class: "mono" }, x.path), " ", pill(x.ok ? "ok" : "error", x.ok ? "good" : "bad"), x.error ? ` ${x.error}` : ""])) : null,
      diffBox, decide)),
    card("Test and validation results (run by the server)", h("div", { class: "stack", style: { padding: "14px 16px" } },
      testBlock("After the change", t.after), testBlock("Before the change (base commit)", t.baseline),
      c.agent_test_runs?.length ? h("div", { class: "small faint" }, `The AI also ran the tests ${c.agent_test_runs.length} time(s) while working: `,
        c.agent_test_runs.map((x) => x.status).join(", "), ". Only the server's runs above count.") : null,
      t.ran_at ? h("div", { class: "small faint" }, `Ran at ${fmtDate(t.ran_at)}. Harbor validation applies to factory benchmark tasks, not to connected repositories.`) : null)),
    card("AI code review (advisory)", h("div", { class: "stack", style: { padding: "14px 16px" } },
      r.verdict ? h("div", { class: "row" }, pill(r.verdict, r.verdict === "looks_good" ? "good" : "warn"), h("span", null, r.summary)) : notice("warn", "The AI review did not complete.", r.error || ""),
      r.issues?.length ? table([{ label: "Severity", render: (x) => pill(x.severity, sevTone(x.severity)) }, { label: "Where", render: (x) => h("span", { class: "mono small" }, x.line ? `${x.path}:${x.line}` : x.path) }, { label: "Comment", key: "comment" }], r.issues) : null,
      h("div", { class: "small faint" }, "The review is advice from the same model that wrote the code. It approves nothing; only a person can approve the change."))));
}

function chatCard(s, { id, reload, ready }) {
  const msgs = (s.steps || []).filter((x) => x.kind === "message" && (x.role === "assistant" || (x.role === "user" && !Object.keys(x.data || {}).length)));
  const input = h("textarea", { placeholder: ready ? "Ask about the code, the plan or the change…" : "Gemini is not ready", rows: 2, disabled: !ready || s.stage === "closed" });
  const send = h("button", { class: "btn primary sm", type: "submit", disabled: !ready || !!s.active_job || s.stage === "closed" }, "Send");
  const form = h("form", { class: "stack" }, input, h("div", { class: "row" }, send, s.active_job ? h("span", { class: "small faint" }, "wait for the running step") : null));
  form.addEventListener("submit", (e) => {
    e.preventDefault();
    if (!input.value.trim()) return;
    busy(send, async () => { await post(`/agent/sessions/${id}/chat`, { message: input.value.trim() }); reload(); });
  });
  return card("AI Engineer chat", h("div", { class: "stack", style: { padding: "14px 16px" } },
    msgs.length ? h("div", { class: "stack", style: { "max-height": "420px", overflow: "auto" } }, msgs.map((m) => h("div", { class: "card", style: { padding: "8px 12px", "background": m.role === "user" ? "var(--surface-3)" : null } },
      h("div", { class: "small faint" }, m.role === "user" ? (m.by || "you") : "AI Engineer", " · ", ago(m.at)), h("div", { style: { "white-space": "pre-wrap" } }, m.content))))
      : empty("No messages", "Ask a question about this repository. The chat can read code but cannot change it."),
    form));
}

function activityCard(s) {
  const steps = (s.steps || []).slice().reverse();
  return card("Agent activity and execution history", h("div", { style: { "max-height": "520px", overflow: "auto" } },
    table([{ label: "When", render: (x) => h("span", { class: "small" }, ago(x.at)) },
      { label: "Kind", render: (x) => pill(x.kind === "tool_call" ? (x.data?.ok === false ? "tool error" : "tool") : x.kind, x.kind === "error" || x.data?.ok === false ? "bad" : x.kind === "approval" ? "good" : "") },
      { label: "Detail", render: (x) => h("div", { class: "small" }, h("div", { style: { "white-space": "pre-wrap" } }, x.content.length > 400 ? x.content.slice(0, 400) + "…" : x.content), x.by ? h("div", { class: "faint" }, `by ${x.by}`) : null) }],
    steps, { emptyText: "No activity yet." })),
  null);
}
