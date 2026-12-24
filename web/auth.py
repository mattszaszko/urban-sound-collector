"""Session-based role authentication for the web UI (admin | viewer)."""

from __future__ import annotations

import hashlib
import hmac
import html
import ipaddress
import os
import threading
import time
from collections import deque
from typing import Literal

from fastapi import Request
from fastapi.responses import HTMLResponse
from itsdangerous import BadSignature, SignatureExpired, URLSafeTimedSerializer

from core.host_identity import sensor_name

SESSION_COOKIE = "usc_session"
SESSION_MAX_AGE = 60 * 60 * 24 * 7  # 7 days

# Built-in fallbacks; the web UI refuses to start while either is still in use.
DEFAULT_ADMIN_PASSWORD = "changeme"
DEFAULT_SECRET_KEY = "change-me-please"
ALLOW_DEFAULTS_ENV = "USC_ALLOW_DEFAULT_SECRETS"

Role = Literal["admin", "viewer"]
ROLES: tuple[Role, ...] = ("admin", "viewer")


def _serializer() -> URLSafeTimedSerializer:
    secret = os.environ.get("SECRET_KEY", DEFAULT_SECRET_KEY)
    return URLSafeTimedSerializer(secret)


def _password_digest(password: str) -> str:
    """Stable digest for comparing rotated passwords (not for storage at rest)."""
    secret = os.environ.get("SECRET_KEY", DEFAULT_SECRET_KEY).encode("utf-8")
    return hmac.new(secret, password.encode("utf-8"), hashlib.sha256).hexdigest()


def admin_password() -> str:
    return os.environ.get("USC_PASSWORD", DEFAULT_ADMIN_PASSWORD)


def viewer_password() -> str:
    return os.environ.get("USC_VIEWER_PASSWORD", "").strip()


def viewer_share_token() -> str:
    """Optional portfolio/demo link secret (not the viewer password)."""
    return os.environ.get("USC_VIEWER_SHARE_TOKEN", "").strip()


def verify_viewer_share_token(token: str) -> bool:
    """True if token matches USC_VIEWER_SHARE_TOKEN and viewer login is configured."""
    expected = viewer_share_token()
    if not expected or not viewer_password():
        return False
    if not isinstance(token, str) or not token:
        return False
    # Digest compare so length mismatch cannot raise from compare_digest.
    return hmac.compare_digest(
        _password_digest(token),
        _password_digest(expected),
    )


def password_for_role(role: Role) -> str:
    if role == "admin":
        return admin_password()
    return viewer_password()


def make_session_cookie(password: str, role: Role) -> str:
    if role not in ROLES:
        raise ValueError(f"invalid role: {role}")
    return _serializer().dumps(
        {"role": role, "pw_hash": _password_digest(password)}
    )


def _load_session(request: Request) -> dict | None:
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    try:
        data = _serializer().loads(token, max_age=SESSION_MAX_AGE)
    except (BadSignature, SignatureExpired):
        return None
    if not isinstance(data, dict):
        return None
    role = data.get("role")
    pw_hash = data.get("pw_hash")
    # Legacy cookies had {"authed": True, "pw_hash": hash(password)} — reject them.
    if role not in ROLES or not isinstance(pw_hash, str):
        return None
    expected = password_for_role(role)  # type: ignore[arg-type]
    if not expected:
        return None
    if not hmac.compare_digest(pw_hash, _password_digest(expected)):
        return None
    return data


def is_authenticated(request: Request) -> bool:
    return _load_session(request) is not None


def get_role(request: Request) -> Role | None:
    data = _load_session(request)
    if not data:
        return None
    role = data.get("role")
    return role if role in ROLES else None  # type: ignore[return-value]


def is_admin(request: Request) -> bool:
    return get_role(request) == "admin"


def is_viewer(request: Request) -> bool:
    return get_role(request) == "viewer"


def verify_login(role: str, password: str) -> Role | None:
    """Return the role if credentials match, else None."""
    if role not in ROLES:
        return None
    expected = password_for_role(role)  # type: ignore[arg-type]
    if not expected:
        return None
    # Compare digests so length mismatch cannot raise from compare_digest.
    if not hmac.compare_digest(_password_digest(password), _password_digest(expected)):
        return None
    return role  # type: ignore[return-value]


LOGIN_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>{sensor_name} · Sign in</title>
<link rel="icon" type="image/svg+xml" href="/static/brand/sensor-icon.svg">
<link rel="icon" type="image/png" sizes="32x32" href="/static/brand/sensor-icon-32.png">
<link rel="apple-touch-icon" href="/static/brand/sensor-icon-180.png">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Pacifico&text=blissplot.&display=swap">
<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Plus+Jakarta+Sans:wght@400;500;600;700&display=swap">
<style>
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{font-family:"Plus Jakarta Sans",system-ui,sans-serif;background:#0f172a;color:#f1f5f9;
       display:flex;align-items:center;justify-content:center;min-height:100vh;
       padding:1rem}}
  .card{{background:#1e293b;border-radius:12px;padding:2rem;width:min(90vw,380px);
        box-shadow:0 4px 24px #0008}}
  .brand{{display:flex;align-items:center;gap:.65rem;margin-bottom:.85rem}}
  .brand img{{width:2.25rem;height:2.25rem;display:block;line-height:0;
             border:0;box-shadow:none;background:transparent;object-fit:contain}}
  .brand-mark{{display:inline-flex;align-items:center;gap:.45rem;line-height:1}}
  h1{{margin:0;padding:0;font-size:1.6rem;color:#f1f5f9;font-family:"Pacifico",cursive;
     font-weight:400;line-height:1;position:relative;top:-.15rem}}
  .brand-dot{{color:#5ccb9f}}
  .brand-beta{{display:inline-flex;align-items:center;justify-content:center;
              padding:.18rem .42rem;border-radius:999px;line-height:1;
              font-size:.58rem;font-weight:750;letter-spacing:.06em;text-transform:uppercase;
              color:#5ccb9f;background:rgba(92,203,159,.16);
              border:1px solid rgba(92,203,159,.45)}}
  .sub{{font-size:.8rem;color:#94a3b8;margin-bottom:1.25rem;line-height:1.4}}
  .role-toggle{{display:flex;gap:.35rem;margin-bottom:1rem;background:#0f172a;
               border:1px solid #334155;border-radius:8px;padding:.25rem}}
  .role-toggle label{{flex:1;text-align:center;padding:.55rem .4rem;border-radius:6px;
                     font-size:.85rem;font-weight:600;cursor:pointer;color:#94a3b8}}
  .role-toggle input{{position:absolute;opacity:0;pointer-events:none}}
  .role-toggle label:has(input:checked){{background:#5ccb9f;color:#2a2a33}}
  input[type=password]{{width:100%;padding:.75rem;border:1px solid #334155;border-radius:8px;
        background:#0f172a;color:#f1f5f9;font-size:1rem;margin-bottom:1rem}}
  button[type=submit]{{width:100%;padding:.75rem;background:#5ccb9f;border:none;border-radius:8px;
         color:#2a2a33;font-size:1rem;cursor:pointer;font-weight:600;font-family:inherit}}
  button[type=submit]:hover{{background:#45b98b}}
  .err{{color:#f87171;font-size:.875rem;margin-bottom:1rem}}
  .hint{{font-size:.72rem;color:#64748b;margin-top:.85rem;line-height:1.4}}
</style>
</head>
<body>
<div class="card">
  <div class="brand">
    <img src="/static/brand/logo.svg" alt="">
    <div class="brand-mark">
      <h1>blissplot<span class="brand-dot">.</span></h1>
      <span class="brand-beta">Beta</span>
    </div>
  </div>
  <p class="sub">Choose how you want to sign in.</p>
  {error}
  <form method="post" action="/login">
    <div class="role-toggle" role="radiogroup" aria-label="Sign-in mode">
      <label><input type="radio" name="role" value="admin" {admin_checked}> Admin</label>
      <label><input type="radio" name="role" value="viewer" {viewer_checked}> Viewer</label>
    </div>
    <input type="password" name="password" placeholder="Password" autofocus required>
    <button type="submit">Sign in</button>
  </form>
  <p class="hint">Admin can start/stop recordings and change settings.
  Viewer can browse, download, inspect, and generate reports (read-only).</p>
</div>
</body>
</html>"""


def login_page(
    error: str = "",
    *,
    role: str = "admin",
    status_code: int = 200,
    headers: dict[str, str] | None = None,
) -> HTMLResponse:
    err_html = f'<p class="err">{error}</p>' if error else ""
    selected = role if role in ROLES else "admin"
    return HTMLResponse(
        LOGIN_HTML.format(
            error=err_html,
            sensor_name=html.escape(sensor_name(os.environ.get("PUBLIC_URL", ""))),
            admin_checked="checked" if selected == "admin" else "",
            viewer_checked="checked" if selected == "viewer" else "",
        ),
        status_code=status_code,
        headers=headers,
    )


# ---------------------------------------------------------------------------
# Startup safety
# ---------------------------------------------------------------------------

def insecure_settings() -> list[str]:
    """Problems that make the site unsafe to expose (empty list when fine)."""
    problems: list[str] = []
    password = os.environ.get("USC_PASSWORD", "").strip()
    secret = os.environ.get("SECRET_KEY", "").strip()
    if not password or password == DEFAULT_ADMIN_PASSWORD:
        problems.append("USC_PASSWORD is missing or still the default 'changeme'")
    if not secret or secret == DEFAULT_SECRET_KEY:
        problems.append("SECRET_KEY is missing or still the default 'change-me-please'")
    elif len(secret) < 16:
        problems.append("SECRET_KEY is shorter than 16 characters")
    return problems


def check_startup_secrets() -> None:
    """Refuse to run with default secrets unless explicitly allowed (local dev only)."""
    problems = insecure_settings()
    if not problems or os.environ.get(ALLOW_DEFAULTS_ENV, "").strip() == "1":
        return
    raise RuntimeError(
        "Refusing to start the web UI: "
        + "; ".join(problems)
        + ". Set them in .env (see .env.example). For local development only, "
        + f"set {ALLOW_DEFAULTS_ENV}=1."
    )


# ---------------------------------------------------------------------------
# Client identity behind the Cloudflare tunnel
# ---------------------------------------------------------------------------

def _from_local_proxy(request: Request) -> bool:
    """True when the TCP peer is this machine (cloudflared runs on the Pi)."""
    host = request.client.host if request.client else ""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def client_ip(request: Request) -> str:
    """Visitor IP. Cloudflare's header is only trusted from the local tunnel,
    so someone on the LAN can't fake it to dodge the login lockout."""
    if _from_local_proxy(request):
        forwarded = (request.headers.get("cf-connecting-ip") or "").strip()
        if forwarded:
            return forwarded
    return request.client.host if request.client else "unknown"


def request_is_https(request: Request) -> bool:
    """True for direct HTTPS or HTTPS terminated by the local tunnel."""
    if request.url.scheme == "https":
        return True
    if _from_local_proxy(request):
        proto = (request.headers.get("x-forwarded-proto") or "").lower()
        visitor = (request.headers.get("cf-visitor") or "").lower()
        return proto == "https" or '"scheme":"https"' in visitor.replace(" ", "")
    return False


# ---------------------------------------------------------------------------
# Login lockout
# ---------------------------------------------------------------------------

class LoginThrottle:
    """Lock an IP out after ``max_failures`` wrong passwords within ``window_s``."""

    def __init__(self, *, max_failures: int = 5, window_s: float = 15 * 60) -> None:
        self.max_failures = max_failures
        self.window_s = window_s
        self._failures: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> deque[float]:
        q = self._failures.setdefault(key, deque())
        while q and now - q[0] > self.window_s:
            q.popleft()
        return q

    def retry_after(self, key: str, *, now: float | None = None) -> int:
        """Seconds until ``key`` may try again (0 when allowed)."""
        now = time.monotonic() if now is None else now
        with self._lock:
            q = self._recent(key, now)
            if len(q) < self.max_failures:
                return 0
            return max(1, int(self.window_s - (now - q[0])) + 1)

    def record_failure(self, key: str, *, now: float | None = None) -> None:
        now = time.monotonic() if now is None else now
        with self._lock:
            self._recent(key, now).append(now)
            if len(self._failures) > 10_000:  # bound memory under a scan
                for stale in [k for k, q in self._failures.items() if not q][:5000]:
                    self._failures.pop(stale, None)

    def reset(self, key: str) -> None:
        with self._lock:
            self._failures.pop(key, None)


LOGIN_THROTTLE = LoginThrottle()

