// Applied before first paint (external file: the page's CSP forbids inline scripts).
(function () {
  var saved = null;
  try { saved = localStorage.getItem("df-theme"); } catch (e) { /* storage disabled */ }
  var dark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
  document.documentElement.setAttribute("data-theme", saved === "light" || saved === "dark" ? saved : (dark ? "dark" : "light"));
})();
