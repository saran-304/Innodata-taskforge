// DEVFACTORY application shell: session, workspace switcher, navigation, hash router.
import { get, post, ApiError } from "./api.js";
import { h, mount, loading, notice, toast } from "./ui.js";
import * as auth from "./pages/auth.js";
import * as overview from "./pages/overview.js";
import * as generate from "./pages/generate.js";
import * as repos from "./pages/repos.js";
import * as work from "./pages/work.js";
import * as factory from "./pages/factory.js";
import * as ai from "./pages/ai.js";
import * as agent from "./pages/agent.js";
import * as autonomous from "./pages/autonomous.js";
import * as reports from "./pages/reports.js";
import * as settings from "./pages/settings.js";

const root = document.getElementById("app");
const state = { me: null, ws: null, config: null };

// [route, page, nav label, section]. Routes without a label are reachable by link only.
const ROUTES = [
  ["overview", overview.overview, "Overview", "Task factory"],
  ["repos", repos.list, "Repositories", "Task factory"],
  ["repo", repos.workspace, null],
  ["generate", (ctx) => (ctx.params[0] ? generate.session(ctx) : generate.list(ctx)), "Generate Tasks", "Task factory"],
  ["library", factory.library, "Task Library", "Task factory"],
  ["ftask", factory.task, null],
  ["validation", factory.validation, "Validation", "Task factory"],
  ["exports", factory.exportsPage, "Evidence & Exports", "Task factory"],
  ["agents", agent.list, "AI Engineer", "Tools"],
  ["agent", agent.session, null],
  ["autonomous", (ctx) => (ctx.params[0] ? autonomous.session(ctx) : autonomous.list(ctx)), "Autonomous Agent", "Tools"],
  ["settings", settings.settings, "Settings", "Tools"],
  // reachable from other pages
  ["tasks", work.tasks, null],
  ["task", work.task, null],
  ["pulls", work.pulls, null],
  ["ai", ai.workspace, null],
  ["reports", reports.reports, null],
];
const ALIASES = { dashboard: "overview", factory: "library" };
const ACTIVE = { repo: "repos", ftask: "library", agent: "agents", autonomous: "autonomous", task: "agents", tasks: "agents", pulls: "agents", ai: "agents", reports: "exports" };
const PUBLIC = { login: auth.login, signup: auth.signup, forgot: auth.forgot, reset: auth.reset };

function parseHash() {
  const raw = location.hash.replace(/^#\/?/, "") || "overview";
  const [path, query = ""] = raw.split("?");
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  const name = ALIASES[parts[0]] || parts[0] || "overview";
  return { name, params: parts.slice(1), query: Object.fromEntries(new URLSearchParams(query)) };
}

export function go(path) { location.hash = "#/" + path.replace(/^#?\/?/, ""); }

async function loadMe() {
  state.me = (await get("/auth/session")).user;
  if (!state.me && !state.demoTried) {
    // Local-only demo mode (off unless the server enables it for this machine): sign in as the demo user.
    state.demoTried = true;
    const conf = await get("/auth/config").catch(() => ({}));
    state.config = conf;
    if (conf.demo_mode) {
      const r = await fetch("/api/v1/auth/demo", { method: "POST", credentials: "same-origin", headers: { "x-devfactory-demo": "1", accept: "application/json" } });
      if (r.ok) state.me = (await get("/auth/session")).user;
    }
  }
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
  for (const [name, , label, section] of ROUTES) {
    if (!label) continue;
    (sections[section] = sections[section] || []).push(h("a", { href: `#/${name}`, class: active === name ? "active" : null,
      "aria-current": active === name ? "page" : null }, label));
  }
  const select = h("select", { "aria-label": "Workspace" }, state.me.workspaces.map((w) =>
    h("option", { value: w.id, selected: w.id === state.ws }, `${w.name} · ${w.role}`)));
  select.addEventListener("change", () => { state.ws = Number(select.value); localStorage.setItem("df-ws", state.ws); go("overview"); render(); });
  const demo = state.me.email === "demo@devfactory.local";
  const signOut = h("button", { class: "btn ghost sm", type: "button" }, "Sign out");
  signOut.addEventListener("click", async () => { await post("/auth/logout").catch(() => null); state.me = null; location.href = "/"; });
  return h("aside", { class: "side", id: "side" },
    h("a", { class: "brand", href: "/" }, h("div", { class: "logo", "aria-hidden": "true" }, "DF"), h("div", null, "DEVFACTORY", h("small", null, "Coding task factory"))),
    state.me.workspaces.length > 1 ? h("div", { class: "ws-switch" }, select) : null,
    h("nav", { class: "nav", "aria-label": "Main" }, Object.entries(sections).map(([sec, links]) => [h("div", { class: "sec" }, sec), links])),
    h("div", { class: "side-foot" }, h("div", { class: "who" }, h("div", null, state.me.display_name),
      h("div", { class: "faint" }, demo ? "local demo mode" : state.me.email)), themeToggle(), signOut));
}

let renderSeq = 0;
async function render() {
  const seq = ++renderSeq;
  const route = parseHash();
  if (PUBLIC[route.name]) {
    if (state.me && route.name !== "reset") { go("overview"); return; }
    mount(root, h("div", { class: "auth" }, h("div", { class: "card" }, await PUBLIC[route.name]({ ...route, state, go, afterLogin }))));
    return;
  }
  if (!state.me) { go("login"); return; }
  const entry = ROUTES.find((r) => r[0] === route.name) || ROUTES[0];
  document.title = `${entry[2] || ROUTES.find((r) => r[0] === (ACTIVE[entry[0]] || entry[0]))?.[2] || "DEVFACTORY"} · DEVFACTORY`;
  const page = h("main", { class: "page", id: "main" }, loading());
  const menu = h("button", { class: "btn sm", type: "button", "aria-controls": "side" }, "Menu");
  const side = sidebar(ACTIVE[entry[0]] || entry[0]);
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

async function afterLogin() { await loadMe(); go("overview"); }

window.addEventListener("hashchange", render);
(async () => {
  try { await loadMe(); } catch (e) { mount(root, notice("bad", "DEVFACTORY could not reach its server.", e.message)); return; }
  const q = parseHash().query;
  if (q.github === "linked") toast(`GitHub App linked (${q.count || 0} installation(s)).`, "good");
  if (q.github === "connected") toast("GitHub account connected.", "good");
  if (q.github === "denied") toast("GitHub authorisation was cancelled.", "bad");
  render();
})();
