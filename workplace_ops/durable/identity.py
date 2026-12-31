"""Single-process OIDC backend for the isolated, loopback-only expense demo."""
from base64 import urlsafe_b64encode
from dataclasses import asdict, dataclass
from hashlib import sha256
import os
from pathlib import Path
from secrets import compare_digest, token_urlsafe
from threading import Lock
from time import time
from urllib.parse import urlencode
from uuid import UUID

from cachetools import TTLCache
from fastapi import Depends, FastAPI, HTTPException, Request
from pydantic import BaseModel, ConfigDict, Field
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse, Response
import httpx
import jwt
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.concurrency import run_in_threadpool

from .. import ai
from . import receipt_ocr
from .api import invoke, router
from .ledger import Account, Ledger, TENANTS, use_expense_llm

WEB = Path(__file__).resolve().parents[2] / "web"
PERFORMANCE = os.getenv("EXPENSE_PROFILE") == "performance"
ORIGIN = "http://127.0.0.1:18221" if PERFORMANCE else "http://127.0.0.1:8011"
ISSUER = ("http://localhost:8288" if PERFORMANCE else "http://localhost:8188") + "/realms/expenses"
OIDC = "/protocol/openid-connect"
CLIENT = "expense-web"
CALLBACK = ORIGIN + "/auth/callback"
COOKIE = "workplace_expense_session"
FLOW = "workplace_expense_flow"
MAX_AGE = 900


@dataclass(frozen=True)
class Session:
    account: Account
    csrf: str
    expires: int


def identity_from(token, key, nonce):
    claims = jwt.decode(token, key, algorithms=["RS256"], audience=CLIENT, issuer=ISSUER,
                        options={"require": ["iss", "aud", "iat", "exp", "sub", "nonce", "azp"],
                                 "strict_aud": True})
    if claims["azp"] != CLIENT or not compare_digest(nonce, claims["nonce"]):
        raise ValueError("Unconfirmed sign-in")
    name = claims.get("preferred_username")
    roles = claims.get("expense_roles")
    if (not isinstance(name, str) or not name or not isinstance(roles, list)
            or not all(isinstance(r, str) for r in roles) or not claims["sub"]):
        raise ValueError("Missing identity or roles")
    memberships = [r.removeprefix("tenant-") for r in roles if r.startswith("tenant-")]
    if len(memberships) != 1 or memberships[0] not in TENANTS:
        raise HTTPException(403, "Exactly one known expense organization is required.")
    # A read-only administrator never inherits spending authority.
    role = next((r for r in ("administrator", "reviewer", "employee") if r in roles), None)
    if not role:
        raise HTTPException(403, "No expense role assigned.")
    account = Account(claims["sub"], name, role, memberships[0])
    return Session(account, token_urlsafe(32), claims["exp"])


class Login:
    def __init__(self, internal):
        self.base = internal + "/realms/expenses" + OIDC
        self.keys = jwt.PyJWKClient(self.base + "/certs", timeout=5)
        self.lock = Lock()
        self.flows = TTLCache(maxsize=256, ttl=300)
        self.sessions = TTLCache(maxsize=512, ttl=MAX_AGE)

    def start(self):
        handle, state, nonce, verifier = (token_urlsafe(48) for _ in range(4))
        with self.lock:
            self.flows[handle] = state, nonce, verifier
        challenge = urlsafe_b64encode(sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        query = urlencode(dict(client_id=CLIENT, response_type="code", redirect_uri=CALLBACK,
                               scope="openid profile", prompt="login", state=state, nonce=nonce,
                               code_challenge_method="S256", code_challenge=challenge))
        response = RedirectResponse(ISSUER + OIDC + "/auth?" + query, status_code=303)
        response.set_cookie(FLOW, handle, httponly=True, samesite="lax", max_age=300,
                            path="/auth/callback")
        return response

    def exchange(self, code, nonce, verifier):
        response = httpx.post(self.base + "/token", timeout=8, trust_env=False, data={
            "grant_type": "authorization_code", "code": code, "client_id": CLIENT,
            "redirect_uri": CALLBACK, "code_verifier": verifier})
        response.raise_for_status()
        token = response.json()["id_token"]
        key = self.keys.get_signing_key_from_jwt(token)
        return identity_from(token, key.key, nonce)

    def finish(self, request: Request, state: str = "", code: str = "", iss: str = ""):
        with self.lock:
            flow = self.flows.pop(request.cookies.get(FLOW), None)
        if (not flow or not code or not state.isascii() or not compare_digest(state, flow[0])
                or (iss and iss != ISSUER)):
            raise HTTPException(400, "Sign-in expired or invalid. Reopen /expenses.")
        try:
            session = self.exchange(code, flow[1], flow[2])
        except (httpx.HTTPError, jwt.PyJWTError, ValueError, TypeError, KeyError) as exc:
            raise HTTPException(401, "Unable to verify sign-in. Reopen /expenses.") from exc
        sid = token_urlsafe(32)
        with self.lock:
            self.sessions.pop(request.cookies.get(COOKIE), None)
            self.sessions[sid] = session
        response = RedirectResponse("/expenses", status_code=303)
        response.delete_cookie(FLOW, path="/auth/callback")
        response.set_cookie(COOKIE, sid, httponly=True, samesite="lax", max_age=MAX_AGE)
        return response

    def current(self, request: Request):
        with self.lock:
            session = self.sessions.get(request.cookies.get(COOKIE))
        if session is None or session.expires <= time():
            raise HTTPException(401, "Sign in again.")
        if request.method not in {"GET", "HEAD"}:
            if (request.headers.get("origin") != ORIGIN or
                    not compare_digest(request.headers.get("x-expense-csrf", "").encode(),
                                       session.csrf.encode())):
                raise HTTPException(403, "Reload the page before submitting.")
        return session


def create_app(ledgers=None):
    if ledgers is None:
        ledgers = {
            "north": Ledger(os.environ["WORKPLACE_PG_DSN"], tenant="north"),
            "south": Ledger(os.environ["WORKPLACE_SOUTH_PG_DSN"], tenant="south"),
        }
    for tenant, ledger in ledgers.items():
        if tenant not in TENANTS or ledger.tenant != tenant:
            raise ValueError("Invalid expense organization configuration.")
        ledger.initialize()
    internal = {"compose": "http://identity:8080", "local": "http://127.0.0.1:8188"}
    login = Login(internal[os.getenv("EXPENSE_IDP", "local")])
    app = FastAPI(openapi_url=None, docs_url=None, redoc_url=None)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "api"] if PERFORMANCE else ["127.0.0.1"])
    app.add_api_route("/auth/login", login.start, methods=["GET"])
    app.add_api_route("/auth/callback", login.finish, methods=["GET"])

    @app.middleware("http")
    async def headers(request: Request, call_next):
        result = await call_next(request)
        result.headers["Cache-Control"] = "no-store"
        result.headers["Referrer-Policy"] = "no-referrer"
        result.headers["Content-Security-Policy"] = "default-src 'self'; frame-ancestors 'none'; base-uri 'none'"
        return result

    @app.get("/api/health")
    def health():
        return {"status": "ok"}

    @app.get("/static/{asset}")
    def assets(asset: str):
        if asset not in {"expenses.css", "styles.css", "expenses.js"}:
            raise HTTPException(404)
        return FileResponse(WEB / asset)

    @app.get("/")
    @app.get("/expenses")
    def dashboard(request: Request):
        try:
            login.current(request)
        except HTTPException:
            return RedirectResponse("/auth/login", status_code=303)
        return FileResponse(WEB / "expenses.html")

    @app.post("/auth/logout")
    def logout(request: Request, session=Depends(login.current)):
        with login.lock:
            login.sessions.pop(request.cookies.get(COOKIE), None)
        query = urlencode(dict(client_id=CLIENT, post_logout_redirect_uri=ORIGIN + "/expenses"))
        response = JSONResponse({"end_session": ISSUER + OIDC + "/logout?" + query})
        response.delete_cookie(COOKIE)
        return response

    @app.get("/api/ai/config")
    def configuration(session=Depends(login.current)):
        live = use_expense_llm()
        return dict(account=asdict(session.account), csrf=session.csrf,
                    expense_backend="postgres", expense_tools=os.getenv("WORKPLACE_EXPENSE_TOOLS"),
                    expense_mode="ollama-local" if live else "deterministic",
                    expense_model=ai.model_name() if live else "naive-bayes")

    def scoped(session=Depends(login.current)):
        ledger = ledgers.get(session.account.tenant)
        if ledger is None:
            raise HTTPException(403, "Expense organization unavailable.")
        return ledger.as_user(session.account)


    class PolicyChange(BaseModel):
        model_config = ConfigDict(extra="forbid", strict=True)
        version: int = Field(ge=1)
        travel: int = Field(ge=1, le=10000000)
        software: int = Field(ge=1, le=10000000)
        supplies: int = Field(ge=1, le=10000000)

    @app.get("/api/expense-policies")
    def current_policies(db=Depends(scoped)):
        return invoke(db.policies)

    @app.get("/api/expense-policies/history")
    def policy_history(db=Depends(scoped)):
        return invoke(db.policy_history)

    @app.post("/api/expense-policies")
    def update_policies(body: PolicyChange, db=Depends(scoped)):
        return invoke(db.update_policy, body.version, {
            "travel": body.travel, "software": body.software, "supplies": body.supplies
        })

    @app.get("/api/erp-status/{run_id}")
    def erp_status(run_id: UUID, db=Depends(scoped)):
        return invoke(db.erp_status, run_id)

    @app.get("/api/erp-status/{run_id}/events")
    def erp_events(run_id: UUID, db=Depends(scoped)):
        return invoke(db.erp_events, run_id)

    @app.post("/api/erp-status/{run_id}/retry")
    def erp_retry(run_id: UUID, db=Depends(scoped)):
        return invoke(db.retry_erp, run_id)

    @app.get("/api/receipts/sample.png")
    def sample_receipt(db=Depends(scoped)):
        invoke(db.require_submitter)
        return Response(receipt_ocr.sample(), media_type="image/png")

    @app.post("/api/receipts/scan")
    async def scan_receipt(request: Request, db=Depends(scoped)):
        invoke(db.require_submitter)
        mime = request.headers.get("content-type", "").partition(";")[0].strip().lower()
        if mime not in receipt_ocr.FORMATS:
            raise HTTPException(415, "Upload a PNG or JPEG receipt.")
        data = bytearray()
        async for chunk in request.stream():
            if len(data) + len(chunk) > receipt_ocr.MAX_BYTES:
                raise HTTPException(413, "The receipt exceeds 4 MiB.")
            data.extend(chunk)
        try:
            result = await run_in_threadpool(receipt_ocr.scan, data, mime)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
        except receipt_ocr.ScanUnavailable as exc:
            raise HTTPException(503, str(exc)) from exc
        return await run_in_threadpool(invoke, db.save_scan, result)

    app.include_router(router(None, authorized_ledger=scoped))
    if PERFORMANCE:
        from .http_metrics import install
        install(app)
    return app
