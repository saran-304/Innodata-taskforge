"""Autonomous Task Agent: Task automation using Ollama.

This agent is designed for autonomous task creation and execution from user requirements.
It uses Ollama as the AI provider and follows a simpler workflow than the AI Engineer.

Workflow:
    requirements_input -> analyse -> plan -> execute_subtasks -> validate -> complete

The agent:
- Analyses user requirements
- Breaks down requirements into subtasks
- Executes subtasks autonomously (with human approval for risky operations)
- Validates outputs
- Maintains execution history
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.saas import agent_tools, gitsafe, jobs, ollama, sandbox
from app.saas import config as cfg
from app.saas.agent_tools import Toolbox, ToolError, WorkView
from app.saas.db import session_scope
from app.saas.jobs import JobCancelled, handler
from app.saas.models import (
    AIProviderConnection,
    AgentSession,
    AgentStep,
    ConnectedRepository,
    DevTask,
    DevTaskEvent,
    Job,
    RepositoryCommit,
    RepositoryIndex,
    UsageRecord,
    User,
)
from app.saas.repo_jobs import git_dir_of

MAX_SUBTASKS = 10
MAX_TURNS_PER_SUBTASK = 20
TOKEN_BUDGET = int(os.environ.get("AUTONOMOUS_AGENT_MAX_TOKENS", "500000"))


class AgentStage(str, Enum):
    NEW = "new"
    ANALYZING = "analyzing"
    PLANNING = "planning"
    PLANNED = "planned"
    EXECUTING = "executing"
    VALIDATING = "validating"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


class SubtaskStatus(str, Enum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    COMPLETED = "completed"
    FAILED = "failed"
    SKIPPED = "skipped"


@dataclass
class Subtask:
    id: str
    title: str
    description: str
    status: SubtaskStatus = SubtaskStatus.PENDING
    result: dict | None = None
    error: str | None = None
    started_at: str | None = None
    completed_at: str | None = None


@dataclass
class ExecutionPlan:
    requirements: str
    summary: str
    subtasks: list[Subtask] = field(default_factory=list)
    estimated_complexity: str = "medium"
    risks: list[str] = field(default_factory=list)
    validation_criteria: list[str] = field(default_factory=list)


class AutonomousAgentError(RuntimeError):
    pass


def provider_status(db, workspace_id: int) -> dict:
    """Check Ollama provider status."""
    url = ollama.server_url()
    model = ollama.default_model()
    result = ollama.check(url, model, timeout_s=10)
    return {
        "provider": ollama.PROVIDER,
        "configured": True,
        "model": model,
        "api_url": url,
        "connected": result.get("ok", False),
        "last_error": result.get("error", ""),
        "ready": result.get("ok", False),
        "allowed_models": ollama.allowed_models(),
    }


def resolve_provider(db, workspace_id: int, purpose: str = "autonomous") -> tuple[str, str]:
    """
    Resolve which AI provider to use based on workspace preference.
    Returns (provider_name, api_key_or_url).
    For autonomous agent, we prefer Ollama if available.
    """
    from app.saas import gemini

    # Get workspace preference
    pref_row = db.scalar(select(AIProviderConnection).where(
        AIProviderConnection.workspace_id == workspace_id,
        AIProviderConnection.provider == "preference"
    ))
    primary = pref_row.model if pref_row else "ollama"  # Default to Ollama for autonomous agent

    if primary == "ollama":
        # Try Ollama first
        ollama_url = ollama.server_url()
        if ollama_url:
            return "ollama", ollama_url
        # Fallback to Gemini
        row = db.scalar(select(AIProviderConnection).where(
            AIProviderConnection.workspace_id == workspace_id,
            AIProviderConnection.provider == "gemini"
        ))
        key = None
        if row and row.key_encrypted:
            from app.saas import security
            try:
                key = security.decrypt(row.key_encrypted)
            except ValueError:
                key = None
        if not key:
            key = gemini.server_key()
        if key:
            return "gemini", key
        raise RuntimeError("No AI provider configured: configure Ollama or add a Gemini API key")

    elif primary == "gemini":
        # Try Gemini first
        row = db.scalar(select(AIProviderConnection).where(
            AIProviderConnection.workspace_id == workspace_id,
            AIProviderConnection.provider == "gemini"
        ))
        key = None
        if row and row.key_encrypted:
            from app.saas import security
            try:
                key = security.decrypt(row.key_encrypted)
            except ValueError:
                key = None
        if not key:
            key = gemini.server_key()
        if key:
            return "gemini", key
        # Fallback to Ollama
        ollama_url = ollama.server_url()
        if ollama_url:
            return "ollama", ollama_url
        raise RuntimeError("No AI provider configured: add a Gemini API key or configure Ollama")

    else:
        raise RuntimeError(f"Unknown provider preference: {primary}")


class AutonomousAgent:
    """Autonomous task automation agent using Ollama."""

    def __init__(self, session_id: int, workspace_id: int, repository_id: int,
                 base_commit: str, log):
        self.session_id = session_id
        self.workspace_id = workspace_id
        self.repository_id = repository_id
        self.base_commit = base_commit
        self.log = log
        self.tokens_used = 0
        self._ollama_session: ollama.Session | None = None
        self._ai_provider: str = "ollama"  # Will be resolved on first use
        self._ai_config: str = ""  # API key or URL
        self._stage = AgentStage.NEW
        self._plan: ExecutionPlan | None = None

    @property
    def stage(self) -> AgentStage:
        return self._stage

    def _resolve_ai_provider(self) -> tuple[str, str]:
        """Resolve the AI provider to use (lazy resolution)."""
        if not self._ai_config:
            with session_scope() as db:
                provider, config = resolve_provider(db, self.workspace_id, "autonomous")
                self._ai_provider = provider
                self._ai_config = config
                self.log(f"Using AI provider: {provider}")
        return self._ai_provider, self._ai_config

    def _get_ollama_session(self) -> ollama.Session:
        if self._ollama_session is None:
            provider, config = self._resolve_ai_provider()
            if provider != "ollama":
                raise AutonomousAgentError(f"Provider is {provider}, not Ollama")
            self._ollama_session = ollama.Session(config, timeout_s=120)
        return self._ollama_session

    def _close_session(self) -> None:
        if self._ollama_session is not None:
            self._ollama_session.close()
            self._ollama_session = None

    def _record_step(self, kind: str, role: str, content: str = "",
                    data: dict | None = None, job_id: str = "") -> None:
        record(self.session_id, kind, role, content, data, job_id=job_id)

    def _check_cancel(self) -> None:
        with session_scope() as db:
            s = db.get(AgentSession, self.session_id)
            if s is None or s.cancel_requested:
                self._stage = AgentStage.CANCELLED
                raise JobCancelled("cancelled by user")

    def _call_ollama(self, messages: list[dict], config: dict) -> dict:
        """Call Ollama API with error handling and retry logic."""
        self._check_cancel()
        max_retries = 3
        for attempt in range(max_retries):
            try:
                session = self._get_ollama_session()
                model = ollama.check_model(ollama.default_model())
                response = session.generate(model, messages, config)
                usage = ollama.usage(response)
                self.tokens_used += usage["input_tokens"] + usage["output_tokens"]

                if self.tokens_used > TOKEN_BUDGET:
                    raise AutonomousAgentError(
                        f"Token budget exceeded: {self.tokens_used} > {TOKEN_BUDGET}"
                    )

                return response
            except ollama.OllamaError as exc:
                if attempt < max_retries - 1 and exc.kind in ("rate_limited", "timeout"):
                    wait_time = min(2 ** attempt, 10)
                    self._record_step("error", "system",
                                     f"Ollama error ({exc.kind}), retrying in {wait_time}s...",
                                     {"error": str(exc), "attempt": attempt + 1})
                    time.sleep(wait_time)
                    continue
                raise AutonomousAgentError(f"Ollama error: {exc}") from exc
            except Exception as exc:
                raise AutonomousAgentError(f"Unexpected error: {exc}") from exc

    def _extract_tool_calls(self, content: str) -> list[dict]:
        """Parse tool calls from model response (simple JSON-based format)."""
        tool_calls = []
        # Look for JSON blocks that might contain tool calls
        json_pattern = r'```json\s*(\{.*?\})\s*```'
        matches = re.findall(json_pattern, content, re.DOTALL)
        for match in matches:
            try:
                data = json.loads(match)
                if "tool" in data and "args" in data:
                    tool_calls.append(data)
            except json.JSONDecodeError:
                continue
        return tool_calls

    def _format_tool_result(self, tool_name: str, result: Any) -> str:
        """Format tool result for the model."""
        if isinstance(result, dict):
            return json.dumps(result, indent=2)
        return str(result)


def record(session_id: int, kind: str, role: str, content: str = "", data: dict | None = None,
           job_id: str = "", user_id: int | None = None, db=None) -> None:
    row = AgentStep(session_id=session_id, job_id=job_id or "", user_id=user_id, kind=kind, role=role,
                    content=str(content)[:20000], data=data or {})
    if db is not None:
        db.add(row)
        return
    with session_scope() as s:
        s.add(row)


@handler("autonomous.analyze")
def analyze_requirements(job: Job, log) -> dict:
    """Analyze user requirements and create an execution plan."""
    from app.saas.models import AgentSession

    ctx = _get_context(job, log)
    requirements = str((job.params or {}).get("requirements", ""))[:5000]

    if not requirements:
        raise AutonomousAgentError("No requirements provided")

    agent = AutonomousAgent(ctx.session_id, ctx.workspace_id, ctx.repository_id,
                           ctx.base_commit, log)
    agent._stage = AgentStage.ANALYZING
    agent._record_step("stage", "system", "Analyzing requirements",
                       {"stage": agent._stage.value, "requirements": requirements[:500]})

    try:
        with session_scope() as db:
            repo = db.get(ConnectedRepository, ctx.repository_id)
            commit = db.scalar(select(RepositoryCommit).where(
                RepositoryCommit.repository_id == repo.id,
                RepositoryCommit.sha == ctx.base_commit
            ))
            idx = db.scalar(select(RepositoryIndex).where(
                RepositoryIndex.commit_id == commit.id
            )) if commit else None

            if idx is None or idx.status != "ready":
                raise AutonomousAgentError("Repository commit is not indexed")

            # Build analysis prompt
            messages = [
                {
                    "role": "system",
                    "content": """You are an autonomous software engineering agent. Your task is to:
1. Understand the user's requirements
2. Break down the requirements into concrete subtasks
3. Identify risks and validation criteria
4. Estimate complexity

Respond with a JSON object in this format:
{
  "summary": "Brief summary of what needs to be done",
  "subtasks": [
    {
      "id": "ST1",
      "title": "Subtask title",
      "description": "What this subtask involves",
      "estimated_complexity": "low|medium|high"
    }
  ],
  "risks": ["Risk 1", "Risk 2"],
  "validation_criteria": ["How to validate the work"]
}"""
                },
                {
                    "role": "user",
                    "content": f"""Repository: {repo.full_name}
Commit: {ctx.base_commit[:12]}

Requirements:
{requirements}

Analyze these requirements and create an execution plan."""
                }
            ]

            response = agent._call_ollama(messages, {"temperature": 0.3, "max_output_tokens": 4096})
            content = response.get("message", {}).get("content", "")

            # Parse the response
            plan_data = _parse_json_response(content)
            plan = ExecutionPlan(
                requirements=requirements,
                summary=plan_data.get("summary", ""),
                subtasks=[
                    Subtask(
                        id=st.get("id", f"ST{i+1}"),
                        title=st.get("title", ""),
                        description=st.get("description", ""),
                    )
                    for i, st in enumerate(plan_data.get("subtasks", []))
                ],
                risks=plan_data.get("risks", []),
                validation_criteria=plan_data.get("validation_criteria", []),
            )

            # Save plan to session
            s = db.get(AgentSession, ctx.session_id)
            if s:
                s.plan = {
                    "requirements": requirements,
                    "summary": plan.summary,
                    "subtasks": [st.__dict__ for st in plan.subtasks],
                    "risks": plan.risks,
                    "validation_criteria": plan.validation_criteria,
                }
                s.stage = "planned"
            db.commit()

            agent._record_step("plan", "assistant", f"Plan created: {plan.summary}",
                             {"plan": s.plan if s else {}})
            agent._stage = AgentStage.PLANNED
            agent._close_session()

        return {
            "session_id": ctx.session_id,
            "subtasks": len(plan.subtasks),
            "summary": plan.summary,
        }

    except Exception as exc:
        agent._stage = AgentStage.FAILED
        agent._record_step("error", "system", f"Analysis failed: {exc}")
        agent._close_session()
        raise


def _parse_json_response(content: str) -> dict:
    """Extract JSON from model response."""
    # Try to find JSON in code blocks
    json_pattern = r'```(?:json)?\s*(\{.*?\})\s*```'
    matches = re.findall(json_pattern, content, re.DOTALL)
    if matches:
        try:
            return json.loads(matches[0])
        except json.JSONDecodeError:
            pass

    # Try to parse the whole content as JSON
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        # Fallback: try to find a JSON object
        start = content.find("{")
        end = content.rfind("}")
        if start >= 0 and end > start:
            try:
                return json.loads(content[start:end+1])
            except json.JSONDecodeError:
                pass

    raise AutonomousAgentError("Could not parse JSON from model response")


def _get_context(job: Job, log):
    """Get execution context from job."""
    from dataclasses import dataclass

    @dataclass
    class Context:
        session_id: int
        workspace_id: int
        repository_id: int
        base_commit: str

    sid = int((job.params or {}).get("session_id") or 0)
    with session_scope() as db:
        s = db.get(AgentSession, sid)
        if s is None:
            raise AutonomousAgentError("agent session not found")
        return Context(s.id, s.workspace_id, s.repository_id, s.base_commit)


def _validate_subtask(job: Job, session_id: int, subtask_id: str, work_tree: Path, log):
    """Run validation after a subtask completes."""
    from app.saas import sandbox

    info = sandbox.detect(work_tree)
    if info["runner"] != "pytest":
        log(f"Subtask {subtask_id}: validation skipped (not pytest)")
        return {"status": "skipped", "reason": "not_pytest"}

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


@handler("autonomous.execute")
def execute_subtasks(job: Job, log) -> dict:
    """Execute all subtasks in the plan."""
    from app.saas import agent_tools, gitsafe, repo_jobs
    from app.saas.agent_tools import Toolbox, WorkView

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
        git_dir = repo_jobs.git_dir_of(ctx.repository_id)
        work_tree = _get_agent_work_tree(git_dir, ctx.base_commit, ctx.session_id)

        # Create a feature branch for this execution
        branch_name = f"autonomous-agent-{ctx.session_id}"
        try:
            _create_branch(git_dir, ctx.base_commit, branch_name, log)
            agent._record_step("branch_created", "system",
                             f"Created branch: {branch_name}",
                             {"branch": branch_name})
        except Exception as exc:
            log(f"Failed to create branch: {exc}")
            # Continue without branch (non-fatal)

        # Create work view for tools
        work_view = WorkView(work_tree)

        # Create toolbox
        toolbox = Toolbox(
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
                # Execute subtask with AI-driven tool calling
                result = _execute_single_subtask(
                    agent, subtask_id, st, work_tree, toolbox, log
                )

                # Commit changes if any were made
                if result.get("status") == "completed" and result.get("changes"):
                    commit_msg = f"Autonomous agent: {title}\n\nSubtask {subtask_id}"
                    try:
                        _commit_changes(work_tree, commit_msg, log)
                        agent._record_step("commit", "system",
                                         f"Committed changes for {title}",
                                         {"subtask_id": subtask_id, "files": len(result.get("changes", []))})
                    except Exception as exc:
                        log(f"Failed to commit: {exc}")

                # Validate after subtask
                validation = _validate_subtask(job, ctx.session_id, subtask_id, work_tree, log)

                results.append({
                    "subtask_id": subtask_id,
                    "title": title,
                    "status": result.get("status", "unknown"),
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
                # Continue with next subtask
                continue

        # Generate final patch
        try:
            patch = _generate_patch(work_tree, ctx.base_commit, log)
            agent._record_step("patch_generated", "system",
                             "Generated final patch",
                             {"patch_size": len(patch.get("patch", ""))})
        except Exception as exc:
            log(f"Failed to generate patch: {exc}")
            patch = {"error": str(exc)}

        # Update session
        session.execution_results = results
        session.final_patch = patch
        session.stage = "completed"
        db.commit()

    agent._stage = AgentStage.COMPLETED
    agent._close_session()

    return {
        "session_id": ctx.session_id,
        "subtasks_executed": len(results),
        "completed": sum(1 for r in results if r.get("status") == "completed"),
        "failed": sum(1 for r in results if r.get("status") == "failed"),
        "patch_available": bool(patch.get("patch"))
    }


def _get_agent_work_tree(git_dir: Path, base_commit: str, session_id: int) -> Path:
    """Get or create an isolated work tree for the autonomous agent."""
    from app.saas import gitsafe
    import shutil

    root = Path(cfg.CONFIG.data_dir) / "agent" / str(session_id)
    work = root / "work"
    if (work / ".devfactory-worktree").is_file():
        return work

    # Create isolated clone
    root.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(work, ignore_errors=True)
    gitsafe.run_git(["clone", "-q", "-b", "none", str(git_dir), str(work)], timeout=600)
    gitsafe.run_git(["-C", str(work), "checkout", "-q", base_commit], timeout=60)
    (work / ".devfactory-worktree").write_text(base_commit)
    return work


def _is_risky_operation(tool_name: str, args: dict) -> tuple[bool, str]:
    """Check if an operation is risky and requires approval."""
    risky_patterns = {
        "delete": True,
        "remove": True,
        "uninstall": True,
        "drop": True,
        "truncate": True,
    }

    if tool_name == "write_file":
        path = args.get("path", "")
        # Risky if it's a config file or important infrastructure
        if any(x in path.lower() for x in ["config", "settings", ".env", "docker-compose", "kubernetes", "k8s"]):
            return True, f"Writing to configuration file: {path}"

    # Check if the path or content contains risky keywords
    for key, value in args.items():
        if isinstance(value, str):
            for pattern in risky_patterns:
                if pattern in value.lower():
                    return True, f"Operation contains risky keyword: {pattern}"

    return False, ""


def _build_execution_prompt(subtask: dict, work_tree: Path, toolbox) -> str:
    """Build the system prompt for AI-driven execution."""
    title = subtask.get("title", "")
    description = subtask.get("description", "")

    # Get repo overview
    try:
        overview = toolbox.repo_overview()
        repo_info = f"""
Repository Overview:
- Languages: {', '.join(overview.get('languages', []))}
- Top directories: {', '.join(overview.get('top_level', []))}
- Test framework: {overview.get('tests', {}).get('runner', 'unknown')}
"""
    except Exception:
        repo_info = "Repository overview unavailable."

    return f"""You are an autonomous software engineering agent. Your task is to execute a subtask from a development plan.

Subtask: {title}
Description: {description}

{repo_info}

Available Tools:
- read_file(path, start_line, end_line): Read a file from the work tree
- write_file(path, content): Create or overwrite a file
- replace_in_file(path, old_text, new_text): Replace exact text in a file
- search_code(query, regex, path_prefix): Search for code patterns
- list_files(path_prefix, limit): List files in the repository
- run_tests(selectors): Run pytest tests in the sandbox

Instructions:
1. First, read relevant files to understand the codebase
2. Identify what needs to be changed
3. Make the necessary modifications using write_file or replace_in_file
4. Run tests to verify your changes
5. If tests fail, analyze the failures and fix them
6. Continue until the subtask is complete

When you need to use a tool, respond with a JSON block like this:
```json
{{
  "tool": "tool_name",
  "args": {{
    "arg1": "value1",
    "arg2": "value2"
  }}
}}
```

After executing a tool, I will give you the result. Continue with the next tool call until the subtask is complete.

When the subtask is complete, respond with:
```json
{{
  "status": "complete",
  "summary": "Brief summary of what was done"
}}
```

If you encounter an error you cannot resolve, respond with:
```json
{{
  "status": "failed",
  "error": "Description of the error"
}}
```

Begin by analyzing the subtask and reading relevant files."""


def _execute_single_subtask(agent, subtask_id: str, subtask: dict, work_tree: Path, toolbox, log):
    """Execute a single subtask using AI-driven tool calling."""
    title = subtask.get("title", "")
    description = subtask.get("description", "")

    log(f"Executing subtask {subtask_id}: {title}")

    # Build initial prompt
    system_prompt = _build_execution_prompt(subtask, work_tree, toolbox)
    messages = [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": f"Begin executing subtask: {title}\n{description}"}
    ]

    turn = 0
    max_turns = MAX_TURNS_PER_SUBTASK
    changes_made = []

    while turn < max_turns:
        turn += 1
        agent._check_cancel()

        log(f"Turn {turn}/{max_turns}")

        try:
            # Call AI model
            provider, config = agent._resolve_ai_provider()
            if provider == "ollama":
                session = agent._get_ollama_session()
                model = ollama.check_model(ollama.default_model())
                response = session.generate(model, messages, {"temperature": 0.3, "max_output_tokens": 4096})
                content = response.get("message", {}).get("content", "")
            else:
                # For now, only Ollama is supported for autonomous agent
                raise AutonomousAgentError(f"Provider {provider} not yet supported for autonomous agent")

            log(f"AI response: {content[:200]}...")

            # Check for completion or failure
            if "status" in content.lower():
                try:
                    result_data = _parse_json_response(content)
                    if result_data.get("status") == "complete":
                        summary = result_data.get("summary", "Subtask completed")
                        log(f"Subtask {subtask_id} completed: {summary}")
                        return {
                            "status": "completed",
                            "summary": summary,
                            "turns": turn,
                            "changes": changes_made
                        }
                    elif result_data.get("status") == "failed":
                        error = result_data.get("error", "Unknown error")
                        log(f"Subtask {subtask_id} failed: {error}")
                        return {
                            "status": "failed",
                            "error": error,
                            "turns": turn
                        }
                except Exception:
                    pass  # Not a valid JSON response, continue processing

            # Extract tool calls
            tool_calls = agent._extract_tool_calls(content)

            if not tool_calls:
                # No tool calls, ask AI to clarify
                messages.append({"role": "assistant", "content": content})
                messages.append({"role": "user", "content": "Please use a tool to continue. Read a file first to understand the codebase."})
                continue

            # Execute tool calls
            messages.append({"role": "assistant", "content": content})

            for tool_call in tool_calls:
                tool_name = tool_call.get("tool")
                args = tool_call.get("args", {})

                # Check for risky operations
                is_risky, risk_reason = _is_risky_operation(tool_name, args)
                if is_risky:
                    log(f"Risky operation detected: {risk_reason}")
                    # For now, skip risky operations or require approval
                    # TODO: Integrate with approval workflow
                    tool_result = {"error": f"Risky operation requires approval: {risk_reason}"}
                else:
                    # Execute the tool
                    tool_result = _execute_tool_call(toolbox, tool_name, args, log)
                    if "error" not in tool_result:
                        if tool_name in ("write_file", "replace_in_file"):
                            changes_made.append({
                                "tool": tool_name,
                                "path": args.get("path", ""),
                                "turn": turn
                            })

                # Format result for AI
                result_text = agent._format_tool_result(tool_name, tool_result)
                messages.append({
                    "role": "user",
                    "content": f"Tool result for {tool_name}:\n{result_text}"
                })

                log(f"Executed {tool_name}: {str(tool_result)[:100]}...")

        except ollama.OllamaError as exc:
            log(f"Ollama error: {exc}")
            return {
                "status": "failed",
                "error": f"AI provider error: {exc}",
                "turns": turn
            }
        except Exception as exc:
            log(f"Unexpected error: {exc}")
            return {
                "status": "failed",
                "error": str(exc),
                "turns": turn
            }

    # Max turns reached
    log(f"Subtask {subtask_id} reached max turns ({max_turns})")
    return {
        "status": "incomplete",
        "error": f"Reached maximum turns ({max_turns}) without completion",
        "turns": turn,
        "changes": changes_made
    }


def _execute_tool_call(toolbox, tool_name: str, args, log):
    """Execute a tool call through the toolbox."""
    from app.saas.agent_tools import ToolError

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
