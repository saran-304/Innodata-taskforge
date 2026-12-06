import { get } from "../api.js";
import { h, card, table, pill, notice, pad, fmtDate } from "../ui.js";

export async function workspace({ ws }) {
  const p = await get(`/workspaces/${ws}/ai/providers`);
  const connected = p.workspace.filter((x) => x.connected);
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("h1", null, "AI Workspace"), h("div", { class: "sub" }, "Repository-aware chat, plans and reviews with cited source."))),
    connected.length
      ? notice(connected.some((x) => x.provider === "gemini") ? "good" : "warn", "Provider connected.", `${connected.map((x) => x.provider).join(", ")} passed a connection test. `,
        connected.some((x) => x.provider === "gemini") ? h("span", null, "The repository-aware AI Engineer (chat, analysis, plans, code and reviews) runs on Gemini: ", h("a", { href: "#/agents" }, "open AI Agents"), ".")
          : "The AI Engineer currently runs on Gemini only; connect Gemini to use it.")
      : notice("warn", "Non-AI mode.", "No AI provider in this workspace has passed a real connection test, so no AI feature runs. Add a key in Settings → AI providers and test it."),
    card("Provider status", table([{ label: "Provider", key: "provider" }, { label: "Model", key: "model" }, { label: "Key", render: (x) => h("span", { class: "mono" }, x.key_hint) },
      { label: "Connection test", render: (x) => x.last_test_ok == null ? pill("not tested") : pill(x.last_test_ok ? "passed" : "failed") },
      { label: "Tested", render: (x) => fmtDate(x.last_tested_at) }], p.workspace, { emptyText: "No provider keys stored for this workspace." }),
    [h("a", { class: "btn sm", href: "#/settings/ai" }, "Configure")]),
    card("Works without AI today", pad(h("ul", null, h("li", null, "Repository intelligence with file:line evidence, explorer, code search, symbol search, diffs."),
      h("li", null, "Task Manager with acceptance criteria tied to real files and commits."), h("li", null, "Harbor validation evidence for the built-in factory.")))));
}
