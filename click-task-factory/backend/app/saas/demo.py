"""Local-only demo mode for hackathon judging (off by default).

With ``DEVFACTORY_DEMO_MODE=1`` a visitor on the same machine can open the workspace without registering:
``POST /api/v1/auth/demo`` signs them in as a dedicated demo user with its own workspace. Nothing else
changes: every API route still requires a signed-in session, CSRF checks, workspace roles, the approval
gate for remote writes, and GitHub authorisation for private repositories.

The demo sign-in is refused unless ALL of these hold:

* demo mode is on, and ``TASKFORGE_ENV`` is not ``production`` -- unless ``DEVFACTORY_DEMO_ALLOW_PRODUCTION=1``,
  the explicit switch for the Docker Compose stack, which publishes the web port on 127.0.0.1 only;
* the ``Host`` header names localhost, 127.0.0.1 or ::1 (or a host listed in ``DEVFACTORY_DEMO_HOSTS``);
* the connection comes from a loopback or private address (Docker's bridge gateway for Compose);
* the request carries no proxy headers (X-Forwarded-For, Forwarded, X-Real-IP, X-Forwarded-Host): a
  reverse proxy in front means the server is reachable from elsewhere;
* a cross-site browser request is impossible: the call needs the ``X-DevFactory-Demo`` header (which forces
  a CORS preflight that this server does not answer) and any ``Origin`` must be a trusted host.

Never enable demo mode on an internet-facing deployment.
"""

from __future__ import annotations

import ipaddress
import os
from urllib.parse import urlsplit

from fastapi import Request

DEMO_EMAIL = "demo@devfactory.local"
DEMO_NAME = "Demo user"
DEMO_WORKSPACE = "Demo workspace"
LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
PROXY_HEADERS = ("x-forwarded-for", "x-forwarded-host", "forwarded", "x-real-ip")
# loopback and the private ranges Docker uses for its bridge gateways (RFC 1918, IPv6 unique local)
LOCAL_NETS = [ipaddress.ip_network(n) for n in ("127.0.0.0/8", "::1/128", "10.0.0.0/8", "172.16.0.0/12",
                                                 "192.168.0.0/16", "fc00::/7")]


def _on(name: str) -> bool:
    return (os.environ.get(name) or "").strip().lower() in ("1", "true", "yes", "on")


def enabled() -> tuple[bool, str]:
    if not _on("DEVFACTORY_DEMO_MODE"):
        return False, "demo mode is off (DEVFACTORY_DEMO_MODE)"
    env = (os.environ.get("TASKFORGE_ENV") or "development").strip().lower()
    if env == "production" and not _on("DEVFACTORY_DEMO_ALLOW_PRODUCTION"):
        return False, "demo mode is refused in production unless DEVFACTORY_DEMO_ALLOW_PRODUCTION=1"
    return True, ""


def trusted_hosts() -> set[str]:
    extra = {h.strip().lower() for h in (os.environ.get("DEVFACTORY_DEMO_HOSTS") or "").split(",") if h.strip()}
    return LOCAL_HOSTS | extra


def _hostname(value: str) -> str:
    value = (value or "").strip().lower()
    if not value:
        return ""
    return (urlsplit("//" + value).hostname or "") if "://" not in value else (urlsplit(value).hostname or "")


def trusted(request: Request) -> tuple[bool, str]:
    ok, why = enabled()
    if not ok:
        return False, why
    if _hostname(request.headers.get("host", "")) not in trusted_hosts():
        return False, "demo mode only answers requests addressed to localhost"
    if any(request.headers.get(h) for h in PROXY_HEADERS):
        return False, "demo mode is not available behind a reverse proxy"
    try:
        ip = ipaddress.ip_address(request.client.host if request.client else "")
    except ValueError:
        return False, "unknown client address"
    if getattr(ip, "ipv4_mapped", None):
        ip = ip.ipv4_mapped
    if not any(ip in net for net in LOCAL_NETS):
        return False, "demo mode only answers local connections"
    origin = request.headers.get("origin")
    if origin and _hostname(origin) not in trusted_hosts():
        return False, "cross-site requests are refused"
    return True, ""
