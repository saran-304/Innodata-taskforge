import { get } from "../api.js";
import { h, card, table, pill, notice, pad, fmtDate } from "../ui.js";

export async function workspace({ ws }) {
  const p = await get(`/workspaces/${ws}/ai/providers`);
  const connected = p.workspace.filter((x) => x.connected);
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("h1", null, "AI Workspace"), h("div", { class: "sub" }, "Repository-aware chat, plans and reviews with cited source."))),
    connected.length
      ? notice("warn", "Provider connected, chat not implemented yet.", `${connected.map((x) => x.provider).join(", ")} passed a connection test, but the repository agent (tools, citations, conversation history) is not built yet. No AI answers are shown until it is.`)
      : notice("warn", "Non-AI mode.", "No AI provider in this workspace has passed a real connection test, so no AI feature runs. Add a key in Settings → AI providers and test it."),
    card("Provider status", table([{ label: "Provider", key: "provider" }, { label: "Model", key: "model" }, { label: "Key", render: (x) => h("span", { class: "mono" }, x.key_hint) },
      { label: "Connection test", render: (x) => x.last_test_ok == null ? pill("not tested") : pill(x.last_test_ok ? "passed" : "failed") },
      { label: "Tested", render: (x) => fmtDate(x.last_tested_at) }], p.workspace, { emptyText: "No provider keys stored for this workspace." }),
    [h("a", { class: "btn sm", href: "#/settings/ai" }, "Configure")]),
    card("Works without AI today", pad(h("ul", null, h("li", null, "Repository intelligence with file:line evidence, explorer, code search, symbol search, diffs."),
      h("li", null, "Task Manager with acceptance criteria tied to real files and commits."), h("li", null, "Harbor validation evidence for the built-in factory.")))));
}

export async function agents() {
  const rows = [
    ["Repository Analyst", "Explain structure, find code, answer questions", "read (level 1)"],
    ["Feature Discovery", "Suggest features from real extension points", "read (level 1)"],
    ["Planning", "Plans, affected files, acceptance criteria, risks", "read (level 1)"],
    ["Coding", "Change files in an isolated worktree, produce patches", "local workspace (level 2)"],
    ["Test", "Write and run tests in the sandbox", "local workspace (level 2)"],
    ["Code Review", "Review diffs with evidence", "read (level 1)"],
    ["Task Factory", "Candidates, specs, reference solutions, tagged tests", "local workspace (level 2)"],
  ];
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("h1", null, "AI Agents"), h("div", { class: "sub" }, "Planned agent roles and the permission level each would run with."))),
    notice("warn", "No agent is available yet.", "Agents need a tested AI provider and the typed tool runtime with server-side permission checks; neither is implemented. Agents will never approve their own work: approvals come only from signed-in people."),
    card("Planned roles", table([{ label: "Agent", key: 0 }, { label: "Purpose", key: 1 }, { label: "Maximum permission", key: 2 }, { label: "Status", render: () => pill("planned", "warn") }],
      rows.map((r) => Object.assign({}, r)))));
}
