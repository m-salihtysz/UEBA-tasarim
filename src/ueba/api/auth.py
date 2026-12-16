"""SOC staff login through Keycloak (OIDC authorization code + PKCE, exchanged by the API).
The browser only holds an HttpOnly session cookie; the role comes from Keycloak, never from the client.
Enabled with UEBA_AUTH=keycloak (compose). Without it the API trusts X-Role headers (tests, offline use)."""
import base64
import hashlib
import json
import os
import secrets
import time
import urllib.parse
import urllib.request

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse, RedirectResponse

from ueba.policy.keycloak import Keycloak, KeycloakError

REALM, CLIENT = "soc", "ueba-dashboard"
ROLES = ("analyst", "admin", "auditor")               # admin = SOC manager
STAFF = [("analist", "Ayşe", "Analist", "analyst"), ("yonetici", "Mert", "Yönetici", "admin"),
         ("yonetici2", "Deniz", "Yedek Yönetici", "admin"), ("denetci", "Ece", "Denetçi", "auditor")]
COOKIE, STATE_COOKIE, SESSION_SECONDS = "ueba_session", "ueba_state", 8 * 3600
# name on the login form
TITLE = {"displayName": "Sezgi",
         "displayNameHtml": "Sezgi<br><small style='font-size:14px'>İç tehdit tespit ve müdahale</small>"}

router = APIRouter(prefix="/auth")
sessions: dict[str, dict] = {}                        # in memory: an API restart logs everyone out
pending: dict[str, tuple[str, float]] = {}            # state -> (PKCE verifier, expiry)


def enabled() -> bool:
    return os.environ.get("UEBA_AUTH") == "keycloak"


def session_of(request: Request) -> dict | None:
    s = sessions.get(request.cookies.get(COOKIE, ""))
    return s if s and s["expires"] > time.time() else None


def ensure_soc_realm(kc: Keycloak, ui_url: str, password: str) -> None:
    """Creates the staff realm, its three roles, the dashboard client and the demo accounts (idempotent)."""
    realm = kc._req("GET", f"/{REALM}")
    if realm is None:
        kc._req("POST", "", {"realm": REALM, "enabled": True, **TITLE, "sslRequired": "none",
                             "internationalizationEnabled": True, "supportedLocales": ["tr", "en"],
                             "defaultLocale": "tr"})
    elif realm.get("displayNameHtml") != TITLE["displayNameHtml"]:
        kc._req("PUT", f"/{REALM}", TITLE)          # an installation created under the old name
    have = {r["name"] for r in kc._req("GET", f"/{REALM}/roles")}
    for role in ROLES:
        if role not in have:
            kc._req("POST", f"/{REALM}/roles", {"name": role})
    if not kc._req("GET", f"/{REALM}/clients?clientId={CLIENT}"):
        kc._req("POST", f"/{REALM}/clients", {
            "clientId": CLIENT, "publicClient": True, "standardFlowEnabled": True, "directAccessGrantsEnabled": False,
            "redirectUris": [f"{ui_url}/api/auth/callback"],
            "attributes": {"pkce.code.challenge.method": "S256", "post.logout.redirect.uris": f"{ui_url}/"}})
    for username, first, last, role in STAFF:
        if kc._req("GET", f"/{REALM}/users?username={username}&exact=true"):
            continue
        kc._req("POST", f"/{REALM}/users", {
            "username": username, "enabled": True, "firstName": first, "lastName": last,
            "email": f"{username}@soc.example", "emailVerified": True,
            "credentials": [{"type": "password", "value": password, "temporary": False}]})
        user = kc._req("GET", f"/{REALM}/users?username={username}&exact=true")[0]
        kc._req("POST", f"/{REALM}/users/{user['id']}/role-mappings/realm", [kc._req("GET", f"/{REALM}/roles/{role}")])


def _claims(token: str) -> dict:
    """Payload of a token received directly from Keycloak over the back channel (not from the browser)."""
    body = token.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))


def _ui() -> str:
    return os.environ.get("UI_URL", "http://localhost:8080").rstrip("/")


def _record(repo, user: str, role: str, action: str) -> None:
    repo.audit(None, user, role, action, "session", {})
    repo.commit()


def get_repo_dep():
    from ueba.api.app import get_repo
    return get_repo()


@router.get("/login")
def login():
    try:
        kc = Keycloak.from_env()
        ensure_soc_realm(kc, _ui(), os.environ["SOC_USER_PASSWORD"])
    except KeycloakError as e:
        raise HTTPException(502, f"{e}. Keycloak açılışta 30-60 saniyede hazır olur.")
    now = time.time()
    for k in [k for k, v in pending.items() if v[1] < now]:
        del pending[k]
    state, verifier = secrets.token_urlsafe(24), secrets.token_urlsafe(48)
    pending[state] = (verifier, now + 600)
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip("=")
    query = urllib.parse.urlencode({"client_id": CLIENT, "response_type": "code", "scope": "openid",
                                    "redirect_uri": f"{_ui()}/api/auth/callback", "state": state,
                                    "code_challenge": challenge, "code_challenge_method": "S256"})
    resp = RedirectResponse(f"{kc.public_url}/realms/{REALM}/protocol/openid-connect/auth?{query}", 302)
    resp.set_cookie(STATE_COOKIE, state, max_age=600, httponly=True, samesite="lax")
    return resp


@router.get("/callback")
def callback(request: Request, code: str = "", state: str = "", repo=Depends(get_repo_dep)):
    verifier = pending.pop(state, (None, 0))[0]
    if not code or verifier is None or request.cookies.get(STATE_COOKIE) != state:
        return RedirectResponse(f"{_ui()}/", 302)
    kc = Keycloak.from_env()
    data = urllib.parse.urlencode({"grant_type": "authorization_code", "client_id": CLIENT, "code": code,
                                   "redirect_uri": f"{_ui()}/api/auth/callback", "code_verifier": verifier}).encode()
    try:
        tokens = kc._send(urllib.request.Request(f"{kc.url}/realms/{REALM}/protocol/openid-connect/token", data=data))
    except KeycloakError as e:
        raise HTTPException(502, str(e))
    claims = _claims(tokens["access_token"])
    granted = claims.get("realm_access", {}).get("roles", [])
    role = next((r for r in ROLES if r in granted), None)
    if role is None:
        raise HTTPException(403, "Bu hesabın SOC rolü yok.")
    sid = secrets.token_urlsafe(32)
    sessions[sid] = {"username": claims["preferred_username"], "name": claims.get("name", ""), "role": role,
                     "id_token": tokens.get("id_token", ""), "expires": time.time() + SESSION_SECONDS}
    _record(repo, claims["preferred_username"], role, "login")
    resp = RedirectResponse(f"{_ui()}/", 302)
    resp.set_cookie(COOKIE, sid, max_age=SESSION_SECONDS, httponly=True, samesite="lax")
    resp.delete_cookie(STATE_COOKIE)
    return resp


@router.get("/me")
def me(request: Request):
    if not enabled():
        return {"auth": False}
    s = session_of(request)
    if s is None:
        return JSONResponse({"detail": "oturum yok"}, 401)
    return {"auth": True, "username": s["username"], "name": s["name"], "role": s["role"]}


@router.get("/logout")
def logout(request: Request, repo=Depends(get_repo_dep)):
    s = sessions.pop(request.cookies.get(COOKIE, ""), None)
    if s:
        _record(repo, s["username"], s["role"], "logout")
    query = urllib.parse.urlencode({"client_id": CLIENT, "post_logout_redirect_uri": f"{_ui()}/",
                                    **({"id_token_hint": s["id_token"]} if s else {})})
    public = os.environ.get("KEYCLOAK_PUBLIC_URL", "http://localhost:8081").rstrip("/")
    resp = RedirectResponse(f"{public}/realms/{REALM}/protocol/openid-connect/logout?{query}", 302)
    resp.delete_cookie(COOKIE)
    return resp
