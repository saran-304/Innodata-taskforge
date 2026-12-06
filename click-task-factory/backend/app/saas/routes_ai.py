"""/api/v1: per-workspace AI provider credentials (encrypted) and real connection tests.

Only providers with a working adapter in ``taskforge/llm.py`` are offered
(Groq, Anthropic). A provider is shown as connected only after a real request
succeeded; keys never leave the server.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.saas import ratelimit, security
from app.saas.db import get_db
from app.saas.deps import audit, require_role, require_user
from app.saas.models import AIProviderConnection, User, utcnow
from taskforge import llm

router = APIRouter(prefix="/api/v1", tags=["ai"])
SUPPORTED = tuple(llm.KEY_ENV)  # ("groq", "anthropic")
PLANNED = ("openai", "gemini", "openrouter")


class ProviderIn(BaseModel):
    api_key: str = Field(min_length=10, max_length=400)
    model: str = Field(default="", max_length=120)


def _payload(row: AIProviderConnection) -> dict:
    return {
        "provider": row.provider,
        "model": row.model or llm.DEFAULT_MODELS.get(row.provider, ""),
        "key_hint": row.key_hint,
        "last_test_ok": row.last_test_ok,
        "last_tested_at": row.last_tested_at.isoformat() if row.last_tested_at else None,
        "last_error": row.last_error,
        "connected": bool(row.last_test_ok),
    }


def _provider(provider: str) -> str:
    if provider not in SUPPORTED:
        raise HTTPException(status_code=404, detail=f"unsupported provider; implemented: {', '.join(SUPPORTED)}")
    return provider


@router.get("/workspaces/{workspace_id}/ai/providers")
def list_providers(workspace_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id)
    rows = db.scalars(select(AIProviderConnection).where(AIProviderConnection.workspace_id == workspace_id)).all()
    server = llm.provider_status()
    return {
        "workspace": [_payload(r) for r in rows],
        "server_environment": server,  # key presence only, never values
        "supported": list(SUPPORTED),
        "planned": list(PLANNED),
        "mode": "ai" if any(r.last_test_ok for r in rows) else "non-ai (no provider passed a connection test)",
    }


@router.put("/workspaces/{workspace_id}/ai/providers/{provider}")
def save_provider(workspace_id: int, provider: str, body: ProviderIn, request: Request,
                  user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id, "admin")
    provider = _provider(provider)
    row = db.scalar(select(AIProviderConnection).where(
        AIProviderConnection.workspace_id == workspace_id, AIProviderConnection.provider == provider))
    if row is None:
        row = AIProviderConnection(workspace_id=workspace_id, provider=provider, key_encrypted="")
        db.add(row)
    key = body.api_key.strip()
    row.key_encrypted = security.encrypt(key)
    row.key_hint = security.key_hint(key)
    row.model = body.model.strip()
    row.last_test_ok, row.last_tested_at, row.last_error = None, None, ""
    audit(db, request, "ai_provider.saved", user=user, workspace_id=workspace_id, target_type="ai_provider", target_id=provider)
    db.commit()
    return _payload(row)


@router.delete("/workspaces/{workspace_id}/ai/providers/{provider}")
def delete_provider(workspace_id: int, provider: str, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id, "admin")
    row = db.scalar(select(AIProviderConnection).where(
        AIProviderConnection.workspace_id == workspace_id, AIProviderConnection.provider == _provider(provider)))
    if row is None:
        raise HTTPException(status_code=404, detail="no stored credential for this provider")
    db.delete(row)
    audit(db, request, "ai_provider.deleted", user=user, workspace_id=workspace_id, target_type="ai_provider", target_id=provider)
    db.commit()
    return {"deleted": provider}


@router.post("/workspaces/{workspace_id}/ai/providers/{provider}/test",
             dependencies=[Depends(ratelimit.limit("ai-test", 10, 300))])
def test_provider(workspace_id: int, provider: str, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    require_role(db, user, workspace_id, "admin")
    row = db.scalar(select(AIProviderConnection).where(
        AIProviderConnection.workspace_id == workspace_id, AIProviderConnection.provider == _provider(provider)))
    if row is None:
        raise HTTPException(status_code=404, detail="save a key for this provider first")
    try:
        key = security.decrypt(row.key_encrypted)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    result = llm.check_provider(provider, timeout=30, api_key=key, model=row.model or None)
    row.last_test_ok = bool(result.get("ok"))
    row.last_tested_at = utcnow()
    row.last_error = (result.get("error") or "")[:300]
    audit(db, request, "ai_provider.tested", user=user, workspace_id=workspace_id, target_type="ai_provider",
          target_id=provider, details={"ok": row.last_test_ok, "error_kind": result.get("error_kind")})
    db.commit()
    return {**_payload(row), "result": {k: v for k, v in result.items() if k != "reply_excerpt"}}
