import { get, post } from "../api.js";
import { h, field, notice, busy, toast } from "../ui.js";

const brand = () => h("div", { class: "brand" }, h("div", { class: "logo", "aria-hidden": "true" }, "DF"), h("div", null, "DEVFACTORY", h("small", null, "AI developer platform")));

function form(fields, submitLabel, onSubmit) {
  const err = h("div", { role: "alert" });
  const btn = h("button", { class: "btn primary", type: "submit" }, submitLabel);
  const f = h("form", { class: "stack", novalidate: true }, ...fields, err, btn);
  f.addEventListener("submit", (ev) => {
    ev.preventDefault();
    err.replaceChildren();
    busy(btn, async () => {
      try { await onSubmit(Object.fromEntries(new FormData(f).entries())); } catch (e) { err.replaceChildren(notice("bad", null, e.message)); }
    });
  });
  return f;
}

export async function login({ afterLogin }) {
  const cfg = await get("/auth/config").catch(() => ({ signup_enabled: false }));
  return h("div", null, brand(), h("h1", null, "Sign in"), h("p", { class: "muted" }, "Use your DEVFACTORY account."),
    form([field("E-mail", h("input", { name: "email", type: "email", autocomplete: "username", required: true })),
      field("Password", h("input", { name: "password", type: "password", autocomplete: "current-password", required: true }))],
    "Sign in", async (d) => { await post("/auth/login", d); await afterLogin(); }),
    h("p", { class: "small muted", style: { "margin-top": "14px" } }, h("a", { href: "#/forgot" }, "Forgot password?"),
      cfg.signup_enabled ? [" · ", h("a", { href: "#/signup" }, "Create an account")] : null),
    h("p", { class: "small faint" }, h("a", { href: "/" }, "← Back to the DEVFACTORY site")));
}

export async function signup({ afterLogin }) {
  const cfg = await get("/auth/config");
  if (!cfg.signup_enabled) return h("div", null, brand(), notice("warn", "Sign-up is disabled on this server.", "Ask an administrator for an account."));
  return h("div", null, brand(), h("h1", null, "Create your account"),
    h("p", { class: "muted" }, "A personal workspace is created for you. You can invite teammates later."),
    form([field("Name", h("input", { name: "display_name", autocomplete: "name" })),
      field("E-mail", h("input", { name: "email", type: "email", autocomplete: "username", required: true })),
      field("Password", h("input", { name: "password", type: "password", autocomplete: "new-password", required: true }),
        "At least 10 characters with upper- and lower-case letters and a digit."),
      field("Workspace name", h("input", { name: "workspace_name", placeholder: "e.g. VISION X" }))],
    "Create account", async (d) => { await post("/auth/signup", d); await afterLogin(); }),
    h("p", { class: "small muted", style: { "margin-top": "14px" } }, "Already registered? ", h("a", { href: "#/login" }, "Sign in")));
}

export async function forgot() {
  const cfg = await get("/auth/config");
  if (!cfg.password_reset_email) {
    return h("div", null, brand(), h("h1", null, "Reset your password"),
      notice("warn", "Password-reset e-mail is not configured on this server.",
        "An administrator can issue a one-time reset link with ", h("code", null, "python -m app.saas.cli reset-link <email>"), "."),
      h("p", { class: "small", style: { "margin-top": "14px" } }, h("a", { href: "#/login" }, "← Back to sign in")));
  }
  return h("div", null, brand(), h("h1", null, "Reset your password"),
    form([field("E-mail", h("input", { name: "email", type: "email", required: true }))], "Send reset link", async (d) => {
      await post("/auth/password/forgot", d);
      toast("If that address has an account, a reset link is on its way.", "good");
    }), h("p", { class: "small", style: { "margin-top": "14px" } }, h("a", { href: "#/login" }, "← Back to sign in")));
}

export async function reset({ query, go }) {
  if (!query.token) return h("div", null, brand(), notice("bad", "This reset link is incomplete.", "Ask for a new one."));
  return h("div", null, brand(), h("h1", null, "Choose a new password"),
    form([field("New password", h("input", { name: "new_password", type: "password", autocomplete: "new-password", required: true }),
      "At least 10 characters with upper- and lower-case letters and a digit.")], "Set password", async (d) => {
      await post("/auth/password/reset", { token: query.token, new_password: d.new_password });
      toast("Password changed. All sessions were signed out; sign in again.", "good");
      go("login");
    }));
}
