// Task Library, task detail, Validation and Evidence & Exports.
// Generated tasks: validated by DEVFACTORY's sandbox (every gate shown). Built-in Click tasks: recorded Harbor runs.
import { get, post } from "../api.js";
import { h, mount, card, table, pill, short, notice, empty, busy, toast, pad, stat, num, ago } from "../ui.js";
import { watchJob } from "./repos.js";
import { GATES, gatePills } from "./generate.js";

const reward = (v) => (v == null ? "—" : Number(v).toFixed(1));
const isValid = (t) => (t.source === "generated" ? t.status === "valid" : t.status === "validated");
const download = (href, label, cls = "btn") => h("a", { class: cls, href: `/api/v1${href}`, download: "" }, label);

function lastGates(t) {
  const a = (t.spec && t.spec.attempts) || [];
  return a.length ? a[a.length - 1].gates : null;
}

// ------------------------------------------------------------------ Task Library

export async function library({ ws, wsInfo, go, refresh, query }) {
  const tasks = await get(`/workspaces/${ws}/tasks`);
  const isAdmin = ["owner", "admin"].includes(wsInfo.role);
  const q = h("input", { type: "search", placeholder: "Search title, description, files, tags", "aria-label": "Search tasks", class: "grow", value: query.q || "" });
  const opt = (label, values) => h("select", { "aria-label": label }, h("option", { value: "" }, `Any ${label.toLowerCase()}`), values.map((v) => h("option", { value: v }, v)));
  const uniq = (f) => [...new Set(tasks.map(f).filter(Boolean))].sort();
  const fSource = opt("Source", uniq((t) => t.source));
  const fStatus = opt("Status", uniq((t) => t.status));
  const fCat = opt("Category", uniq((t) => t.category));
  const fRepo = opt("Repository", uniq((t) => t.repository));
  const fDiff = opt("Difficulty", uniq((t) => t.spec && t.spec.difficulty));
  const out = h("div");
  const text = (t) => [t.title, t.slug, t.category, t.repository, JSON.stringify(t.spec || {})].join(" ").toLowerCase();
  const draw = () => {
    const words = q.value.toLowerCase().split(/\s+/).filter(Boolean);
    const rows = tasks.filter((t) => words.every((w) => text(t).includes(w))
      && (!fSource.value || t.source === fSource.value) && (!fStatus.value || t.status === fStatus.value)
      && (!fCat.value || t.category === fCat.value) && (!fRepo.value || t.repository === fRepo.value)
      && (!fDiff.value || (t.spec && t.spec.difficulty) === fDiff.value));
    mount(out, h("div", { class: "small faint", style: { padding: "8px 16px" } }, `${rows.length} of ${tasks.length} task(s)`),
      table([
        { label: "Task", render: (t) => h("span", null, h("b", null, t.title), h("div", { class: "small faint mono" }, t.slug)) },
        { label: "Repository", render: (t) => h("span", null, t.repository, h("div", { class: "small mono faint" }, short(t.starting_commit))) },
        { label: "Category", render: (t) => h("span", null, t.category, t.spec && t.spec.difficulty ? h("div", { class: "small faint" }, t.spec.difficulty) : null) },
        { label: "Source", render: (t) => t.source === "generated" ? pill("generated", "accent") : pill(t.source === "builtin" ? "built-in" : t.source, "") },
        { label: "Validation", render: (t) => t.source === "generated" && lastGates(t) ? gatePills(lastGates(t)) : pill(t.status) },
        { label: "Status", render: (t) => pill(isValid(t) ? "valid" : t.status) },
      ], rows, { onRow: (t) => go(`ftask/${t.id}`), emptyText: tasks.length ? "No task matches the filters." : "No tasks yet." }));
  };
  [q, fSource, fStatus, fCat, fRepo, fDiff].forEach((el) => el.addEventListener("input", draw));
  draw();
  const reg = h("button", { class: "btn", disabled: !isAdmin, title: isAdmin ? null : "needs the admin role" }, "Register built-in Click tasks");
  reg.addEventListener("click", () => busy(reg, async () => {
    const r = await post(`/workspaces/${ws}/factory/import`);
    toast(`Registered ${r.tasks} built-in Click tasks and ${r.validation_runs.length} recorded Harbor runs (read-only).`, "good"); refresh();
  }));
  const generated = tasks.filter((t) => t.source === "generated");
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", { class: "grow" }, h("h1", null, "Task Library"),
      h("div", { class: "sub" }, "Every coding task in this workspace: generated from imported repositories, and the built-in pallets/click tasks.")),
    h("div", { class: "row" }, reg, h("a", { class: "btn primary", href: "#/generate" }, "Generate tasks"))),
    h("div", { class: "grid stats" }, stat("Tasks", num(tasks.length)), stat("Valid", num(tasks.filter(isValid).length), "passed every check"),
      stat("Generated", num(generated.length), `${num(generated.filter(isValid).length)} valid`),
      stat("Not valid", num(tasks.filter((t) => ["invalid", "failed", "quality_rejected"].includes(t.status)).length), "kept with their evidence")),
    card(null, h("div", null, pad(h("div", { class: "row" }, q, fRepo, fSource, fStatus, fCat, fDiff)), out)));
}

// ------------------------------------------------------------------ task detail

const list = (xs) => (xs && xs.length ? h("ul", null, xs.map((x) => h("li", null, typeof x === "string" ? x : JSON.stringify(x)))) : h("p", { class: "faint" }, "—"));

function gateTable(gates) {
  const detail = (k, g) => {
    if (!g) return "—";
    const bits = [];
    if (g.detail) bits.push(g.detail);
    if (g.reason) bits.push(g.reason);
    if (k === "static" && (g.problems || []).length) bits.push(g.problems.join("; "));
    if (k === "static" && (g.warnings || []).length) bits.push("warnings: " + g.warnings.join("; "));
    if (k === "nop" && (g.passed_without_reference || []).length) bits.push("already passing: " + g.passed_without_reference.join(", "));
    if (k === "oracle" && g.feature_tests != null) bits.push(`${g.feature_tests} feature tests, ${(g.failing || []).length} failing` + ((g.failing || []).length ? ": " + g.failing.map((f) => f.test).join(", ") : ""));
    if (k === "regression" && g.pass_to_pass != null) bits.push(`${g.pass_to_pass} previously passing tests still pass, ${g.broken_count || 0} broken` + ((g.broken || []).length ? ": " + g.broken.join(", ") : ""));
    if (k === "wrong_solutions" && g.probes) bits.push(`${g.rejected || 0} partial solution(s) rejected, ${g.accepted || 0} accepted. Rule: ${g.rule}`);
    if (k === "duplicate") bits.push(g.duplicate_of ? `duplicate of ${g.duplicate_of.slug} (similarity ${g.similarity})` : `closest: ${(g.closest && g.closest.slug) || "none"} (${(g.closest && g.closest.similarity) || 0}); compared with ${g.compared_with || 0} task(s)`);
    return h("span", { class: "small" }, bits.join(" · ") || "—");
  };
  return table([
    { label: "Check", render: (r) => r.label },
    { label: "Result", render: (r) => pill((r.g && r.g.status) || "not_run", r.g && ["passed", "not_applicable"].includes(r.g.status) ? "good" : r.g && ["failed", "error"].includes(r.g.status) ? "bad" : "") },
    { label: "Evidence", render: (r) => detail(r.k, r.g) },
  ], GATES.map(([k, label]) => ({ k, label: { static: "Static checks and criterion → test mapping", nop: "NOP: feature tests fail on the starting commit", oracle: "Oracle: feature tests pass with the reference", regression: "Regression: tests that passed before still pass", deterministic: "Feature tests pass again (repeat run)", wrong_solutions: "Wrong / partial solutions rejected", duplicate: "Near-duplicate check" }[k] || label, g: gates[k] })));
}

export async function task({ params, refresh }) {
  const t = await get(`/tasks/${params[0]}`);
  const s = t.spec || {};
  const gen = t.source === "generated";
  const files = gen ? await get(`/tasks/${t.id}/files`).catch(() => null) : null;
  const ev = files && files.evidence;
  const head = h("div", { class: "page-h" }, h("div", { class: "grow" },
    h("div", { class: "crumbs" }, h("a", { href: "#/library" }, "Task Library"), " / ", t.slug), h("h1", null, t.title),
    h("div", { class: "sub row" }, pill(isValid(t) ? "valid" : t.status), gen ? pill("generated", "accent") : pill("built-in"), t.repository, "at",
      h("span", { class: "mono" }, short(t.starting_commit)), s.difficulty ? pill(s.difficulty) : null, t.category ? h("span", { class: "tag" }, t.category) : null,
      (s.tags || []).map((x) => h("span", { class: "tag" }, x)))),
  h("div", { class: "row" }, download(`/tasks/${t.id}/export.json`, "JSON"), download(`/tasks/${t.id}/export.md`, "Markdown"),
    t.package_path || isValid(t) ? download(`/tasks/${t.id}/package.zip`, "Package (.zip)", "btn primary") : null));

  if (!gen) return h("div", { class: "stack" }, head, builtinDetail(t, s));

  const progress = h("div");
  const reval = h("button", { class: "btn" }, "Re-run validation");
  reval.addEventListener("click", () => busy(reval, async () => {
    const r = await post(`/tasks/${t.id}/validate`);
    mount(progress, card("Re-validation", pad(watchJob(r.job_id, () => refresh()))));
  }));
  const acs = (s.acceptance_criteria || []);
  return h("div", { class: "stack" }, head,
    s.error ? notice("bad", "Generation failed:", s.error) : null,
    h("div", { class: "row" }, reval, h("span", { class: "small faint" }, "Runs every check again from the stored reference and tests on a fresh copy of the starting commit."),
      s.session_id ? h("a", { class: "right small", href: `#/generate/${s.session_id}` }, "Open the generation session") : null),
    progress,
    h("div", { class: "grid two" },
      card("Problem statement", pad(h("p", { style: { "white-space": "pre-wrap" } }, s.problem_statement || "—"),
        s.expected_behavior ? [h("h3", null, "Expected behaviour"), h("p", { style: { "white-space": "pre-wrap" } }, s.expected_behavior)] : null,
        s.interface ? [h("h3", null, "Interface"), h("pre", { class: "log" }, s.interface)] : null)),
      card("Requirements and constraints", pad(list(s.requirements), s.constraints && s.constraints.length ? [h("h3", null, "Constraints"), list(s.constraints)] : null))),
    card("Acceptance criteria → feature tests", table([
      { label: "Criterion", render: (a) => h("span", null, h("b", null, a.id, " "), a.text) },
      { label: "Tests", render: (a) => h("span", { class: "mono small" }, (a.tests || []).join(", ") || "—") },
    ], acs, { emptyText: "No acceptance criteria." })),
    card("Validation (server sandbox)", h("div", null,
      ev ? pad(h("div", { class: "row small" }, pill(ev.valid ? "valid" : "invalid"), `validated ${ago(ev.validated_at)} in ${ev.duration_s} s · run ${ev.run_key}`,
        h("span", { class: "faint" }, `${ev.sandbox.image} · network ${ev.sandbox.network}`), files.evidence_dir ? h("span", { class: "mono faint" }, `evidence: data/${files.evidence_dir}/`) : null)) : null,
      gateTable((ev && ev.gates) || {}),
      ev ? runsTable(ev.runs) : null)),
    h("div", { class: "grid two" },
      card("Files", pad(h("dl", { class: "kv" },
        h("dt", null, "Reference changes"), h("dd", { class: "mono small" }, (s.reference_files || []).map((f) => `${f.status} ${f.path}`).join(" · ") || "—"),
        h("dt", null, "Feature-test file"), h("dd", { class: "mono small" }, s.feature_test_file || "—"),
        h("dt", null, "fail_to_pass"), h("dd", null, `${(s.fail_to_pass || []).length} test(s)`),
        h("dt", null, "pass_to_pass"), h("dd", null, `${s.pass_to_pass_count || 0} test(s)`),
        h("dt", null, "Model"), h("dd", null, s.model || "—"),
        h("dt", null, "Attempts"), h("dd", null, (s.attempts || []).map((a) => `#${a.attempt} ${a.valid ? "valid" : "not valid"}`).join(", ") || "—")),
      files && files.package_files.length ? h("details", null, h("summary", null, `Harbor package (${files.package_files.length} files)`), h("ul", { class: "mono small" }, files.package_files.map((f) => h("li", null, f)))) : null)),
      card("Instruction given to the solver", pad(files && files.instruction ? h("pre", { class: "log" }, files.instruction) : h("p", { class: "faint" }, "Packaged only when every check passes.")))),
    files && files.feature_tests ? card("Feature tests", h("pre", { class: "log", style: { margin: "12px 16px" } }, files.feature_tests)) : null,
    files && files.reference_patch ? card("Reference implementation (patch)", h("pre", { class: "log", style: { margin: "12px 16px" } }, diffLines(files.reference_patch))) : null,
    t.validations.length ? card("Validation history", historyTable(t.validations)) : null);
}

function diffLines(patch) {
  return patch.split("\n").map((l) => h("span", { class: l.startsWith("+") && !l.startsWith("+++") ? "diff-add" : l.startsWith("-") && !l.startsWith("---") ? "diff-del" : l.startsWith("@@") ? "diff-hunk" : null }, l + "\n"));
}

function runsTable(runs) {
  const rows = Object.entries(runs || {}).map(([k, r]) => ({ k, ...r }));
  const label = { nop: "NOP (starting commit + feature tests)", oracle: "Oracle + regression (reference, full suite)", deterministic: "Repeat run (reference, feature tests)" };
  return h("div", null, h("div", { class: "small faint", style: { padding: "10px 16px 0" } }, "Sandbox runs"), table([
    { label: "Run", render: (r) => label[r.k] || r.k },
    { label: "Status", render: (r) => pill(r.status) },
    { label: "Exit", num: true, render: (r) => r.exit_code ?? "—" },
    { label: "Counts", render: (r) => Object.entries(r.counts || {}).map(([k, v]) => `${v} ${k}`).join(", ") || "—" },
    { label: "Duration", num: true, render: (r) => r.duration_s != null ? `${r.duration_s} s` : "—" },
    { label: "Log", render: (r) => r.output_tail ? h("details", null, h("summary", null, "output"), h("pre", { class: "log" }, r.output_tail)) : "—" },
  ], rows));
}

function historyTable(vs) {
  return table([
    { label: "Run", render: (v) => h("span", { class: "mono small" }, v.run) }, { label: "When", render: (v) => v.generated_at },
    { label: "Engine", render: (v) => v.engine }, { label: "NOP", num: true, render: (v) => reward(v.nop_reward) },
    { label: "Oracle", num: true, render: (v) => reward(v.oracle_reward) }, { label: "Valid", render: (v) => pill(v.valid ? "valid" : "invalid") },
  ], vs);
}

function builtinDetail(t, s) {
  return h("div", { class: "stack" },
    s.blocking_failures && s.blocking_failures.length ? notice("bad", "Quality gate blocking failures:", s.blocking_failures.join("; ")) : null,
    h("div", { class: "grid two" }, card("Problem", pad(h("p", { style: { "white-space": "pre-wrap" } }, s.problem || "—"))), card("Proposed behaviour", pad(h("p", { style: { "white-space": "pre-wrap" } }, s.proposed_behavior || "—")))),
    h("div", { class: "grid two" }, card("Acceptance criteria", pad(list(s.acceptance_criteria))), card("Test scenarios", pad(list(s.test_scenarios)))),
    card("Harbor validation results (recorded runs)", table([{ label: "Run", render: (v) => h("span", { class: "mono" }, v.run) }, { label: "Engine", render: (v) => `${v.engine} ${v.engine_version}` },
      { label: "Lint", render: (v) => v.lint_passed == null ? "—" : pill(v.lint_passed ? "passed" : "failed") },
      { label: "NOP (expect 0.0)", num: true, render: (v) => reward(v.nop_reward) }, { label: "Oracle (expect 1.0)", num: true, render: (v) => reward(v.oracle_reward) },
      { label: "Regression", render: (v) => v.regression_no_new_failures == null ? "—" : v.regression_no_new_failures ? "no new failures" : "new failures" },
      { label: "Valid", render: (v) => pill(v.valid ? "valid" : "invalid") }], t.validations, { emptyText: "No recorded Harbor run for this task." })));
}

// ------------------------------------------------------------------ Validation

export async function validation({ ws, go }) {
  const [runs, st] = await Promise.all([get(`/workspaces/${ws}/validation-runs`), get(`/workspaces/${ws}/factory/status`)]);
  const sandbox = runs.filter((r) => r.engine === "devfactory-sandbox");
  const harbor = runs.filter((r) => r.engine !== "devfactory-sandbox");
  const gateRow = (x) => {
    const g = (x.details && x.details.gates) || {};
    return Object.fromEntries(Object.entries(g).map(([k, v]) => [k, v.status]));
  };
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("h1", null, "Validation"),
      h("div", { class: "sub" }, "Every validation run recorded in this workspace, with the server's own results. Nothing here is typed in by a person or reported by a model."))),
    h("div", { class: "grid stats" },
      stat("Sandbox", st.sandbox.available ? "available" : "unavailable", st.sandbox.detail),
      stat("Limits", `${st.sandbox.limits.cpus} CPU · ${st.sandbox.limits.memory}`, `network none · ${st.sandbox.limits.timeout_s} s timeout · non-root, read-only`),
      stat("Generated-task runs", num(sandbox.length), `${num(sandbox.filter((r) => r.all_valid).length)} valid`),
      stat("Harbor runs (built-in)", num(harbor.length), `${num(harbor.filter((r) => r.all_valid).length)} all valid`)),
    card("Checks applied to every generated task", table([{ label: "Check", render: (g) => g.label }, { label: "Id", render: (g) => h("span", { class: "mono small" }, g.id) }], st.gates)),
    card("Generated tasks: sandbox validation runs", table([
      { label: "When", render: (r) => h("span", { class: "small" }, r.generated_at) },
      { label: "Task", render: (r) => h("span", { class: "mono" }, (r.results[0] || {}).task || "—") },
      { label: "Repository", key: "repository" },
      { label: "Kind", render: (r) => ((r.results[0] || {}).details || {}).kind || "—" },
      { label: "Checks", render: (r) => r.results[0] ? gatePills(gateRow(r.results[0])) : "—" },
      { label: "Duration", num: true, render: (r) => `${((r.results[0] || {}).details || {}).duration_s ?? "—"} s` },
      { label: "Result", render: (r) => pill(r.all_valid ? "valid" : "invalid") },
      { label: "Evidence", render: (r) => h("span", { class: "mono small faint" }, r.evidence_path) },
    ], sandbox, { onRow: (r) => r.results[0] && r.results[0].task_id ? go(`ftask/${r.results[0].task_id}`) : null,
      emptyText: "No generated task has been validated yet. Start in Generate Tasks." })),
    card("Built-in Click tasks: recorded Harbor runs (NOP must be 0.0, Oracle 1.0)", harbor.length ? h("div", null, harbor.map((r) => h("div", { style: { "border-bottom": "1px solid var(--line)" } },
      h("div", { class: "row small", style: { padding: "10px 16px" } }, h("b", { class: "mono" }, r.run), `${r.engine} ${r.engine_version} · ${r.generated_at}`, pill(r.all_valid ? "valid" : "invalid"), h("span", { class: "mono faint" }, r.evidence_path)),
      table([{ label: "Task", render: (x) => h("span", { class: "mono" }, x.task) },
        { label: "Lint", render: (x) => x.lint_passed == null ? "—" : pill(x.lint_passed ? "passed" : "failed") },
        { label: "NOP", num: true, render: (x) => reward(x.nop_reward) }, { label: "Oracle", num: true, render: (x) => reward(x.oracle_reward) },
        { label: "Regression", render: (x) => x.regression_no_new_failures == null ? "—" : x.regression_no_new_failures ? "no new failures" : "new failures" },
        { label: "Valid", render: (x) => pill(x.valid ? "valid" : "invalid") }], r.results))))
      : pad(empty("No Harbor runs registered", "Register the built-in Click tasks in the Task Library to see their recorded Harbor NOP/Oracle runs.", h("a", { class: "btn", href: "#/library" }, "Task Library")))));
}

// ------------------------------------------------------------------ Evidence & Exports

export async function exportsPage({ ws, go }) {
  const tasks = await get(`/workspaces/${ws}/tasks`);
  const packaged = tasks.filter((t) => (t.source === "generated" ? !!t.package_path : t.status === "validated"));
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("h1", null, "Evidence & Exports"),
      h("div", { class: "sub" }, "Download tasks, packages and validation evidence. Files are produced from the stored records at the moment you download them."))),
    card("Whole workspace", pad(h("div", { class: "stack" },
      h("div", { class: "row" }, download(`/workspaces/${ws}/exports/tasks.json`, "All tasks (JSON)"), download(`/workspaces/${ws}/exports/tasks.md`, "Task report (Markdown)"),
        packaged.length ? download(`/workspaces/${ws}/exports/packages.zip`, `All packages (.zip, ${packaged.length})`, "btn primary") : h("button", { class: "btn", disabled: true }, "No packaged task yet")),
      h("p", { class: "small faint" }, "Packages follow the Harbor task layout: task.toml, instruction.md, environment/Dockerfile, tests/test.sh, tests/test_outputs.py, solution/solve.sh, README.md, plus evidence/validation.json and validation.md. Only tasks that passed every check are packaged.")))),
    card(`Per task (${tasks.length})`, table([
      { label: "Task", render: (t) => h("span", null, h("b", null, t.title), h("div", { class: "small faint mono" }, t.slug)) },
      { label: "Status", render: (t) => pill(isValid(t) ? "valid" : t.status) },
      { label: "Downloads", render: (t) => h("div", { class: "row", style: { gap: "6px" } }, download(`/tasks/${t.id}/export.json`, "JSON", "btn sm"), download(`/tasks/${t.id}/export.md`, "Markdown", "btn sm"),
        (t.source === "generated" ? t.package_path : t.status === "validated") ? download(`/tasks/${t.id}/package.zip`, "Package", "btn sm") : null) },
    ], tasks, { emptyText: "No tasks yet." })),
    card("Activity records", pad(h("div", { class: "row" }, h("a", { class: "btn", href: "#/reports/jobs" }, "Background jobs and logs"), h("a", { class: "btn", href: "#/reports/audit" }, "Audit log"),
      h("a", { class: "btn", href: "/factory" }, "Built-in Click pipeline dashboard")))));
}
