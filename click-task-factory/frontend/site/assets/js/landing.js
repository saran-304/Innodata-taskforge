// Landing page: theme toggle only. The workspace itself lives at /app.
const theme = document.getElementById("theme");
const label = () => (document.documentElement.getAttribute("data-theme") === "dark" ? "Light theme" : "Dark theme");
theme.textContent = label();
theme.addEventListener("click", () => {
  const next = document.documentElement.getAttribute("data-theme") === "dark" ? "light" : "dark";
  document.documentElement.setAttribute("data-theme", next);
  try { localStorage.setItem("df-theme", next); } catch (e) { /* storage disabled */ }
  theme.textContent = label();
});
