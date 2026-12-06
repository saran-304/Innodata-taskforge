"""Attach the SaaS layer to the existing FastAPI app (called once from app.main)."""

from __future__ import annotations

import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.saas import config as cfg
from app.saas import jobs

LOGGER = logging.getLogger("taskforge.saas")
STATE: dict = {"settings": None, "worker": None}


def install(app: FastAPI, settings) -> None:
    STATE["settings"] = settings
    from app.saas import (routes_agent, routes_ai, routes_approvals, routes_auth, routes_autonomous,
                           routes_devtasks, routes_factory, routes_github, routes_github_app, routes_repos,
                           routes_tasks, routes_workspaces)

    for module in (routes_auth, routes_workspaces, routes_repos, routes_github, routes_github_app, routes_tasks,
                   routes_ai, routes_devtasks, routes_approvals, routes_agent, routes_factory, routes_autonomous):
        app.include_router(module.router)
    # job handlers register themselves on import
    from app.saas import agent, autonomous_agent, factory_gen, repo_jobs  # noqa: F401

    previous = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(a):
        _startup()
        try:
            async with previous(a):
                yield
        finally:
            _shutdown()

    app.router.lifespan_context = lifespan


def _startup() -> None:
    if os.environ.get("TASKFORGE_AUTO_MIGRATE", "1") != "0":
        from app.saas.migrate import upgrade

        upgrade()
    prefix = f"{__import__('socket').gethostname()}:api:"
    n = jobs.interrupt_own(prefix)
    if n:
        LOGGER.warning("%d job(s) from a previous API process marked interrupted", n)
    if cfg.CONFIG.run_worker_in_process:
        STATE["worker"] = jobs.Worker(name="api").start()


def _shutdown() -> None:
    worker = STATE.get("worker")
    if worker:
        worker.stop()
    from app.saas import gemini, ollama

    # Gemini clients still open here belong to a job that did not finish within the worker's stop timeout or to
    # a connection test in flight: close their connection pools; such a request then fails as "client_closed".
    gemini.close_all()
    # Close any open Ollama sessions
    # (Ollama sessions are simpler and don't have a central registry like Gemini)
