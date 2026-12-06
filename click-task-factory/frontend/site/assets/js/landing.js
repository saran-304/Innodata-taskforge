// Landing page: theme toggle and, when a session exists, an "Open DEVFACTORY" link instead of sign-in.
const theme = document.getElementById("theme");
const label = () => (document.documentElement.getAttribute("data-theme") === "dark" ? "Light theme" : "Dark theme");
theme.textContent = label();
theme.addEventListener("click", () => {
  const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  try { localStorage.setItem("df-theme", next); } catch (e) { /* storage disabled */ }
  theme.textContent = label();
});

fetch("/api/v1/auth/session", { credentials: "same-origin" }).then((r) => (r.ok ? r.json() : null)).then((s) => {
  if (!s || !s.signed_in) return;
  const box = document.getElementById("auth-links");
  const open = document.createElement("a");
  open.className = "btn primary";
  open.href = "/app#/dashboard";
  open.textContent = "Open DEVFACTORY";
  box.replaceChildren(theme, open);
}).catch(() => { /* stay signed-out view */ });
