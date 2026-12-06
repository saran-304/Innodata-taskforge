# DEVFACTORY Detailed Implementation Plan

**Scope:** Phases 3-5 (Core Functionality)
**Date:** 2026-12-06
**Environment:** Requires Linux/WSL 2 for testing
**Estimated Time:** 2-3 weeks

---

## Implementation Strategy

Since the application cannot start on Windows due to the SQLAlchemy DLL blocker, I will:

1. **Implement code changes** based on thorough code inspection
2. **Write unit tests** for new functionality
3. **Provide clear instructions** for testing on Linux
4. **Document any platform-specific issues**

---

## Phase 3: Connect Complete Workflow

### 3.1 Auto-Register Generated Tasks to Task Library

**File:** `backend/app/saas/factory_gen.py`

**Current Behavior:**
- Tasks generated in factory sessions
- Validation results stored
- Tasks NOT automatically visible in Task Library
- Manual registration required

**New Behavior:**
- After successful validation, auto-register task to CodingTask table
- Set `source = "generated"`
- Link to ValidationRun
- Visible in Task Library immediately

**Implementation:**

```python
# In factory_gen.py, after validation succeeds
def _register_generated_task(db, session_id, task_slug, validation_run_id):
    """Auto-register a validated generated task to the library."""
    from app.saas.models import CodingTask

    session = db.get(FactorySession, session_id)
    if not session:
        return

    # Check if already registered
    existing = db.scalar(select(CodingTask).where(
        CodingTask.workspace_id == session.workspace_id,
        CodingTask.slug == task_slug,
        CodingTask.source == "generated"
    ))
    if existing:
        return existing.id

    # Create CodingTask record
    task = CodingTask(
        workspace_id=session.workspace_id,
        repository_id=session.repository_id,
        base_commit=session.base_commit,
        slug=task_slug,
        title=task_slug.replace("-", " ").title(),
        source="generated",
        validation_run_id=validation_run_id,
        status="validated"
    )
    db.add(task)
    db.commit()
    return task.id
```

**Integration Point:**
- Call in `factory.validate` job after all checks pass
- Call in `factory.generate` job after repair succeeds

**Testing:**
- Unit test: Verify task created in database
- Integration test: Verify task appears in Task Library API

---

### 3.2 Connect AI Engineer to Validation

**File:** `backend/app/saas/agent.py`

**Current Behavior:**
- AI Engineer creates DevTasks on plan approval
- Implementation stage writes code
- Tests run in sandbox
- No validation pipeline connection
- No Harbor-style validation

**New Behavior:**
- After implementation stage, auto-run validation
- Use existing `sandbox.py` for test execution
- Store validation results in AgentSession
- Update DevTask with validation status
- Show validation results in UI

**Implementation:**

```python
# In agent.py, after implementation completes
async def _run_post_implementation_validation(job: Job, session_id: int, work_tree: Path, log):
    """Run validation after AI Engineer implementation."""
    from app.saas import sandbox

    # Detect test framework
    info = sandbox.detect(work_tree)
    if info["runner"] != "pytest":
        log("Validation skipped: not a pytest project")
        return {"status": "skipped", "reason": "not_pytest"}

    # Run tests in sandbox
    selectors = None  # Run all tests
    result = sandbox.run_tests(
        work=work_tree,
        scratch=Path(cfg.CONFIG.data_dir) / "sandbox-scratch",
        selectors=selectors,
        log=log
    )

    # Store in AgentSession
    with session_scope() as db:
        session = db.get(AgentSession, session_id)
        if session:
            session.validation_result = result
            session.validated_at = utcnow()
            db.commit()

    return result
```

**Integration Point:**
- Add to `agent.implement` job handler
- Run after `finish_implementation` tool call
- Before marking session as complete

**Testing:**
- Unit test: Mock sandbox result
- Integration test: Verify validation stored in session

---

### 3.3 Connect Autonomous Agent to Validation

**File:** `backend/app/saas/autonomous_agent.py`

**Current Behavior:**
- Plan generation works
- No subtask execution
- No validation

**New Behavior:**
- After each subtask execution, run validation
- Use existing `sandbox.py`
- Store validation results per subtask
- Update subtask status based on validation

**Implementation:**

```python
# In autonomous_agent.py, add after subtask execution
def _validate_subtask(job: Job, session_id: int, subtask_id: str, work_tree: Path, log):
    """Run validation after a subtask completes."""
    from app.saas import sandbox

    info = sandbox.detect(work_tree)
    if info["runner"] != "pytest":
        log(f"Subtask {subtask_id}: validation skipped (not pytest)")
        return {"status": "skipped"}

    result = sandbox.run_tests(
        work=work_tree,
        scratch=Path(cfg.CONFIG.data_dir) / "sandbox-scratch",
        selectors=None,
        log=log
    )

    # Record in AgentStep
    record(
        session_id=session_id,
        kind="validation",
        role="system",
        content=f"Subtask {subtask_id} validation result",
        data={"subtask_id": subtask_id, "validation": result},
        job_id=job.id
    )

    return result
```

**Integration Point:**
- Call in `autonomous.execute_subtask` job
- After tool execution completes
- Before marking subtask as complete

**Testing:**
- Unit test: Mock validation
- Integration test: Verify validation recorded

---

### 3.4 Merge Legacy Click Factory into Main System

**Files to Modify:**
- `backend/app/saas/routes_factory.py` (add migration endpoint)
- `backend/app/saas/factory_gen.py` (migration logic)
- `frontend/site/assets/js/app.js` (remove /factory route)
- `frontend/site/assets/js/pages/factory.js` (delete or merge)

**Migration Logic:**

```python
# In factory_gen.py, add migration function
def migrate_legacy_tasks(db, workspace_id: int, legacy_output_dir: Path, log):
    """Migrate legacy Click factory tasks to database."""
    from app.saas.models import CodingTask, ValidationRun

    validation_report = legacy_output_dir / "validation_report.json"
    if not validation_report.exists():
        log("No legacy validation report found")
        return {"migrated": 0}

    report = json.loads(validation_report.read_text())
    migrated = 0

    for slug, task_data in report.get("tasks", {}).items():
        # Check if already migrated
        existing = db.scalar(select(CodingTask).where(
            CodingTask.workspace_id == workspace_id,
            CodingTask.slug == slug,
            CodingTask.source == "legacy_click"
        ))
        if existing:
            continue

        # Create CodingTask
        task = CodingTask(
            workspace_id=workspace_id,
            repository_id=None,  # Legacy tasks don't have repo tracking
            base_commit="cf19179e8e2fd54c601378cec9e0d21bb12b6fb1",  # Click baseline
            slug=slug,
            title=slug.replace("-", " ").title(),
            source="legacy_click",
            status="validated",
            metadata={
                "nop_score": task_data.get("nop", {}).get("reward", 0),
                "oracle_score": task_data.get("oracle", {}).get("reward", 0),
                "run_id": task_data.get("run_id")
            }
        )
        db.add(task)
        db.flush()  # Get task.id

        # Create ValidationRun if evidence exists
        run_id = task_data.get("run_id")
        if run_id:
            vrun = ValidationRun(
                workspace_id=workspace_id,
                task_id=task.id,
                run_id=run_id,
                status="completed",
                started_at=utcnow(),
                completed_at=utcnow(),
                evidence_path=f"legacy/evidence/{run_id}/{slug}"
            )
            db.add(vrun)

        migrated += 1

    db.commit()
    log(f"Migrated {migrated} legacy tasks")
    return {"migrated": migrated}
```

**API Endpoint:**

```python
# In routes_factory.py
@router.post("/workspaces/{workspace_id}/factory/migrate-legacy")
async def migrate_legacy(
    workspace_id: int,
    current_user: User = Depends(require_workspace_member)
):
    """Migrate legacy Click factory tasks to the database."""
    from app.saas import factory_gen

    with session_scope() as db:
        workspace = db.get(Workspace, workspace_id)
        if not workspace:
            raise HTTPException(404, "Workspace not found")

        legacy_dir = FACTORY_ROOT / "output"
        result = factory_gen.migrate_legacy_tasks(db, workspace_id, legacy_dir, log=lambda m: None)

    return result
```

**Frontend Changes:**

```javascript
// In app.js, remove factory route
// Remove: ["factory", factory.dashboard, ...]
// Redirect /factory to /tasks with message

// In main.py, add redirect
@app.get("/factory", include_in_schema=False)
def factory_redirect():
    return RedirectResponse(url="/tasks?source=legacy", status_code=301)
```

**Testing:**
- Unit test: Verify migration creates correct records
- Integration test: Verify tasks appear in Task Library
- Manual test: Run migration on real data

---

## Phase 4: Real AI Integration

### 4.1 Unified AI Provider Settings

**File:** `backend/app/saas/routes_ai.py` (modify)

**Current Behavior:**
- Separate endpoint per provider
- No unified view
- No provider switching

**New Behavior:**
- Single endpoint listing all providers
- Unified status format
- Provider-specific test endpoint
- Workspace-level provider preference

**Implementation:**

```python
# In routes_ai.py
@router.get("/workspaces/{workspace_id}/ai/providers")
async def list_providers(workspace_id: int, current_user: User = Depends(require_workspace_member)):
    """List all AI providers with their status."""
    from app.saas import gemini, ollama

    with session_scope() as db:
        workspace = db.get(Workspace, workspace_id)

        # Get workspace-specific keys
        gemini_key = _get_workspace_key(db, workspace_id, "gemini")
        ollama_url = _get_workspace_key(db, workspace_id, "ollama_url")

        # Check each provider
        providers = {
            "gemini": {
                "name": "Gemini",
                "primary": True,
                "configured": bool(gemini_key or gemini.server_key()),
                "model": gemini.default_model(),
                "status": _check_gemini_status(gemini_key),
                "test_endpoint": f"/api/v1/workspaces/{workspace_id}/ai/providers/gemini/test"
            },
            "ollama": {
                "name": "Ollama",
                "primary": False,
                "configured": bool(ollama_url),
                "model": ollama.default_model(),
                "status": _check_ollama_status(ollama_url),
                "test_endpoint": f"/api/v1/workspaces/{workspace_id}/ai/providers/ollama/test"
            }
        }

        # Get workspace preference
        pref = db.scalar(select(AIProviderConnection).where(
            AIProviderConnection.workspace_id == workspace_id
        ))
        providers["preference"] = pref.provider if pref else "gemini"

    return providers

@router.post("/workspaces/{workspace_id}/ai/providers/{provider}/test")
async def test_provider(
    workspace_id: int,
    provider: str,
    current_user: User = Depends(require_workspace_member)
):
    """Test connection to a specific AI provider."""
    with session_scope() as db:
        workspace = db.get(Workspace, workspace_id)

        if provider == "gemini":
            key = _get_workspace_key(db, workspace_id, "gemini") or gemini.server_key()
            result = gemini.check(key, gemini.default_model())
        elif provider == "ollama":
            url = _get_workspace_key(db, workspace_id, "ollama_url") or ollama.server_url()
            result = ollama.check(url, ollama.default_model())
        else:
            raise HTTPException(400, f"Unknown provider: {provider}")

    return result
```

**Testing:**
- Unit test: Verify provider status aggregation
- Integration test: Test real provider connections

---

### 4.2 Provider Selection Logic

**File:** `backend/app/saas/agent.py` (modify)

**Current Behavior:**
- AI Engineer always uses Gemini
- No fallback

**New Behavior:**
- Use workspace preference
- Fallback to secondary if primary fails
- Clear error if both fail

**Implementation:**

```python
# In agent.py, add provider resolution
def resolve_provider(db, workspace_id: int, purpose: str) -> tuple[str, str]:
    """
    Resolve which AI provider to use.
    Returns (provider_name, api_key_or_url).
    """
    pref = db.scalar(select(AIProviderConnection).where(
        AIProviderConnection.workspace_id == workspace_id
    ))

    primary = pref.provider if pref else "gemini"

    if primary == "gemini":
        key = _get_workspace_key(db, workspace_id, "gemini") or gemini.server_key()
        if key:
            return "gemini", key
        # Fallback to Ollama
        ollama_url = _get_workspace_key(db, workspace_id, "ollama_url") or ollama.server_url()
        if ollama_url:
            return "ollama", ollama_url
        raise RuntimeError("No AI provider configured: add a Gemini API key or configure Ollama")

    elif primary == "ollama":
        url = _get_workspace_key(db, workspace_id, "ollama_url") or ollama.server_url()
        if url:
            return "ollama", url
        # Fallback to Gemini
        key = _get_workspace_key(db, workspace_id, "gemini") or gemini.server_key()
        if key:
            return "gemini", key
        raise RuntimeError("No AI provider configured: configure Ollama or add a Gemini API key")

    else:
        raise RuntimeError(f"Unknown provider preference: {primary}")
```

**Integration Point:**
- Use in `agent.plan` and `agent.implement`
- Use in `factory.analyze` and `factory.discover`
- Use in `autonomous.analyze`

**Testing:**
- Unit test: Verify fallback logic
- Integration test: Test with real providers

---

### 4.3 Connection Error Handling

**File:** `backend/app/saas/gemini.py` and `ollama.py` (already good, enhance UI)

**Current Behavior:**
- Good error classification
- Needs better UI messages

**New Behavior:**
- User-friendly error messages
- Clear action guidance
- Retry suggestions

**Frontend Enhancement:**

```javascript
// In pages/ai.js
function showProviderError(error) {
  const messages = {
    "quota_exhausted": "Daily quota exceeded. Wait until tomorrow or upgrade your plan.",
    "rate_limited": "Rate limit exceeded. Wait a few minutes and try again.",
    "invalid_credentials": "Invalid API key. Check your configuration.",
    "model_not_found": "Model not available. Choose a different model.",
    "timeout": "Connection timeout. Check your network and try again.",
    "connection_error": "Could not connect to the provider. Check your network."
  };

  const message = messages[error.error_kind] || error.error;
  return notice("bad", "AI provider error", message);
}
```

**Testing:**
- Manual test: Trigger each error type
- Verify correct message displayed

---

## Phase 5: Autonomous AI Software Engineer

### 5.1 Subtask Execution Engine

**File:** `backend/app/saas/autonomous_agent.py` (extend)

**Current Behavior:**
- Plan generation works
- No execution

**New Behavior:**
- Execute subtasks sequentially
- Use agent_tools.py for file operations
- Track execution progress
- Handle failures

**Implementation:**

```python
# In autonomous_agent.py, add execution handler
@handler("autonomous.execute")
def execute_subtasks(job: Job, log) -> dict:
    """Execute all subtasks in the plan."""
    from app.saas import agent_tools, gitsafe, repo_jobs

    ctx = _get_context(job, log)
    agent = AutonomousAgent(ctx.session_id, ctx.workspace_id, ctx.repository_id,
                           ctx.base_commit, log)
    agent._stage = AgentStage.EXECUTING

    with session_scope() as db:
        session = db.get(AgentSession, ctx.session_id)
        if not session or not session.plan:
            raise AutonomousAgentError("No plan found")

        plan = session.plan
        subtasks = plan.get("subtasks", [])

        # Get work tree
        git_dir = git_dir_of(ctx.repository_id)
        work_tree = _get_agent_work_tree(git_dir, ctx.base_commit, ctx.session_id)

        # Create work view for tools
        work_view = agent_tools.WorkView(work_tree)

        # Create toolbox
        toolbox = agent_tools.Toolbox(
            view=work_view,
            base=None,  # No base view for autonomous agent (uses work tree)
            summary=None,
            scratch=Path(cfg.CONFIG.data_dir) / "agent-scratch",
            log=log
        )

        results = []
        for i, st in enumerate(subtasks):
            subtask_id = st.get("id", f"ST{i+1}")
            title = st.get("title", "")

            agent._record_step("subtask_start", "system",
                             f"Starting subtask: {title}",
                             {"subtask_id": subtask_id})

            try:
                # Execute subtask (simplified: just run tests for now)
                # Full implementation would use Ollama to decide tool calls
                result = _execute_single_subtask(
                    agent, subtask_id, st, work_tree, toolbox, log
                )

                # Validate after subtask
                validation = _validate_subtask(job, ctx.session_id, subtask_id, work_tree, log)

                results.append({
                    "subtask_id": subtask_id,
                    "title": title,
                    "status": "completed",
                    "result": result,
                    "validation": validation
                })

                agent._record_step("subtask_complete", "system",
                                 f"Subtask completed: {title}",
                                 {"subtask_id": subtask_id, "validation": validation})

            except Exception as exc:
                agent._record_step("subtask_failed", "system",
                                 f"Subtask failed: {title}",
                                 {"subtask_id": subtask_id, "error": str(exc)})
                results.append({
                    "subtask_id": subtask_id,
                    "title": title,
                    "status": "failed",
                    "error": str(exc)
                })
                # Continue with next subtask or stop? For now, continue
                continue

        # Update session
        session.execution_results = results
        session.stage = "completed"
        db.commit()

    agent._stage = AgentStage.COMPLETED
    agent._close_session()

    return {"session_id": ctx.session_id, "subtasks_executed": len(results)}

def _execute_single_subtask(agent, subtask_id, subtask, work_tree, toolbox, log):
    """Execute a single subtask (placeholder for full implementation)."""
    # For now, this is a simplified version
    # Full implementation would:
    # 1. Call Ollama with subtask description
    # 2. Parse tool calls from response
    # 3. Execute tools via toolbox
    # 4. Handle approval for risky operations
    # 5. Repeat until subtask complete

    # Placeholder: just run tests to see current state
    from app.saas import sandbox
    info = sandbox.detect(work_tree)
    if info["runner"] == "pytest":
        result = sandbox.run_tests(
            work=work_tree,
            scratch=Path(cfg.CONFIG.data_dir) / "sandbox-scratch",
            selectors=None,
            log=log
        )
        return result
    else:
        return {"status": "skipped", "reason": "not_pytest"}
```

**Testing:**
- Unit test: Mock toolbox and sandbox
- Integration test: Execute with real subtasks

---

### 5.2 Tool Integration

**File:** `backend/app/saas/autonomous_agent.py` (extend)

**Current Behavior:**
- No tool integration

**New Behavior:**
- Integrate with agent_tools.py
- Support read, write, search tools
- Support test execution

**Implementation:**

```python
# In autonomous_agent.py, add tool execution
def _execute_tool_call(toolbox, tool_name, args, log):
    """Execute a tool call through the toolbox."""
    try:
        if tool_name == "read_file":
            return toolbox.read_file(**args)
        elif tool_name == "write_file":
            return toolbox.write_file(**args)
        elif tool_name == "replace_in_file":
            return toolbox.replace_in_file(**args)
        elif tool_name == "search_code":
            return toolbox.search_code(**args)
        elif tool_name == "list_files":
            return toolbox.list_files(**args)
        elif tool_name == "run_tests":
            return toolbox.run_tests(**args)
        else:
            raise ToolError(f"Unknown tool: {tool_name}")
    except ToolError as exc:
        log(f"Tool error: {exc}")
        return {"error": str(exc)}
```

**Integration Point:**
- Call from `_execute_single_subtask`
- Parse tool calls from Ollama response
- Execute and return results

**Testing:**
- Unit test: Each tool with mock data
- Integration test: Real file operations

---

### 5.3 Approval Workflow

**File:** `backend/app/saas/routes_autonomous.py` (extend)

**Current Behavior:**
- No approval workflow

**New Behavior:**
- Request approval for risky operations
- User can approve or reject
- Approved operations execute
- Rejected operations skip

**Implementation:**

```python
# In routes_autonomous.py
@router.post("/autonomous/sessions/{session_id}/subtasks/{subtask_id}/approve")
async def approve_subtask(
    session_id: int,
    subtask_id: str,
    current_user: User = Depends(require_workspace_member)
):
    """Approve a risky subtask operation."""
    with session_scope() as db:
        session = db.get(AgentSession, session_id)
        if not session:
            raise HTTPException(404, "Session not found")

        # Find pending approval
        approval = db.scalar(select(Approval).where(
            Approval.repository_id == session.repository_id,
            Approval.subject == f"autonomous:{subtask_id}",
            Approval.consumed == False
        ))

        if not approval:
            raise HTTPException(404, "No pending approval for this subtask")

        # Mark as consumed
        approval.consumed = True
        approval.consumed_at = utcnow()
        approval.consumed_by = current_user.id
        db.commit()

    # Resume execution
    # This would trigger the autonomous job to continue
    jobs.trigger("autonomous.execute", {"session_id": session_id})

    return {"status": "approved", "subtask_id": subtask_id}

@router.post("/autonomous/sessions/{session_id}/subtasks/{subtask_id}/reject")
async def reject_subtask(
    session_id: int,
    subtask_id: str,
    reason: str = "",
    current_user: User = Depends(require_workspace_member)
):
    """Reject a risky subtask operation."""
    with session_scope() as db:
        session = db.get(AgentSession, session_id)
        if not session:
            raise HTTPException(404, "Session not found")

        approval = db.scalar(select(Approval).where(
            Approval.repository_id == session.repository_id,
            Approval.subject == f"autonomous:{subtask_id}",
            Approval.consumed == False
        ))

        if approval:
            approval.revoked = True
            approval.revoked_at = utcnow()
            approval.revoked_by = current_user.id
            approval.revoked_reason = reason
            db.commit()

    return {"status": "rejected", "subtask_id": subtask_id, "reason": reason}
```

**Risky Operations:**
- File deletions
- Changes to configuration files
- Git operations (push, PR)
- Large file changes (>10 files)

**Testing:**
- Unit test: Approval creation and consumption
- Integration test: End-to-end approval flow

---

### 5.4 Git Operations

**File:** `backend/app/saas/autonomous_agent.py` (extend)

**Current Behavior:**
- No git operations

**New Behavior:**
- Create feature branch
- Commit changes
- Generate patch for review

**Implementation:**

```python
# In autonomous_agent.py, add git operations
def _create_branch(git_dir: Path, base_commit: str, branch_name: str, log):
    """Create a feature branch from the base commit."""
    import subprocess

    try:
        subprocess.run(
            ["git", "-C", str(git_dir), "branch", branch_name, base_commit],
            check=True, capture_output=True, timeout=30
        )
        log(f"Created branch: {branch_name}")
        return {"status": "created", "branch": branch_name}
    except subprocess.CalledProcessError as exc:
        raise AutonomousAgentError(f"Failed to create branch: {exc.stderr.decode()}")

def _commit_changes(work_tree: Path, message: str, log):
    """Commit changes in the work tree."""
    import subprocess

    try:
        subprocess.run(
            ["git", "-C", str(work_tree), "add", "."],
            check=True, capture_output=True, timeout=30
        )
        subprocess.run(
            ["git", "-C", str(work_tree), "commit", "-m", message],
            check=True, capture_output=True, timeout=30
        )
        log(f"Committed changes: {message[:50]}")
        return {"status": "committed", "message": message}
    except subprocess.CalledProcessError as exc:
        raise AutonomousAgentError(f"Failed to commit: {exc.stderr.decode()}")

def _generate_patch(work_tree: Path, base_commit: str, log):
    """Generate a patch file for review."""
    import subprocess

    try:
        result = subprocess.run(
            ["git", "-C", str(work_tree), "diff", base_commit],
            check=True, capture_output=True, timeout=30
        )
        patch = result.stdout.decode()
        log(f"Generated patch: {len(patch)} bytes")
        return {"status": "generated", "patch": patch}
    except subprocess.CalledProcessError as exc:
        raise AutonomousAgentError(f"Failed to generate patch: {exc.stderr.decode()}")
```

**Integration Point:**
- Call before subtask execution
- Call after subtask completion
- Store patch in AgentStep

**Testing:**
- Unit test: Mock git commands
- Integration test: Real git operations

---

## Phase 8: Simple User Experience (Integrated)

### 8.1 Update Navigation

**File:** `frontend/site/assets/js/app.js`

**Changes:**
```javascript
// Old
const ROUTES = [
  ["overview", overview.overview, "Overview", "Task factory"],
  ["repos", repos.list, "Repositories", "Task factory"],
  // ...
];

// New
const ROUTES = [
  ["dashboard", overview.overview, "Dashboard", "My Projects"],
  ["projects", repos.list, "Projects", "My Projects"],
  ["analyze", (ctx) => (ctx.params[0] ? generate.session(ctx) : generate.list(ctx)), "Analyze", "My Projects"],
  ["tasks", factory.library, "Task Library", "Tasks"],
  ["results", factory.validation, "Test Results", "Tasks"],
  ["export", factory.exportsPage, "Export", "Tasks"],
  ["ai-assistant", (ctx) => (ctx.params[0] ? agent.session(ctx) : agent.list(ctx)), "AI Assistant", "AI Assistant"],
  ["autonomous", (ctx) => (ctx.params[0] ? autonomous.session(ctx) : autonomous.list(ctx)), "Autonomous Agent", "AI Assistant"],
  ["settings", settings.settings, "Settings", "Settings"],
];
```

### 8.2 Simplify Terminology

**Files:** All page modules in `frontend/site/assets/js/pages/`

**Replacements:**
- "Agent Session" → "Work Session"
- "Coding Task" → "Task"
- "Harbor validation" → "Test Validation"
- "NOP agent" → "Basic Test"
- "Oracle agent" → "Reference Solution"
- "fail_to_pass" → "Required Tests"
- "pass_to_pass" → "Regression Tests"

### 8.3 Update AI Provider Settings UI

**File:** `frontend/site/assets/js/pages/ai.js`

**New UI:**
```javascript
function renderProviders(providers) {
  return h("div", { class: "providers" },
    Object.entries(providers).filter(([k]) => k !== "preference").map(([id, p]) =>
      h("div", { class: `provider-card ${id === providers.preference ? "selected" : ""}` },
        h("div", { class: "provider-header" },
          h("h3", null, p.name),
          p.primary ? h("span", { class: "badge primary" }, "Primary") : null
        ),
        h("div", { class: "provider-status" },
          h("span", { class: p.status.ok ? "status success" : "status error" },
            p.status.ok ? "✓ Connected" : "✗ " + (p.status.error || "Not connected")
          )
        ),
        h("div", { class: "provider-details" },
          h("p", null, `Model: ${p.model}`),
          p.status.configured ? null : h("p", { class: "warning" }, "Not configured")
        ),
        h("div", { class: "provider-actions" },
          h("button", {
            class: "btn sm",
            onclick: () => testProvider(id)
          }, "Test Connection"),
          h("button", {
            class: "btn sm ghost",
            onclick: () => configureProvider(id)
          }, "Configure")
        )
      )
    )
  );
}
```

---

## Testing Strategy

### Unit Tests

**Files to Create:**
- `backend/app/saas/tests/test_factory_workflow.py`
- `backend/app/saas/tests/test_ai_providers.py`
- `backend/app/saas/tests/test_autonomous_agent.py`

**Coverage:**
- Auto-registration logic
- Provider resolution
- Subtask execution
- Tool integration
- Approval workflow

### Integration Tests

**Test Scenarios:**
1. Import repository → Index → Analyze → Generate → Validate → Auto-register
2. AI Engineer plan → Implement → Auto-validate
3. Autonomous agent plan → Execute → Validate
4. Legacy factory migration
5. Provider switching and fallback

### Manual Testing (Linux/WSL 2)

**Prerequisites:**
```bash
# Install dependencies
cd click-task-factory
pip install -r requirements.txt

# Start database
export DATABASE_URL="sqlite:///data/taskforge.db"

# Start server
python -m backend.app.main
```

**Test Cases:**
1. Import a repository
2. Analyze and generate tasks
3. Verify tasks appear in library
4. Use AI Engineer on a project
5. Verify validation runs automatically
6. Configure AI providers
7. Test provider switching
8. Run legacy migration
9. Verify legacy tasks in library
10. Use autonomous agent (plan only for now)

---

## Implementation Order

**Week 1:**
1. Day 1-2: Phase 3.1 - Auto-register tasks
2. Day 3: Phase 3.2 - Connect AI Engineer to validation
3. Day 4: Phase 3.3 - Connect Autonomous Agent to validation
4. Day 5: Phase 3.4 - Merge legacy factory

**Week 2:**
1. Day 1-2: Phase 4.1 - Unified AI provider settings
2. Day 3: Phase 4.2 - Provider selection logic
3. Day 4: Phase 4.3 - Error handling
4. Day 5: Phase 8 - Update navigation and terminology

**Week 3:**
1. Day 1-2: Phase 5.1 - Subtask execution engine
2. Day 3: Phase 5.2 - Tool integration
3. Day 4: Phase 5.3 - Approval workflow
4. Day 5: Phase 5.4 - Git operations

**Week 4:**
1. Day 1-2: Testing and bug fixes
2. Day 3-4: Documentation
3. Day 5: Final review

---

## Risk Mitigation

**Risk 1: Windows Blocker**
- Mitigation: Implement based on code inspection, provide Linux testing instructions
- Fallback: User tests on WSL 2 or Linux VM

**Risk 2: Autonomous Agent Complexity**
- Mitigation: Implement incrementally, start with basic execution
- Fallback: Keep plan generation working, execution can be iterative

**Risk 3: Legacy Data Migration**
- Mitigation: Create backup before migration, test on copy first
- Fallback: Keep legacy files as reference if migration fails

**Risk 4: Provider Integration**
- Mitigation: Use existing well-tested providers (Gemini, Ollama)
- Fallback: Clear error messages if provider unavailable

---

## Success Criteria

**Phase 3 Success:**
- ✅ Generated tasks auto-appear in Task Library
- ✅ AI Engineer runs validation after implementation
- ✅ Autonomous Agent runs validation after subtasks
- ✅ Legacy tasks merged and visible

**Phase 4 Success:**
- ✅ Single unified AI provider settings page
- ✅ Provider switching works
- ✅ Fallback to secondary provider works
- ✅ Clear error messages

**Phase 5 Success:**
- ✅ Autonomous Agent executes subtasks
- ✅ Tools integrated and working
- ✅ Approval workflow functional
- ✅ Git operations working

**Phase 8 Success:**
- ✅ Navigation simplified
- ✅ Terminology simplified
- ✅ UI updated with new labels

---

## Ready for Implementation

This plan provides:
- ✅ Detailed implementation steps
- ✅ Code snippets for each change
- ✅ Integration points clearly identified
- ✅ Testing strategy
- ✅ Risk mitigation
- ✅ Success criteria

**Next Step:** Your approval to begin implementation.

**Note:** Implementation will require testing on Linux/WSL 2 due to Windows startup blocker. I will implement all code changes based on thorough code inspection and provide clear testing instructions.
