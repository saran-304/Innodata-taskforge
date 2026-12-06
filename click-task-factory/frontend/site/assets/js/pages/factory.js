import { get, post } from "../api.js";
import { h, card, table, pill, short, notice, empty, busy, toast, pad, stat, num } from "../ui.js";

const reward = (v) => (v == null ? "—" : Number(v).toFixed(1));

export async function factory({ ws, wsInfo, go, refresh }) {
  const tasks = await get(`/workspaces/${ws}/tasks`);
  const isAdmin = ["owner", "admin"].includes(wsInfo.role);
  const reg = h("button", { class: `btn ${tasks.length ? "" : "primary"}`, disabled: !isAdmin }, tasks.length ? "Refresh from factory" : "Register the built-in Click factory");
  reg.addEventListener("click", () => busy(reg, async () => {
    const r = await post(`/workspaces/${ws}/factory/import`);
    toast(`Registered ${r.tasks} tasks and ${r.validation_runs.length} Harbor runs (read-only).`, "good"); refresh();
  }));
  const validated = tasks.filter((t) => t.status === "validated").length;
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", { class: "grow" }, h("h1", null, "Task Factory"),
      h("div", { class: "sub" }, "Feature-development benchmark tasks: specification, reference solution, tagged tests, quality gate, Harbor NOP/Oracle validation.")),
    h("div", { class: "row" }, h("a", { class: "btn", href: "/factory" }, "Open the factory pipeline"), reg)),
    notice("", "Today's factory runs on the built-in pallets/click project:", "its pipeline (analyse → discover → build → quality gate → diversity → Harbor validate → export) runs from the factory dashboard. Registering it here links its tasks and evidence to this workspace without copying or changing them. Candidate discovery and task generation for imported repositories need an AI provider and are not implemented yet."),
    tasks.length ? h("div", { class: "grid stats" }, stat("Tasks", num(tasks.length)), stat("Passed the quality gate", num(tasks.filter((t) => t.quality_accepted).length)),
      stat("Harbor-validated", num(validated)), stat("Rejected by the quality gate", num(tasks.filter((t) => t.status === "quality_rejected").length))) : null,
    card("Tasks", table([{ label: "Task", render: (t) => h("span", null, h("b", null, t.title), h("div", { class: "small faint mono" }, t.slug)) },
      { label: "Repository", key: "repository" }, { label: "Category", key: "category" },
      { label: "Quality", num: true, render: (t) => t.quality_score == null ? "—" : t.quality_score.toFixed(1) },
      { label: "Status", render: (t) => pill(t.status) }, { label: "Base commit", render: (t) => h("span", { class: "mono" }, short(t.starting_commit)) }],
    tasks, { onRow: (t) => go(`ftask/${t.id}`), emptyText: isAdmin ? "No factory tasks registered in this workspace." : "No factory tasks registered; an admin can register them." })));
}

export async function task({ params }) {
  const t = await get(`/tasks/${params[0]}`);
  const s = t.spec || {};
  const list = (xs) => (xs && xs.length ? h("ul", null, xs.map((x) => h("li", null, typeof x === "string" ? x : JSON.stringify(x)))) : h("p", { class: "faint" }, "—"));
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("div", { class: "crumbs" }, h("a", { href: "#/factory" }, "Task Factory"), " / ", t.slug), h("h1", null, t.title),
      h("div", { class: "sub row" }, pill(t.status), t.repository, "at", h("span", { class: "mono" }, short(t.starting_commit)), t.package_path ? h("span", { class: "mono faint" }, t.package_path) : null))),
    s.blocking_failures && s.blocking_failures.length ? notice("bad", "Quality gate blocking failures:", s.blocking_failures.join("; ")) : null,
    h("div", { class: "grid two" }, card("Problem", pad(h("p", { style: { "white-space": "pre-wrap" } }, s.problem || "—"))), card("Proposed behaviour", pad(h("p", { style: { "white-space": "pre-wrap" } }, s.proposed_behavior || "—")))),
    h("div", { class: "grid two" }, card("Acceptance criteria", pad(list(s.acceptance_criteria))), card("Test scenarios", pad(list(s.test_scenarios)))),
    card("Harbor validation results", table([{ label: "Run", render: (v) => h("span", { class: "mono" }, v.run) }, { label: "Engine", render: (v) => `${v.engine} ${v.engine_version}` },
      { label: "Lint", render: (v) => v.lint_passed == null ? "—" : pill(v.lint_passed ? "passed" : "failed") },
      { label: "NOP (expect 0.0)", num: true, render: (v) => reward(v.nop_reward) }, { label: "Oracle (expect 1.0)", num: true, render: (v) => reward(v.oracle_reward) },
      { label: "Regression", render: (v) => v.regression_no_new_failures == null ? "—" : v.regression_no_new_failures ? "no new failures" : "new failures" },
      { label: "Valid", render: (v) => pill(v.valid ? "valid" : "invalid") }], t.validations, { emptyText: "No recorded Harbor run for this task." })));
}

export async function validation({ ws }) {
  const runs = await get(`/workspaces/${ws}/validation-runs`);
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("h1", null, "Validation Center"), h("div", { class: "sub" }, "Recorded Harbor runs. A task is valid only when the recorded run shows NOP 0.0, Oracle 1.0, lint passing and no new regression failures."))),
    notice("", "Running a new validation:", "Harbor runs for the built-in Click project start from the factory dashboard (Validate stage), on a host with Docker. Validation for imported repositories is not implemented yet."),
    runs.length ? runs.map((r) => card(`Run ${r.run}`, table([{ label: "Task", render: (x) => h("span", { class: "mono" }, x.task) },
      { label: "Lint", render: (x) => x.lint_passed == null ? "—" : pill(x.lint_passed ? "passed" : "failed") },
      { label: "NOP", num: true, render: (x) => reward(x.nop_reward) }, { label: "Oracle", num: true, render: (x) => reward(x.oracle_reward) },
      { label: "Regression", render: (x) => x.regression_no_new_failures == null ? "—" : x.regression_no_new_failures ? "no new failures" : "new failures" },
      { label: "Valid", render: (x) => pill(x.valid ? "valid" : "invalid") }], r.results),
    [h("span", { class: "small faint" }, `${r.engine} ${r.engine_version} · ${r.generated_at} · `, h("span", { class: "mono" }, r.evidence_path)), pill(r.all_valid ? "valid" : "invalid")]))
      : card(null, pad(empty("No validation runs registered", "Register the built-in Click factory from the Task Factory page to see its recorded Harbor runs.", h("a", { class: "btn", href: "#/factory" }, "Task Factory")))));
}

export async function taskproof({ ws }) {
  const tasks = await get(`/workspaces/${ws}/tasks`);
  const details = await Promise.all(tasks.map((t) => get(`/tasks/${t.id}`)));
  const gate = (txt) => h("span", { class: "pill plain" }, txt);
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("h1", null, "TaskProof"), h("div", { class: "sub" }, "Two-sided certification: do the tests reject wrong solutions, and accept correct independent ones?"))),
    notice("warn", "TaskProof is not implemented yet.", "No task is CERTIFIED. The table shows the evidence that exists today for each task and which TaskProof gates have not been run. Criterion-to-test traceability and wrong-solution probes are planned first; blind solvers need configured AI providers."),
    card("Evidence per task", table([{ label: "Task", render: (t) => h("span", { class: "mono" }, t.slug) },
      { label: "Criteria", num: true, render: (t) => (t.spec.acceptance_criteria || []).length },
      { label: "Quality gate", render: (t) => t.quality_accepted == null ? "—" : pill(t.quality_accepted ? "passed" : "failed") },
      { label: "Harbor NOP / Oracle", render: (t) => { const v = (t.validations || []).find((x) => x.valid != null); return v ? `${reward(v.nop_reward)} / ${reward(v.oracle_reward)}` : "—"; } },
      { label: "Traceability", render: () => gate("not run") }, { label: "Wrong-solution probes", render: () => gate("not run") },
      { label: "Mutation", render: () => gate("not run") }, { label: "Blind solvers", render: () => gate("needs provider") },
      { label: "Certificate", render: () => gate("none") }], details, { emptyText: "No factory tasks registered in this workspace." })));
}

export async function benchmarks({ ws }) {
  const d = await get(`/workspaces/${ws}/dashboard`);
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("h1", null, "Benchmark Center"), h("div", { class: "sub" }, "Coding-agent and model evaluation on validated tasks."))),
    notice("warn", "No benchmark results.", d.benchmarks.reason, ". DEVFACTORY shows no scores until a real run on the same task, base commit, environment and policy has been recorded."),
    card("What a benchmark run will record", pad(h("p", { class: "muted" }, "Agent, model, provider and version; task and base commit; trial number and configuration; reward; test results; duration; token usage and cost when the provider reports them; failure classification; logs."))));
}
