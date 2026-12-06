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
        self._stage = AgentStage.NEW
        self._plan: ExecutionPlan | None = None

    @property
    def stage(self) -> AgentStage:
        return self._stage

    def _get_ollama_session(self) -> ollama.Session:
        if self._ollama_session is None:
            url = ollama.server_url()
            self._ollama_session = ollama.Session(url, timeout_s=120)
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
