// DEVFACTORY application shell: session, workspace switcher, navigation, hash router.
import { get, post, ApiError } from "./api.js";
import { h, mount, loading, notice, toast } from "./ui.js";
import * as auth from "./pages/auth.js";
import * as home from "./pages/home.js";
import * as repos from "./pages/repos.js";
import * as work from "./pages/work.js";
import * as factory from "./pages/factory.js";
import * as ai from "./pages/ai.js";
import * as agent from "./pages/agent.js";
import * as reports from "./pages/reports.js";
import * as settings from "./pages/settings.js";

const root = document.getElementById("app");
const state = { me: null, ws: null, config: null };

// [route, page, nav label, section, badge]
const ROUTES = [
  ["dashboard", home.dashboard, "Dashboard", "Workspace"],
  ["repos", repos.list, "Repositories", "Workspace"],
  ["repo", repos.workspace, null],
  ["tasks", work.tasks, "Task Manager", "Workspace"],
  ["task", work.task, null],
  ["ai", ai.workspace, "AI Workspace", "AI"],
  ["agents", agent.list, "AI Agents", "AI", "Gemini"],
  ["agent", agent.session, null],
  ["coding", work.coding, "Coding Workspace", "AI", "planned"],
  ["pulls", work.pulls, "Pull Requests", "AI", "approvals"],
  ["factory", factory.factory, "Task Factory", "Coding Task Factory"],
  ["ftask", factory.task, null],
  ["taskproof", factory.taskproof, "TaskProof", "Coding Task Factory", "planned"],
  ["validation", factory.validation, "Validation Center", "Coding Task Factory"],
  ["benchmarks", factory.benchmarks, "Benchmark Center", "Coding Task Factory", "planned"],
  ["reports", reports.reports, "Reports", "Account"],
  ["settings", settings.settings, "Settings", "Account"],
];
const PUBLIC = { login: auth.login, signup: auth.signup, forgot: auth.forgot, reset: auth.reset };

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "") || "dashboard";
  const [path, query = ""] = raw.split("?");
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  return { name: parts[0] || "dashboard", params: parts.slice(1), query: Object.fromEntries(new URLSearchParams(query)) };
}

export function go(path) { location.hash = "#/" + path.replace(/^#?\/?/, ""); }

async function loadMe() {
  state.me = (await get("/auth/session")).user;
  if (!state.me) return;
  const saved = Number(localStorage.getItem("df-ws"));
  const ids = state.me.workspaces.map((w) => w.id);
  state.ws = ids.includes(saved) ? saved : ids[0] || null;
}

function wsInfo() { return state.me?.workspaces.find((w) => w.id === state.ws) || null; }

function themeToggle() {
  const cur = () => document.documentElement.getAttribute("data-theme");
  const b = h("button", { class: "btn ghost sm", type: "button", title: "Switch theme", "aria-label": "Switch between dark and light theme" },
    cur() === "dark" ? "Light" : "Dark");
  b.addEventListener("click", () => {
    const next = cur() === "dark" ? "light" : "dark";
    document.documentElement.setAttribute("data-theme", next);
    localStorage.setItem("df-theme", next);
    b.textContent = next === "dark" ? "Light" : "Dark";
  });
  return b;
}

function sidebar(active) {
  const sections = {};
  for (const [name, , label, section, badge] of ROUTES) {
    if (!label) continue;
    (sections[section] = sections[section] || []).push(h("a", { href: `#/${name}`, class: active === name ? "active" : null,
      "aria-current": active === name ? "page" : null }, label, badge ? h("span", { class: "badge" }, badge) : null));
  }
  const select = h("select", { "aria-label": "Workspace" }, state.me.workspaces.map((w) =>
    h("option", { value: w.id, selected: w.id === state.ws }, `${w.name} · ${w.role}`)));
  select.addEventListener("change", () => { state.ws = Number(select.value); localStorage.setItem("df-ws", state.ws); go("dashboard"); render(); });
  const signOut = h("button", { class: "btn ghost sm", type: "button" }, "Sign out");
  signOut.addEventListener("click", async () => { await post("/auth/logout").catch(() => null); state.me = null; go("login"); });
  return h("aside", { class: "side", id: "side" },
    h("div", { class: "brand" }, h("div", { class: "logo", "aria-hidden": "true" }, "DF"), h("div", null, "DEVFACTORY", h("small", null, "AI developer platform"))),
    h("div", { class: "ws-switch" }, select),
    h("nav", { class: "nav", "aria-label": "Main" }, Object.entries(sections).map(([sec, links]) => [h("div", { class: "sec" }, sec), links]),
      h("div", { class: "sec" }, "Built-in project"), h("a", { href: "/factory" }, "Click factory dashboard", h("span", { class: "badge" }, "legacy"))),
    h("div", { class: "side-foot" }, h("div", { class: "who" }, h("div", null, state.me.display_name), h("div", { class: "faint" }, state.me.email)), themeToggle(), signOut));
}

let renderSeq = 0;
async function render() {
  const seq = ++renderSeq;
  const route = parseHash();
  if (PUBLIC[route.name]) {
    if (state.me && route.name !== "reset") { go("dashboard"); return; }
    mount(root, h("div", { class: "auth" }, h("div", { class: "card" }, await PUBLIC[route.name]({ ...route, state, go, afterLogin }))));
    return;
  }
  if (!state.me) { go("login"); return; }
  const entry = ROUTES.find((r) => r[0] === route.name) || ROUTES[0];
  const page = h("main", { class: "page", id: "main" }, loading());
  const menu = h("button", { class: "btn sm", type: "button", "aria-controls": "side" }, "Menu");
  const side = sidebar(entry[0] === "repo" ? "repos" : entry[0] === "task" ? "tasks" : entry[0] === "ftask" ? "factory" : entry[0] === "agent" ? "agents" : entry[0]);
  menu.addEventListener("click", () => side.classList.toggle("open"));
  mount(root, h("div", { class: "shell" }, side, h("div", { class: "main" },
    h("div", { class: "topbar" }, menu, h("b", null, "DEVFACTORY")), page)));
  if (!state.ws) { mount(page, notice("warn", "No workspace.", "Create one in Settings → Workspace.")); return; }
  try {
    const ctx = { ...route, state, ws: state.ws, wsInfo: wsInfo(), go, refresh: render, reloadMe: async () => { await loadMe(); } };
    const content = await entry[1](ctx);
    if (seq === renderSeq) mount(page, content);
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) { state.me = null; go("login"); return; }
    if (seq === renderSeq) mount(page, notice("bad", "This page could not be loaded.", e.message || String(e)));
  }
  window.scrollTo(0, 0);
}

async function afterLogin() { await loadMe(); go("dashboard"); }

window.addEventListener("hashchange", render);
(async () => {
  try { await loadMe(); } catch (e) { mount(root, notice("bad", "DEVFACTORY could not reach its server.", e.message)); return; }
  const q = parseHash().query;
  if (q.github === "linked") toast(`GitHub App linked (${q.count || 0} installation(s)).`, "good");
  if (q.github === "connected") toast("GitHub account connected.", "good");
  if (q.github === "denied") toast("GitHub authorisation was cancelled.", "bad");
  render();
})();
