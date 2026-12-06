import { get, post, patch, qs } from "../api.js";
import { h, mount, card, table, pill, ago, short, notice, empty, field, busy, toast, pad, fmtDate } from "../ui.js";

const LANES = ["backlog", "planned", "ready", "in_progress", "ai_running", "needs_approval", "testing", "review", "completed", "failed", "cancelled"];
const lines = (s) => s.split("\n").map((x) => x.trim()).filter(Boolean);

export async function tasks({ ws, query, go }) {
  const [r, repos] = await Promise.all([get(`/workspaces/${ws}/dev-tasks${qs({ q: query.q })}`), get(`/workspaces/${ws}/repositories`)]);
  const usable = repos.filter((x) => x.source !== "builtin");
  const view = query.view === "list" ? "list" : "board";
  const formBox = h("div", { class: query.new ? "" : "hidden" }, newTaskForm(ws, usable, query.repo, go));
  const toggle = h("button", { class: "btn primary", disabled: !usable.length }, "New task");
  toggle.addEventListener("click", () => formBox.classList.toggle("hidden"));
  const search = h("input", { placeholder: "Search titles", value: query.q || "", "aria-label": "Search tasks" });
  search.addEventListener("change", () => go(`tasks?view=${view}&q=${encodeURIComponent(search.value)}`));
  const board = h("div", { class: "board", role: "list" }, LANES.map((lane) => {
    const items = r.tasks.filter((t) => t.status === lane);
    return h("div", { class: "col", role: "listitem", "aria-label": lane }, h("h3", null, lane.replace(/_/g, " "), h("span", { class: "faint" }, items.length)),
      lane === "ai_running" && !items.length ? h("p", { class: "small faint" }, "Set only by the agent runtime (needs an AI provider).") : null,
      items.map((t) => h("div", { class: "tcard", tabindex: 0, onclick: () => go(`task/${t.id}`), onkeydown: (e) => e.key === "Enter" && go(`task/${t.id}`) },
        h("div", { class: "key mono" }, t.key, " · ", t.repository), h("div", null, t.title),
        h("div", { class: "row small", style: { "margin-top": "6px" } }, pill(t.priority, ["high", "urgent"].includes(t.priority) ? "bad" : ""), t.labels.map((l) => h("span", { class: "tag" }, l))))));
  }));
  const list = card(null, table([{ label: "Task", render: (t) => h("span", null, h("span", { class: "faint mono" }, t.key, " "), t.title) },
    { label: "Repository", key: "repository" }, { label: "Status", render: (t) => pill(t.status) }, { label: "Priority", render: (t) => t.priority },
    { label: "Assignee", render: (t) => t.assignee ? t.assignee.name : "—" }, { label: "Tests", render: (t) => pill(t.test_status.replace("not_run", "not run")) },
    { label: "Updated", render: (t) => ago(t.updated_at) }], r.tasks, { onRow: (t) => go(`task/${t.id}`), emptyText: "No development tasks yet." }));
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", { class: "grow" }, h("h1", null, "Task Manager"), h("div", { class: "sub" }, "Development tasks for this workspace's repositories. AI task discovery needs an AI provider (Settings → AI providers).")),
      h("div", { class: "row" }, search, h("a", { class: `btn ${view === "board" ? "primary" : ""}`, href: "#/tasks?view=board" }, "Board"), h("a", { class: `btn ${view === "list" ? "primary" : ""}`, href: "#/tasks?view=list" }, "List"), toggle)),
    usable.length ? null : notice("warn", "Import a repository first.", "Tasks belong to a repository and record its starting commit."),
    formBox, view === "board" ? board : list);
}

function newTaskForm(ws, repos, preselect, go) {
  const repo = h("select", { name: "repository_id", required: true }, repos.map((r) => h("option", { value: r.id, selected: String(r.id) === String(preselect) }, r.full_name)));
  const f = h("form", { class: "stack", style: { "max-width": "760px" } },
    field("Repository", repo), field("Title", h("input", { name: "title", required: true, minlength: 3 })),
    field("Description", h("textarea", { name: "description" })),
    h("div", { class: "row" }, field("Priority", h("select", { name: "priority" }, ["low", "medium", "high", "urgent"].map((p) => h("option", { value: p, selected: p === "medium" }, p)))),
      field("Labels (comma-separated)", h("input", { name: "labels" })), field("Starting commit (default: latest index)", h("input", { name: "starting_commit", placeholder: "branch or SHA" }))),
    field("Acceptance criteria (one per line; numbered AC-1, AC-2, …)", h("textarea", { name: "acceptance_criteria" })),
    field("Related files (one per line; must exist at the starting commit)", h("textarea", { name: "related_files", class: "mono" })),
    h("div", { class: "row" }, h("button", { class: "btn primary", type: "submit" }, "Create task")));
  f.addEventListener("submit", (e) => {
    e.preventDefault();
    const d = Object.fromEntries(new FormData(f).entries());
    busy(f.querySelector("button[type=submit]"), async () => {
      const t = await post(`/workspaces/${ws}/dev-tasks`, { repository_id: Number(d.repository_id), title: d.title, description: d.description, priority: d.priority,
        labels: d.labels.split(",").map((x) => x.trim()).filter(Boolean), starting_commit: d.starting_commit, acceptance_criteria: lines(d.acceptance_criteria), related_files: lines(d.related_files) });
      toast(`${t.key} created.`, "good"); go(`task/${t.id}`);
    });
  });
  return card("New development task", pad(f));
}

export async function task({ params, ws, go, refresh }) {
  const [t, wsd] = await Promise.all([get(`/dev-tasks/${params[0]}`), get(`/workspaces/${ws}`)]);
  const status = h("select", { "aria-label": "Status" }, LANES.map((s) => h("option", { value: s, selected: s === t.status, disabled: s === "ai_running" }, s.replace(/_/g, " "))));
  const prio = h("select", { "aria-label": "Priority" }, ["low", "medium", "high", "urgent"].map((p) => h("option", { value: p, selected: p === t.priority }, p)));
  const who = h("select", { "aria-label": "Assignee" }, h("option", { value: "" }, "Unassigned"), wsd.members.map((m) => h("option", { value: m.user_id, selected: t.assignee && t.assignee.id === m.user_id }, m.display_name)));
  const save = h("button", { class: "btn primary" }, "Save");
  save.addEventListener("click", () => busy(save, async () => {
    await patch(`/dev-tasks/${t.id}`, { status: status.value, priority: prio.value, ...(who.value ? { assignee_user_id: Number(who.value) } : { unassign: true }) });
    toast("Saved.", "good"); refresh();
  }));
  const comment = h("textarea", { placeholder: "Add a comment", "aria-label": "Comment" });
  const send = h("button", { class: "btn" }, "Comment");
  send.addEventListener("click", () => comment.value.trim() && busy(send, async () => { await post(`/dev-tasks/${t.id}/comments`, { text: comment.value }); refresh(); }));
  const fl = (p) => h("a", { class: "mono", href: `#/repo/${t.repository_id}/files?path=${encodeURIComponent(p)}&commit=${t.starting_commit}` }, p);
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", { class: "grow" }, h("div", { class: "crumbs" }, h("a", { href: "#/tasks" }, "Task Manager"), " / ", t.key),
      h("h1", null, t.title), h("div", { class: "sub row" }, pill(t.status), h("a", { href: `#/repo/${t.repository_id}` }, t.repository), "at", h("span", { class: "mono" }, short(t.starting_commit)), `· created ${ago(t.created_at)}`))),
    h("div", { class: "grid two" },
      card("Details", pad(h("div", { class: "stack" }, t.description ? h("p", { style: { "white-space": "pre-wrap" } }, t.description) : h("p", { class: "faint" }, "No description."),
        h("div", null, h("h3", null, "Acceptance criteria"), t.acceptance_criteria.length ? h("ul", null, t.acceptance_criteria.map((c) => h("li", null, h("b", { class: "mono" }, c.id, " "), c.text))) : h("p", { class: "faint" }, "None yet.")),
        h("div", null, h("h3", null, "Related files"), t.related_files.length ? h("div", null, t.related_files.map((p) => h("div", null, fl(p)))) : h("p", { class: "faint" }, "None.")),
        h("div", { class: "row" }, t.labels.map((l) => h("span", { class: "tag" }, l)))))),
      card("Workflow", pad(h("div", { class: "stack" }, h("div", { class: "row" }, h("label", { class: "field" }, h("span", null, "Status"), status), h("label", { class: "field" }, h("span", null, "Priority"), prio), h("label", { class: "field" }, h("span", null, "Assignee"), who)),
        save, h("div", { class: "row" }, h("span", { class: "muted" }, "Tests:"), pill(t.test_status.replace("not_run", "not run"))),
        notice("", "AI implementation:", "planning, isolated code changes and test runs need an AI provider and the sandbox runner (Coding Workspace, planned). Test status is recorded only by a test run, never by hand."))))),
    card("Activity", h("div", null, table([{ label: "Event", render: (e) => e.kind.replace(/_/g, " ") }, { label: "By", render: (e) => e.by || "system" },
      { label: "Details", render: (e) => h("span", { class: "small" }, e.kind === "comment" ? e.details.text : JSON.stringify(e.details)) }, { label: "When", render: (e) => fmtDate(e.at) }], t.events),
    pad(comment, h("div", { style: { "margin-top": "8px" } }, send)))));
}

export async function coding() {
  return h("div", { class: "stack" }, h("div", { class: "page-h" }, h("div", null, h("h1", null, "Coding Workspace"), h("div", { class: "sub" }, "Plans, isolated code changes, diffs, test runs and review."))),
    notice("warn", "Not available yet.", "This needs (1) an AI provider that passed a connection test, for planning and code generation, and (2) the sandboxed worktree runner for imported repositories (Docker, network off, CPU/memory/time limits). Neither is implemented for imported repositories yet. Read-only diffs between real commits are available in each repository's History tab."),
    card("What already exists", pad(h("ul", null, h("li", null, "Commit diff and compare on real repository history (Repositories → History)."),
      h("li", null, "Development tasks with acceptance criteria and starting commits (Task Manager)."),
      h("li", null, "The approval gate every remote write will pass (Pull Requests)."),
      h("li", null, "For the built-in Click project: Docker-isolated reference patches, Harbor NOP/Oracle runs (Task Factory, Validation Center).")))));
}

export async function pulls({ ws, wsInfo }) {
  const rows = await get(`/workspaces/${ws}/approvals`);
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("h1", null, "Pull Requests and approvals"), h("div", { class: "sub" }, "Every remote write needs a recorded approval for one repository, action, branch and change hash."))),
    notice("warn", "GitHub write operations are not implemented yet.", "DEVFACTORY creates no branches, pushes or pull requests today. When they are added, each one is checked at execution time against an approval listed here and against the GitHub App installation's permissions, and never targets a default branch."),
    card("Permission levels", table([{ label: "Level", key: "l" }, { label: "Allows", key: "a" }, { label: "Requires", key: "r" }], [
      { l: "1 · Read", a: "view, search, analyse, report", r: "workspace membership" },
      { l: "2 · Local workspace", a: "isolated worktrees, patches, sandboxed tests", r: "workspace membership (runner planned)" },
      { l: "3 · GitHub branch", a: "create a branch, push approved commits", r: "approval + installation contents:write" },
      { l: "4 · Pull request", a: "open or update a pull request", r: "approval + installation pull_requests:write" },
      { l: "5 · Merge", a: "merge a pull request", r: "separate approval by an admin" }])),
    card("Approval records", table([{ label: "Action", render: (a) => h("span", null, h("b", null, a.action.replace(/_/g, " ")), h("span", { class: "faint" }, ` · level ${a.level}`)) },
      { label: "Branch", render: (a) => h("span", { class: "mono" }, a.target_branch) }, { label: "Change", render: (a) => h("span", { class: "mono" }, short(a.subject_hash)) },
      { label: "Scope", key: "scope" }, { label: "Status", render: (a) => pill(a.status) }, { label: "Expires", render: (a) => fmtDate(a.expires_at) },
      { label: "", render: (a) => a.status === "granted" ? revokeBtn(a) : null }], rows, { emptyText: "No approvals have been requested." })));
}

function revokeBtn(a) {
  const b = h("button", { class: "btn sm danger" }, "Revoke");
  b.addEventListener("click", () => busy(b, async () => { await post(`/approvals/${a.id}/revoke`); toast("Approval revoked.", "good"); location.reload(); }));
  return b;
}
