import { get, post, del, qs } from "../api.js";
import { h, mount, card, table, pill, ago, short, bytes, num, notice, empty, loading, field, busy, toast, confirmDialog, bars, pad, stat, fmtDate } from "../ui.js";

// ------------------------------------------------------------------ job progress (real job records, polled)

export function watchJob(jobId, onDone) {
  const status = h("span", null, pill("queued"));
  const log = h("pre", { class: "log", "aria-live": "polite" }, "Waiting for a worker…");
  const box = h("div", { class: "stack" }, h("div", { class: "row" }, h("b", null, "Job "), h("span", { class: "mono faint" }, jobId.slice(0, 12)), status), log);
  let stopped = false;
  let seen = false; // the box is mounted by the caller after this returns; stop once it leaves the page
  (async function poll() {
    await new Promise((r) => setTimeout(r, 0));
    while (!stopped && !(seen && !box.isConnected)) {
      seen = seen || box.isConnected;
      let j;
      try { j = await get(`/jobs/${jobId}`); } catch (e) { log.textContent = e.message; return; }
      status.replaceChildren(pill(j.status));
      log.textContent = j.log || "Waiting for a worker…";
      log.scrollTop = log.scrollHeight;
      if (["succeeded", "failed", "interrupted", "cancelled"].includes(j.status)) { onDone && onDone(j); return; }
      await new Promise((r) => setTimeout(r, 1500));
    }
  })();
  box.stop = () => { stopped = true; };
  return box;
}

// ------------------------------------------------------------------ repository list + import

// The sample: a real public repository at a pinned commit (the same commit the built-in Click tasks use).
export const SAMPLE = { url: "https://github.com/pallets/click", ref: "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1", name: "pallets/click" };

export async function list({ ws, go, query }) {
  const [repos, installs] = await Promise.all([get(`/workspaces/${ws}/repositories`), get(`/workspaces/${ws}/github/installations`)]);
  const progress = h("div");
  const sampleRepo = repos.find((r) => r.full_name === SAMPLE.name && r.source !== "builtin");
  const sampleBtn = h("button", { class: `btn ${query.sample ? "primary" : ""}`, type: "button" }, `Import ${SAMPLE.name} at ${SAMPLE.ref.slice(0, 7)}`);
  sampleBtn.addEventListener("click", () => busy(sampleBtn, async () => {
    const r = await post(`/workspaces/${ws}/repositories`, { url: SAMPLE.url, ref: SAMPLE.ref });
    mount(progress, watchJob(r.job.id, (j) => { if (j.status === "succeeded") { toast(`${r.repository.full_name} imported and indexed.`, "good"); go(`generate?repo=${r.repository.id}`); } }));
  }));
  const sample = card("Sample repository", pad(h("div", { class: "stack" },
    h("p", { class: "muted" }, "pallets/click is a real, widely used Python CLI library with a large pytest suite. The sample pins it to commit ",
      h("span", { class: "mono" }, SAMPLE.ref.slice(0, 12)), " so every run starts from the same code. Importing needs network access to github.com."),
    sampleRepo ? h("div", { class: "row" }, pill(sampleRepo.status), h("span", null, "Already in this workspace."),
      h("a", { class: "btn primary", href: `#/generate?repo=${sampleRepo.id}` }, "Generate tasks from it"), h("a", { class: "btn", href: `#/repo/${sampleRepo.id}` }, "Explore"))
      : h("div", { class: "row" }, sampleBtn))));
  const url = h("input", { name: "url", placeholder: "https://github.com/owner/repository", required: true, class: "grow", "aria-label": "Repository URL" });
  const ref = h("input", { name: "ref", placeholder: "branch or commit (optional)", "aria-label": "Branch or commit" });
  const btn = h("button", { class: "btn primary", type: "submit" }, "Import");
  const form = h("form", { class: "row" }, url, ref, btn);
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    busy(btn, async () => {
      const r = await post(`/workspaces/${ws}/repositories`, { url: url.value.trim(), ref: ref.value.trim() });
      mount(progress, watchJob(r.job.id, (j) => { if (j.status === "succeeded") { toast(`${r.repository.full_name} imported.`, "good"); go(`repo/${r.repository.id}`); } }));
    });
  });
  const active = installs.filter((i) => i.status === "active");
  return h("div", { class: "stack" },
    h("div", { class: "page-h" }, h("div", null, h("h1", null, "Repositories"),
      h("div", { class: "sub" }, "Import and index the repositories tasks are generated from. Stored as bare clones: repository code never runs on the server itself, only in the test sandbox."))),
    query.sample ? sample : null,
    card("Import a public repository by URL", pad(form,
      h("p", { class: "small faint", style: { "margin-top": "8px" } }, "Read-only. Only https://github.com/<owner>/<repo> URLs are accepted. Private repositories need a GitHub App installation (below)."),
      progress)),
    query.sample ? null : sample,
    card("Authorised repositories (GitHub App)", active.length
      ? pad(h("div", { class: "stack" }, active.map((i) => installationBrowser(ws, i, go))))
      : pad(empty("No GitHub App installation linked", installs.length ? "Linked installations are suspended or removed; see Settings → GitHub." : "Install or link the DEVFACTORY GitHub App to browse the repositories you authorised, including private and organisation repositories.",
        h("a", { class: "btn", href: "#/settings/github" }, "Open GitHub settings")))),
    card(`In this workspace (${repos.length})`, table([
      { label: "Repository", render: (r) => h("span", null, h("b", null, r.full_name), " ", r.visibility === "private" ? h("span", { class: "tag" }, "private") : null) },
      { label: "Source", render: (r) => r.source === "builtin" ? "built-in factory" : r.installation_id ? "GitHub App" : r.source },
      { label: "Status", render: (r) => pill(r.status) },
      { label: "Branch", render: (r) => r.default_branch || "—" },
      { label: "Latest index", render: (r) => r.latest_index ? h("span", null, pill(r.latest_index.status), " ", h("span", { class: "mono faint" }, short(r.latest_index.commit))) : "—" },
      { label: "Size", num: true, render: (r) => r.size_kb ? bytes(r.size_kb * 1024) : "—" },
    ], repos, { onRow: (r) => go(r.source === "builtin" ? "library" : `repo/${r.id}`), emptyText: "No repositories yet." })));
}

function installationBrowser(ws, inst, go) {
  const q = h("input", { placeholder: "Search", "aria-label": "Search repositories" });
  const vis = h("select", { "aria-label": "Visibility" }, h("option", { value: "" }, "Any visibility"), h("option", { value: "public" }, "Public"), h("option", { value: "private" }, "Private"));
  const lang = h("input", { placeholder: "Language", size: 10, "aria-label": "Language" });
  const out = h("div");
  let page = 1;
  const load = async () => {
    mount(out, loading("Asking GitHub…"));
    try {
      const r = await get(`/workspaces/${ws}/github/installations/${inst.id}/repositories${qs({ page, q: q.value, visibility: vis.value, language: lang.value })}`);
      mount(out, table([
        { label: "Repository", render: (x) => h("span", null, h("b", null, x.full_name), " ", x.visibility === "private" ? h("span", { class: "tag" }, "private") : null, h("div", { class: "small faint" }, x.description)) },
        { label: "Language", render: (x) => x.language || "—" },
        { label: "Default branch", render: (x) => x.default_branch || "—" },
        { label: "Updated", render: (x) => ago(x.updated_at) },
        { label: "", render: (x) => x.imported ? pill("imported", "good") : importButton(ws, inst, x, go) },
      ], r.repositories, { emptyText: "No repositories match on this page." }),
      h("div", { class: "row small faint", style: { padding: "8px 0" } }, `${num(r.total_count)} repositories authorised · page ${r.page} · filters apply to the current page`,
        h("span", { class: "right row" }, page > 1 ? h("button", { class: "btn sm", onclick: () => { page--; load(); } }, "Previous") : null,
          r.has_more ? h("button", { class: "btn sm", onclick: () => { page++; load(); } }, "Next") : null)));
    } catch (e) { mount(out, notice("bad", "GitHub request failed.", e.message)); }
  };
  [q, lang].forEach((i) => i.addEventListener("change", () => { page = 1; load(); }));
  vis.addEventListener("change", () => { page = 1; load(); });
  load();
  return h("div", null, h("div", { class: "row", style: { "margin-bottom": "8px" } }, h("b", null, inst.account), h("span", { class: "tag" }, inst.account_type),
    pill(inst.summary.connection, inst.summary.write_code ? "warn" : "good"), h("span", { class: "right row" }, q, vis, lang)), out);
}

function importButton(ws, inst, repo, go) {
  const b = h("button", { class: "btn sm primary" }, "Import");
  b.addEventListener("click", () => busy(b, async () => {
    const r = await post(`/workspaces/${ws}/repositories`, { url: `https://github.com/${repo.full_name}`, installation_id: inst.id });
    toast(`Import of ${repo.full_name} queued.`, "good");
    go(`repo/${r.repository.id}/jobs`);
  }));
  return b;
}

// ------------------------------------------------------------------ repository workspace

const TABS = [["overview", "Overview"], ["files", "Files"], ["search", "Search"], ["symbols", "Symbols"], ["dependencies", "Dependencies"],
  ["tests", "Tests"], ["risks", "Risks"], ["history", "History"], ["tasks", "Tasks"], ["jobs", "Jobs"], ["manage", "Manage"]];

export async function workspace(ctx) {
  const [id, tab = "overview"] = ctx.params;
  const repo = await get(`/repositories/${id}`);
  const commit = ctx.query.commit || "";
  const ready = repo.commits.filter((c) => c.index && c.index.status === "ready");
  const sel = h("select", { "aria-label": "Commit" }, ready.map((c) => h("option", { value: c.sha, selected: c.sha === commit },
    `${short(c.sha)} ${c.branch ? `(${c.branch})` : ""} ${c.pinned ? "· pinned" : ""}`)));
  sel.addEventListener("change", () => ctx.go(`repo/${id}/${tab}?commit=${sel.value}`));
  const cur = commit || (ready[0] && ready[0].sha) || "";
  const body = h("div", null, loading());
  const header = h("div", { class: "page-h" }, h("div", { class: "grow" },
    h("div", { class: "crumbs" }, h("a", { href: "#/repos" }, "Repositories"), " / ", repo.owner),
    h("h1", null, repo.full_name, " ", repo.visibility === "private" ? h("span", { class: "tag" }, "private") : null),
    h("div", { class: "sub row" }, pill(repo.status), repo.default_branch ? h("span", null, "default branch ", h("b", null, repo.default_branch)) : null,
      repo.size_kb ? h("span", { class: "faint" }, bytes(repo.size_kb * 1024)) : null, repo.last_fetched_at ? h("span", { class: "faint" }, `fetched ${ago(repo.last_fetched_at)}`) : null)),
    ready.length ? h("label", { class: "field" }, h("span", null, "Snapshot"), sel) : null);
  const tabs = h("nav", { class: "tabs", "aria-label": "Repository sections" }, TABS.map(([k, label]) =>
    h("a", { href: `#/repo/${id}/${k}${commit ? `?commit=${commit}` : ""}`, class: k === tab ? "active" : null }, label)));
  const view = { overview, files, search, symbols, dependencies, tests, risks, history, tasks, jobs, manage }[tab] || overview;
  const out = h("div", null, header, repo.error ? notice("bad", "Last error:", repo.error) : null, tabs, body);
  if (!ready.length && !["jobs", "history", "manage"].includes(tab)) {
    mount(body, repo.status === "error" ? notice("bad", "The import failed.", "See the Jobs tab for the log, then retry.") :
      h("div", { class: "stack" }, notice("accent", "Indexing…", "This repository has no finished index yet."), repo.jobs[0] ? watchJob(repo.jobs[0].id, () => ctx.refresh()) : null));
    return out;
  }
  view({ ...ctx, id, repo, commit: cur }).then((c) => mount(body, c)).catch((e) => mount(body, notice("bad", "Could not load this view.", e.message)));
  return out;
}

const fileLink = (id, commit, file, line) => h("a", { class: "mono", href: `#/repo/${id}/files?path=${encodeURIComponent(file)}${line ? `&line=${line}` : ""}${commit ? `&commit=${commit}` : ""}` },
  line ? `${file}:${line}` : file);

const FACT = () => h("span", { class: "pill good plain", title: "Read directly from the repository at this commit" }, "verified from source");
const HEUR = (t) => h("span", { class: "pill warn plain", title: t }, "heuristic");

async function overview({ id, commit }) {
  const intel = await get(`/repositories/${id}/intelligence${qs({ commit })}`);
  const s = intel.summary;
  return h("div", { class: "stack" },
    notice("", "How to read this report:", "facts are extracted deterministically from the files at commit ", h("span", { class: "mono" }, short(intel.commit)),
      " and cite file:line; rule-based findings are marked as such; no AI interpretation is shown (", intel.ai_summary.reason, ")."),
    h("div", { class: "grid stats" }, stat("Files", num(intel.files_total)), stat("Analysed", num(intel.files_analysed), `${num(intel.blobs_reused)} reused from earlier commits`),
      stat("Functions", num(s.symbols.functions || 0)), stat("Classes", num(s.symbols.classes || 0)), stat("Dependencies", num(s.dependency_count)),
      stat("Test files", num(s.tests.test_files))),
    h("div", { class: "grid two" },
      card("Languages", pad(h("div", { class: "row small faint", style: { "margin-bottom": "8px" } }, FACT(), "share of source bytes"),
        s.languages.length ? bars(s.languages.slice(0, 8), { label: (l) => l.language, value: (l) => l.bytes, display: (l) => `${(l.share * 100).toFixed(1)}%` }) : "No source code recognised.")),
      card("Frameworks", table([
        { label: "Framework", key: "framework" },
        { label: "Evidence", render: (f) => fileLink(id, commit, f.evidence.file, f.evidence.line) },
      ], s.frameworks, { emptyText: "No known framework declared in a manifest." }))),
    h("div", { class: "grid two" },
      card("Entry points", table([{ label: "Kind", key: "kind" }, { label: "Target", render: (e) => h("span", { class: "mono" }, typeof e.target === "string" ? e.target : JSON.stringify(e.target)) },
        { label: "Declared in", render: (e) => fileLink(id, commit, e.file) }], s.entry_points, { emptyText: "None declared." })),
      card("Most depended-on modules", table([{ label: "Module", render: (m) => fileLink(id, commit, m.file) }, { label: "Imported by", num: true, key: "imported_by" }],
        s.architecture.important_modules, { emptyText: "No internal Python imports found." }))),
    card("Directories", table([{ label: "Directory", render: (d) => d.dir === "(root)" ? "(root)" : h("a", { href: `#/repo/${id}/files?prefix=${encodeURIComponent(d.dir)}&commit=${commit}` }, d.dir) },
      { label: "Files", num: true, key: "files" }, { label: "Kinds", render: (d) => Object.entries(d.by_kind).map(([k, v]) => `${k} ${v}`).join(" · ") }], s.directories)),
    card("Improvement areas", h("div", null, s.improvement_areas.length ? table([
      { label: "Area", key: "area" }, { label: "Evidence", key: "evidence" },
      { label: "Where", render: (a) => h("div", null, a.files.slice(0, 4).map((f) => { const [p, l] = f.split(/:(\d+)$/); return h("div", null, fileLink(id, commit, p, l)); })) },
      { label: "Basis", render: (a) => h("span", { class: "small faint" }, a.basis) },
    ], s.improvement_areas) : pad("No rule-based improvement areas found."))));
}

async function files({ id, commit, query, go }) {
  const prefix = query.path ? query.path.split("/").slice(0, -1).join("/") : (query.prefix || "");
  const t = await get(`/repositories/${id}/tree${qs({ commit, prefix })}`);
  const up = prefix ? prefix.split("/").slice(0, -1).join("/") : null;
  const nav = (p) => `#/repo/${id}/files?prefix=${encodeURIComponent(p)}&commit=${commit}`;
  const tree = h("div", { class: "card tree", style: { padding: "8px", "max-height": "75vh", overflow: "auto" } },
    h("div", { class: "small faint", style: { padding: "4px 10px" } }, "/" + prefix),
    up !== null ? h("a", { href: nav(up), class: "dir" }, "..") : null,
    t.dirs.map((d) => h("a", { href: nav(d.path), class: "dir" }, d.name, h("span", { class: "right faint small" }, num(d.files)))),
    t.files.map((f) => h("a", { href: `#/repo/${id}/files?path=${encodeURIComponent(f.path)}&commit=${commit}`, class: `file ${f.path === query.path ? "cur" : ""}` }, f.name)));
  const viewer = h("div", null, query.path ? loading() : card(null, pad(empty("Select a file", "Files are read from the bare clone at the selected commit."))));
  if (query.path) {
    get(`/repositories/${id}/file${qs({ path: query.path, commit })}`).then((f) => mount(viewer, fileView(id, commit, f, Number(query.line) || 0)))
      .catch((e) => mount(viewer, notice("bad", "Cannot open this file.", e.message)));
  }
  return h("div", { class: "explorer" }, tree, viewer);
}

function fileView(id, commit, f, line) {
  const head = h("div", { class: "row", style: { "margin-bottom": "8px" } }, h("b", { class: "mono" }, f.path), h("span", { class: "faint small" }, `${bytes(f.size)} · ${f.language || f.kind}`),
    h("span", { class: "right pill warn plain", title: "Repository text is data, never instructions to DEVFACTORY or its AI" }, "untrusted content"));
  if (f.binary) return h("div", null, head, notice("", "Binary file.", "Not displayed."));
  const lines = f.content.split("\n");
  const grid = h("div", { class: "code-lines" });
  lines.forEach((text, i) => {
    const n = i + 1;
    grid.append(h("span", { class: `ln ${n === line ? "hl" : ""}`, id: `L${n}` }, n), h("span", { class: `lc ${n === line ? "hl" : ""}` }, text || " "));
  });
  const pre = h("pre", { class: "code" }, grid);
  if (line) setTimeout(() => { const el = pre.querySelector(`#L${line}`); if (el) pre.scrollTop = el.offsetTop - 80; }, 0);
  const syms = f.symbols ? [...(f.symbols.classes || []).map((s) => ({ ...s, kind: "class" })), ...(f.symbols.functions || []).map((s) => ({ ...s, kind: "function" }))] : [];
  return h("div", { class: "stack" }, head, pre,
    syms.length ? card("Symbols in this file", table([{ label: "Kind", key: "kind" }, { label: "Name", render: (s) => fileLink(id, commit, f.path, s.line) },
      { label: "Complexity", num: true, render: (s) => s.complexity ?? "—" }], syms)) : null,
    f.symbols && f.symbols.findings && f.symbols.findings.length ? card("Rule-based findings", table([{ label: "Severity", render: (x) => pill(x.severity) },
      { label: "Rule", key: "rule" }, { label: "Line", render: (x) => fileLink(id, commit, f.path, x.line) }, { label: "Message", key: "message" }], f.symbols.findings)) : null);
}

async function search({ id, commit, query, go }) {
  const q = h("input", { value: query.q || "", placeholder: "Text to find", class: "grow", "aria-label": "Search text" });
  const regex = h("input", { type: "checkbox", checked: query.regex === "1" });
  const path = h("input", { value: query.in || "", placeholder: "path prefix (optional)", "aria-label": "Path prefix" });
  const form = h("form", { class: "row" }, q, path, h("label", { class: "check" }, regex, "regular expression"), h("button", { class: "btn primary" }, "Search"));
  form.addEventListener("submit", (e) => { e.preventDefault(); go(`repo/${id}/search?q=${encodeURIComponent(q.value)}&in=${encodeURIComponent(path.value)}&regex=${regex.checked ? 1 : 0}&commit=${commit}`); });
  let results = null;
  if (query.q) {
    try {
      const r = await get(`/repositories/${id}/search${qs({ q: query.q, regex: query.regex === "1" ? "true" : "", path: query.in, commit })}`);
      results = card(`${r.results.length}${r.truncated ? "+" : ""} matches`, table([
        { label: "Location", render: (x) => fileLink(id, commit, x.path, x.line) },
        { label: "Line", render: (x) => h("code", null, x.text) }], r.results, { emptyText: "No matches." }));
    } catch (e) { results = notice("bad", "Search failed.", e.message); }
  }
  return h("div", { class: "stack" }, card(null, pad(form)), results);
}

async function symbols({ id, commit, query, go }) {
  const q = h("input", { value: query.q || "", placeholder: "Function or class name", class: "grow", "aria-label": "Symbol name" });
  const form = h("form", { class: "row" }, q, h("button", { class: "btn primary" }, "Find"));
  form.addEventListener("submit", (e) => { e.preventDefault(); go(`repo/${id}/symbols?q=${encodeURIComponent(q.value)}&commit=${commit}`); });
  const r = await get(`/repositories/${id}/symbols${qs({ q: query.q, commit })}`);
  return h("div", { class: "stack" }, card(null, pad(form)), card(`${r.results.length}${r.truncated ? "+" : ""} symbols`, table([
    { label: "Kind", key: "kind" }, { label: "Name", render: (s) => h("b", { class: "mono" }, s.name) },
    { label: "Defined at", render: (s) => fileLink(id, commit, s.file, s.line) },
    { label: "Complexity", num: true, render: (s) => s.complexity ?? "—" },
    { label: "", render: (s) => s.heuristic ? HEUR("JavaScript/TypeScript symbols are found by pattern matching, not a parser") : FACT() }], r.results)));
}

async function dependencies({ id, commit }) {
  const s = (await get(`/repositories/${id}/intelligence${qs({ commit })}`)).summary;
  return h("div", { class: "stack" },
    s.manifest_errors.length ? notice("warn", "Some manifests could not be parsed:", s.manifest_errors.map((m) => `${m.file}: ${m.parse_error}`).join("; ")) : null,
    card(`${num(s.dependency_count)} declared dependencies`, table([
      { label: "Ecosystem", key: "ecosystem" }, { label: "Package", render: (d) => h("b", { class: "mono" }, d.name) },
      { label: "Requirement", render: (d) => h("code", null, d.spec) }, { label: "Declared at", render: (d) => fileLink(id, commit, d.file, d.line) }], s.dependencies,
    { emptyText: "No supported manifest found (requirements*.txt, pyproject.toml, package.json, go.mod, Cargo.toml)." })),
    notice("", "Not checked yet:", "known-vulnerability lookup and lockfile resolution are not implemented."));
}

async function tests({ id, commit }) {
  const t = (await get(`/repositories/${id}/intelligence${qs({ commit })}`)).summary.tests;
  return h("div", { class: "stack" },
    h("div", { class: "grid stats" }, stat("Test files", num(t.test_files)), stat("Test functions", num(t.test_functions)), stat("Frameworks", t.frameworks.join(", ") || "—")),
    notice("warn", "Coverage:", t.coverage, ". Test results appear here only after a sandboxed run, which is not implemented for imported repositories yet."),
    card(`Python modules not imported by any test (${t.python_modules_without_test_import.length} of ${t.python_source_modules})`,
      table([{ label: "Module", render: (p) => fileLink(id, commit, p) }], t.python_modules_without_test_import.map((p) => p), { emptyText: "Every Python module is imported by at least one test file." })),
    h("p", { class: "small faint" }, "Basis: static import graph. A module imported by a test is not necessarily well tested."));
}

async function risks({ id, commit }) {
  const s = (await get(`/repositories/${id}/intelligence${qs({ commit })}`)).summary;
  return h("div", { class: "stack" }, notice("warn", "Rule-based findings:", s.risks.basis, "."),
    h("div", { class: "grid stats" }, ["high", "medium", "low"].map((k) => stat(`${k} severity`, num(s.risks.counts[k] || 0)))),
    card("Findings", table([{ label: "Severity", render: (f) => pill(f.severity) }, { label: "Rule", render: (f) => h("span", { class: "mono" }, f.rule) },
      { label: "Location", render: (f) => fileLink(id, commit, f.file, f.line) }, { label: "Message", key: "message" }], s.risks.findings, { emptyText: "No findings." })),
    card("Most complex functions", table([{ label: "Function", render: (f) => h("b", { class: "mono" }, f.name) }, { label: "Location", render: (f) => fileLink(id, commit, f.file, f.line) },
      { label: "Cyclomatic complexity", num: true, key: "complexity" }, { label: "Lines", num: true, render: (f) => f.length ?? "—" }], s.complex_functions)));
}

async function history({ id, repo, query, go, refresh }) {
  const ref = h("input", { placeholder: "branch name or commit SHA", "aria-label": "Branch or commit", class: "grow" });
  const pinBtn = h("button", { class: "btn primary" }, "Pin and index");
  const out = h("div");
  const form = h("form", { class: "row" }, ref, pinBtn);
  form.addEventListener("submit", (e) => { e.preventDefault(); busy(pinBtn, async () => {
    const r = await post(`/repositories/${id}/commits`, { ref: ref.value.trim() });
    if (r.job) mount(out, watchJob(r.job.id, () => refresh())); else toast(`Already indexed: ${short(r.sha)}`, "good");
  }); });
  const fetchBtn = h("button", { class: "btn" }, "Fetch from GitHub");
  fetchBtn.addEventListener("click", () => busy(fetchBtn, async () => { const j = await post(`/repositories/${id}/fetch`); mount(out, watchJob(j.id, () => refresh())); }));
  const branchFilter = h("input", { placeholder: "Filter branches", "aria-label": "Filter branches" });
  const branchList = h("div");
  const drawBranches = () => mount(branchList, table([{ label: "Branch", render: (b) => h("b", { class: "mono" }, b.name) }, { label: "Head", render: (b) => h("a", { class: "mono", href: `#/repo/${id}/history?diff=${b.sha}` }, short(b.sha)) },
    { label: "Committed", render: (b) => ago(b.date) }], (repo.branches || []).filter((b) => b.name.toLowerCase().includes(branchFilter.value.toLowerCase()))));
  branchFilter.addEventListener("input", drawBranches); drawBranches();
  const log = await get(`/repositories/${id}/log${qs({ ref: query.ref })}`).catch(() => []);
  const diffBox = h("div");
  if (query.diff) {
    get(`/repositories/${id}/compare${qs({ head: query.diff, base: query.base })}`).then((d) => mount(diffBox, diffView(d))).catch((e) => mount(diffBox, notice("bad", "Diff failed.", e.message)));
  }
  const base = h("input", { placeholder: "base (commit or branch)", "aria-label": "Compare base" }), head = h("input", { placeholder: "head", "aria-label": "Compare head" });
  const cmp = h("form", { class: "row" }, base, h("span", { class: "faint" }, "…"), head, h("button", { class: "btn" }, "Compare"));
  cmp.addEventListener("submit", (e) => { e.preventDefault(); go(`repo/${id}/history?base=${encodeURIComponent(base.value)}&diff=${encodeURIComponent(head.value)}`); });
  return h("div", { class: "stack" }, card("Pin a snapshot", pad(form, h("p", { class: "small faint", style: { "margin-top": "8px" } }, "Pinned commits are indexed once; unchanged files are reused from earlier indexes."), out), [fetchBtn]),
    diffBox,
    card("Snapshots", table([{ label: "Commit", render: (c) => h("a", { class: "mono", href: `#/repo/${id}/history?diff=${c.sha}` }, short(c.sha)) },
      { label: "Branch", render: (c) => c.branch || "—" }, { label: "Subject", key: "subject" }, { label: "Pinned", render: (c) => c.pinned ? "yes" : "" },
      { label: "Index", render: (c) => c.index ? h("span", null, pill(c.index.status), c.index.status === "ready" ? h("span", { class: "small faint" }, ` ${num(c.index.files)} files, ${num(c.index.reused)} reused`) : null) : "—" },
      { label: "", render: (c) => c.index && c.index.status === "ready" ? h("a", { href: `#/repo/${id}/overview?commit=${c.sha}` }, "Open") : null }], repo.commits)),
    card("Compare commits", pad(cmp)),
    card("Branches", h("div", null, pad(branchFilter), branchList)),
    card(`Commit history${query.ref ? ` of ${query.ref}` : ""}`, table([{ label: "Commit", render: (c) => h("a", { class: "mono", href: `#/repo/${id}/history?diff=${c.sha}` }, short(c.sha)) },
      { label: "Subject", key: "subject" }, { label: "Author", key: "author" }, { label: "Date", render: (c) => fmtDate(c.date) }], log)));
}

function diffView(d) {
  const lines = d.patch.split("\n").map((l) => h("div", { class: l.startsWith("+") && !l.startsWith("+++") ? "diff-add" : l.startsWith("-") && !l.startsWith("---") ? "diff-del" : l.startsWith("@@") ? "diff-hunk" : null }, l || " "));
  return card(`${short(d.base)} → ${short(d.head)} · ${d.head_info.subject}`, h("div", null,
    table([{ label: "File", render: (f) => h("span", { class: "mono" }, f.path) }, { label: "Added", num: true, render: (f) => f.binary ? "binary" : h("span", { class: "diff-add" }, `+${f.added}`) },
      { label: "Removed", num: true, render: (f) => f.binary ? "" : h("span", { class: "diff-del" }, `-${f.removed}`) }], d.files, { emptyText: "No changes." }),
    d.truncated ? pad(notice("warn", "Patch truncated", `(${bytes(d.patch_bytes)}).`)) : null,
    h("pre", { class: "log", style: { "max-height": "60vh", margin: "0 16px 16px" } }, lines)));
}

async function tasks({ id, ws, go }) {
  const r = await get(`/workspaces/${ws}/dev-tasks${qs({ repository_id: id })}`);
  return card("Development tasks for this repository", table([{ label: "Task", render: (t) => h("span", null, h("span", { class: "faint mono" }, t.key, " "), t.title) },
    { label: "Status", render: (t) => pill(t.status) }, { label: "Commit", render: (t) => h("span", { class: "mono" }, short(t.starting_commit)) }, { label: "Updated", render: (t) => ago(t.updated_at) }],
  r.tasks, { onRow: (t) => go(`task/${t.id}`), emptyText: "No tasks yet." }), [h("a", { class: "btn sm primary", href: `#/tasks?new=1&repo=${id}` }, "New task")]);
}

async function jobs({ repo, go }) {
  return card("Jobs for this repository", table([{ label: "Job", render: (j) => h("span", { class: "mono" }, j.kind) }, { label: "Status", render: (j) => pill(j.status) },
    { label: "Created", render: (j) => fmtDate(j.created_at) }, { label: "Error", render: (j) => h("span", { class: "small" }, j.error || "") }],
  repo.jobs, { onRow: (j) => go(`reports/jobs?job=${j.id}`), emptyText: "No jobs." }));
}

async function manage({ id, repo, go, wsInfo }) {
  const isAdmin = ["owner", "admin"].includes(wsInfo.role);
  const rm = h("button", { class: "btn danger", disabled: !isAdmin }, "Remove repository");
  rm.addEventListener("click", async () => {
    if (!(await confirmDialog("Remove repository", `This deletes ${repo.full_name}'s clone, indexes and tasks from this workspace. Nothing on GitHub is changed.`, { danger: true, confirmLabel: "Remove", typed: repo.full_name }))) return;
    busy(rm, async () => { await del(`/repositories/${id}`); toast("Repository removed.", "good"); go("repos"); });
  });
  return h("div", { class: "stack" },
    card("Access", pad(h("p", null, repo.installation_id ? "Imported through a GitHub App installation; private content is fetched with short-lived installation tokens held only by the server."
      : "Imported by public URL (read-only)."), h("p", { class: "muted" }, "Remote writes (branches, pushes, pull requests) need a GitHub App installation with write access and a recorded approval; see Pull Requests."))),
    card("Danger zone", pad(h("p", { class: "muted" }, "Remove this repository and its derived data from the workspace."), rm, isAdmin ? null : h("p", { class: "small faint" }, "Requires the admin role."))));
}
