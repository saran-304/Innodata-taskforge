# DEVFACTORY — Security

This document describes the controls that exist in the code today, and where each is tested. Controls marked *planned* do not exist yet.

## Reporting a problem

Please report a vulnerability privately to the repository owner rather than in a public issue.

## Accounts and sessions

| Control | Implementation | Test |
|---|---|---|
| Password storage | scrypt (n=2^14, r=8, p=1) with a per-password salt; constant-time verification; a dummy hash is checked for unknown e-mails so timing does not reveal accounts | `test_saas_accounts.py::test_password_hash_is_scrypt_not_plaintext` |
| Password policy | 10–200 characters, upper- and lower-case letters and a digit | `test_weak_passwords_rejected` |
| Sessions | random 256-bit token in an `HttpOnly`, `SameSite=Lax` cookie (`Secure` in production); only its SHA-256 hash is stored; sign out and "sign out other sessions" delete server-side rows | `test_signup_sets_httponly_session_and_readable_csrf_cookie`, session tests |
| CSRF | double-submit token (`tf_csrf` cookie + `x-csrf-token` header) bound to the session, required on every state-changing `/api/v1` request | CSRF tests in `test_saas_accounts.py` |
| Rate limiting | per-process limits on sign-up, login (per IP and per e-mail), password change/reset, repository import, search, GitHub flows and AI tests | rate-limit tests |
| Password reset | single-use token, hash stored, 30-minute expiry; e-mail only when SMTP is configured, otherwise an operator CLI prints the link | reset tests |
| Audit log | sign-ups, logins (and failures), membership and role changes, imports, GitHub links, approvals, AI key changes and tests | asserted throughout the suites |

## Workspaces and authorisation

* Every `/api/v1` resource is looked up through its workspace, and the caller's membership and role (`owner` > `admin` > `member` > `viewer`) are checked on the server. A user never sees another workspace's repositories, tasks, jobs or approvals (`test_saas_repositories.py` isolation tests).
* Only owners can grant or remove the owner role; a workspace always keeps one owner.

## GitHub

* **GitHub App, not a global token.** DEVFACTORY reaches only the installations a user links, and only after GitHub confirms (through the user's own token, `/user/installations`) that the user can access that installation. A guessed `installation_id` is refused with 403 and audited (`test_devfactory_platform.py::test_install_setup_and_link_flow_verifies_access_with_github`).
* **Least privilege.** The recommended App permissions are *Contents: read* and *Metadata: read* for a read-only connection; *Contents: write* and *Pull requests: write* only for a development connection. Administration is never requested. Settings shows the permissions GitHub actually granted.
* **Tokens.** The App private key is read from a file (`GITHUB_APP_PRIVATE_KEY_FILE`), never from the database or the browser. Installation tokens (1 hour) and user tokens are stored encrypted (Fernet, key derived from `TASKFORGE_SECRET_KEY`) and are never returned by any endpoint.
* **Webhooks** require a configured secret and a valid `X-Hub-Signature-256` HMAC; otherwise they are rejected (503/401). Uninstall and suspend events disable the installation immediately.
* **Writes.** No endpoint writes to GitHub in this build. The approval gate (`routes_approvals.require_approval`) that future write operations must call already enforces: a recorded approval by a signed-in member with the required role; exact match on repository, action, target branch and subject hash; not expired, not revoked, and consumed if single-use; **never the default branch** for branch creation or push; and, at execution time, the permission the GitHub App installation actually holds. An approval can never exceed the App's permissions (`test_approval_gate`, `test_approval_respects_installed_permissions_and_roles`).

## Repositories and untrusted content

* Repositories are stored as **bare clones** with `core.hooksPath` pointed at the null device, `protocol.file.allow` and `protocol.ext.allow` set to `never` (`file://` is allowed only in development tests), no submodule recursion, and size (`TASKFORGE_MAX_REPO_MB`) and time (`TASKFORGE_CLONE_TIMEOUT`) limits. Repository code is **never executed** on the server: the indexer only reads blobs.
* Import URLs must match `https://github.com/<owner>/<repo>` exactly (an SSRF guard), so other hosts, other transports and local paths are refused (`test_saas_repositories.py` URL tests).
* `git` is invoked with argument lists (no shell) and `--` separators; refs and paths from users are validated.
* Repository text (README, comments, issues) is treated as **untrusted data**: the UI renders it with `textContent` only, labels it as untrusted, and future AI features must not follow instructions found in it.

## Browser

* DEVFACTORY pages (`/`, `/app`) are served with `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'`, plus `X-Frame-Options: DENY`, `nosniff`, `no-referrer` and `Cache-Control: no-store`. The legacy `/factory` dashboard still needs `'unsafe-inline'`.
* The SPA builds DOM nodes with `textContent`; no API or repository string is ever parsed as HTML.
* No CORS middleware: only same-origin calls work.

## AI providers

* Keys are stored encrypted per workspace, only admins can set, test or delete them, and only a masked hint is ever returned. A provider is shown as connected only after a real request succeeded.
* Gemini keys (workspace key, else the server's `GEMINI_API_KEY`) are passed only to the official SDK in the `x-goog-api-key` header and redacted from every stored message; they are never sent to the browser, written to logs, or passed into sandbox containers. Only models on `GEMINI_ALLOWED_MODELS` are called; there is no fallback to another model, and 429 errors are not retried except a bounded wait for per-minute limits. Failed Gemini requests are logged on the server (logger `devfactory.gemini`) with the error kind, the exception type and the model; connection, timeout, server and unexpected errors also log the traceback. That text goes through the same key redaction, and the key, request headers and prompts are never logged.

## AI Engineer

* The model has no shell. It can call only the typed tools in `app/saas/agent_tools.py`; each checks its own arguments. Automatic function calling is disabled: every call is executed and recorded by the server.
* Repository content is treated as untrusted data (system instruction plus server-side enforcement); nothing the model reads or writes can change a stage, an approval or a permission. Likely secret files (`.env`, keys, credentials) are never read or sent to Gemini.
* Writes happen only in the session's own clone (`<data>/agent/<id>/work`) on a `devfactory/ai-…` branch; `.git/`, `.github/workflows/`, symbolic links, secret-looking paths, binary and oversized content are refused. The bare mirror and the default branch are never written.
* Findings, suggestions and plans are validated: evidence must point to files that exist at the pinned commit, otherwise it is dropped and counted.
* Tests run in Docker only (`app/saas/sandbox.py`): wheels-only dependency install, then `--network none`, user nobody, read-only root, dropped capabilities, `no-new-privileges`, CPU/memory/pid limits and a timeout. The command is fixed (`python -m pytest` with validated selectors). Results shown are the server's own runs, before and after the change.
* People decide: plan approval, change approval (bound to the patch SHA-256), local commit, and push / pull request, which also need an approval record bound to repository, branch and commit and the GitHub App's write permission, checked again when the job runs. The AI review is advisory. Nothing is ever merged.
* One running step per session; cancellation is checked between model turns; per-job turn, tool-call and token limits.

## Task factory and validation

* **Generated tasks (Generate Tasks).** Gemini proposes; the server decides. The model writes the reference and a new feature-test file in an isolated clone (same tool restrictions as the AI Engineer) and submits a structured specification. Validity is decided only by the server's own sandbox runs: feature tests fail on the starting commit (NOP), pass with the reference (Oracle), every test that passed at baseline still passes, a repeat run passes, partial/wrong solutions are rejected, criteria map to existing tests, and the task is not a near-duplicate. The model cannot mark a task valid, and the checks do not change between repair rounds. Rejected attempts are recorded as evidence, not hidden.
* The model may not change existing tests, dependency files, CI configuration or protected paths; such a submission is refused before any test runs.
* Sandbox runs (`app/saas/sandbox.py`): files go into the container as a tar stream on stdin and results come back on stdout, so there are no bind mounts of host paths; `--network none`, user nobody, read-only root filesystem, a size-limited `/tmp`, all capabilities dropped, `no-new-privileges`, CPU/memory/PID limits and a timeout. Dependencies are installed from wheels only (no build scripts run during install), from the vendored wheels first. The repository's own project is not installed (that would run its build code): the server writes only a `.dist-info/METADATA` file from the static `name`/`version` in `pyproject.toml`, after checking both against strict patterns, so `importlib.metadata.version()` works. No credential is passed into a sandbox.
* Built-in Click tasks: Harbor validation runs tests in Docker containers with the task's own environment. Hidden verifier tests live in `tests/`, outside the agent's working directory. A task is valid only when NOP is 0.0 and Oracle is 1.0 in a recorded run.
* Generated Harbor packages declare `network_mode = "no-network"` and a separate verifier environment.

## Docker socket (opt-in, `docker-compose.sandbox.yml`)

The default Docker Compose stack has **no** Docker access, so it cannot run tests of imported code. `docker-compose.sandbox.yml` mounts the host's Docker socket into the **worker** container only. Access to the Docker socket is equivalent to root on the Docker host: anyone who can execute code in the worker controls the host's Docker daemon. DEVFACTORY never executes imported code in the worker itself (only inside sandbox containers as above), and the web container, which answers HTTP requests, never gets the socket (it reads the worker's sandbox status from the shared data volume). Use the override only on a machine you control, never on a shared or internet-facing server.

## Local demo mode (`DEVFACTORY_DEMO_MODE`, off by default)

For hackathon judging, `/app` can sign a visitor in as a dedicated demo user with its own workspace, without registration. It changes nothing else: every API route still needs a session, CSRF checks, workspace roles, the approval gate for remote writes, and GitHub authorisation for private repositories. `POST /api/v1/auth/demo` is refused unless **all** of these hold (`app/saas/demo.py`, tested in `tests_pipeline/test_demo_mode.py`):

* `DEVFACTORY_DEMO_MODE=1`, and not production, unless `DEVFACTORY_DEMO_ALLOW_PRODUCTION=1` is also set (Docker Compose runs in production mode and publishes the port on `127.0.0.1` only);
* the `Host` header is `localhost`, `127.0.0.1` or `::1` (or listed in `DEVFACTORY_DEMO_HOSTS`);
* the client address is loopback or private (Docker's bridge gateway for Compose);
* no proxy headers (`X-Forwarded-For`, `Forwarded`, `X-Real-IP`, `X-Forwarded-Host`): a reverse proxy means the server is reachable from elsewhere;
* the request carries the `X-DevFactory-Demo` header (a cross-site page cannot send it without a CORS preflight this server does not answer) and any `Origin` is a trusted host. It is rate-limited and audited (`user.demo_login`).

Never enable demo mode on a server reachable from other machines.

## Secrets and configuration

* `.env` is git-ignored and excluded from the Docker build context; `.env.example` contains no values.
* `click-task-factory/data/` (database, clones, the development key file) is git-ignored and excluded from images.
* Production refuses to start without `TASKFORGE_SECRET_KEY` and `TASKFORGE_API_TOKEN`. **Back up `TASKFORGE_SECRET_KEY`**: without it the stored credentials cannot be decrypted.

## Known gaps

* Rate limits are per process; with several API processes use a shared limiter (planned).
* No multi-factor authentication or SSO yet.
* E-mail invitations are not implemented (members must sign up first).
* Windows and public-host deployments have not been verified.
* The AI Engineer has been tested end to end only against a simulated Gemini endpoint (real SDK, scripted responses); no real Gemini request was made during development because no key was available there.
* The test sandbox needs the worker to reach a Docker daemon. Mounting the Docker socket into a container gives it root-equivalent access to the host (see "Docker socket" above); prefer running the worker on a dedicated host.
* Task generation has been tested end to end against a simulated Gemini endpoint only; every validation in those tests was a real sandbox run.
