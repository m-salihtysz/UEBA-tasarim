"""Keycloak as the company identity system: actions really disable logins of (fictional) employee accounts.
MockAdapter stays the code default; this adapter is selected with UEBA_ADAPTER=keycloak (the compose demo)."""
import json
import os
import urllib.error
import urllib.parse
import urllib.request

from ueba.policy.adapter import MockAdapter

OTP_ACTION = "CONFIGURE_TOTP"


class KeycloakError(Exception):
    pass


class Keycloak:
    """Minimal Admin REST client. Accounts are created on demand, named by pseudonym."""

    def __init__(self, url: str, admin: str, password: str, demo_password: str, public_url: str, realm: str = "sirket"):
        self.url, self.admin, self.password, self.realm = url.rstrip("/"), admin, password, realm
        self.demo_password, self.public_url = demo_password, public_url.rstrip("/")

    @classmethod
    def from_env(cls) -> "Keycloak":
        e = os.environ
        return cls(e["KEYCLOAK_URL"], e["KEYCLOAK_ADMIN"], e["KEYCLOAK_ADMIN_PASSWORD"], e["DEMO_USER_PASSWORD"],
                   e["KEYCLOAK_PUBLIC_URL"])

    @property
    def login_url(self) -> str:
        return f"{self.public_url}/realms/{self.realm}/account/"

    # --- plumbing ---
    def _send(self, req: urllib.request.Request):
        try:
            with urllib.request.urlopen(req, timeout=15) as r:
                body = r.read()
                return json.loads(body) if body else None
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            raise KeycloakError(f"Keycloak HTTP {e.code} ({req.get_method()} {req.selector})") from e
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            raise KeycloakError("Kimlik sistemine (Keycloak) ulaşılamıyor") from e

    def _token(self) -> str:
        data = urllib.parse.urlencode({"grant_type": "password", "client_id": "admin-cli", "username": self.admin,
                                       "password": self.password}).encode()
        r = self._send(urllib.request.Request(f"{self.url}/realms/master/protocol/openid-connect/token", data=data))
        if not r:
            raise KeycloakError("Keycloak admin oturumu açılamadı")
        return r["access_token"]

    def _req(self, method: str, path: str, body=None):
        req = urllib.request.Request(f"{self.url}/admin/realms{path}", method=method,
                                     data=None if body is None else json.dumps(body).encode(),
                                     headers={"Authorization": f"Bearer {self._token()}",
                                              "Content-Type": "application/json"})
        return self._send(req)

    # --- realm and users ---
    def ensure_realm(self) -> None:
        if self._req("GET", f"/{self.realm}") is None:
            self._req("POST", "", {"realm": self.realm, "enabled": True, "displayName": "Şirket Portalı",
                                   "sslRequired": "none", "internationalizationEnabled": True,
                                   "supportedLocales": ["tr", "en"], "defaultLocale": "tr"})

    def find(self, username: str):
        q = urllib.parse.urlencode({"username": username, "exact": "true"})
        found = self._req("GET", f"/{self.realm}/users?{q}")
        return found[0] if found else None

    def ensure_user(self, username: str) -> dict:
        self.ensure_realm()
        user = self.find(username)
        if user is None:
            self._req("POST", f"/{self.realm}/users", {
                "username": username, "enabled": True, "firstName": "Kurgusal", "lastName": "Çalışan",
                "email": f"{username}@sirket.example", "emailVerified": True,
                "credentials": [{"type": "password", "value": self.demo_password, "temporary": False}]})
            user = self.find(username)
        if user is None:
            raise KeycloakError("Keycloak hesabı oluşturulamadı")
        return user

    def update(self, username: str, **changes) -> None:
        user = self._req("GET", f"/{self.realm}/users/{self.ensure_user(username)['id']}")
        self._req("PUT", f"/{self.realm}/users/{user['id']}", {**user, **changes})

    def require_otp(self, username: str) -> None:
        user = self.ensure_user(username)
        creds = self._req("GET", f"/{self.realm}/users/{user['id']}/credentials") or []
        if not any(c["type"] == "otp" for c in creds):
            self.update(username, requiredActions=sorted({*user.get("requiredActions", []), OTP_ACTION}))

    def logout(self, username: str) -> None:
        self._req("POST", f"/{self.realm}/users/{self.ensure_user(username)['id']}/logout")

    def restore(self, username: str) -> None:
        keep = [a for a in self.ensure_user(username).get("requiredActions", []) if a != OTP_ACTION]
        self.update(username, enabled=True, requiredActions=keep)

    def status(self, username: str) -> dict:
        user = self.find(username)
        if user is None:
            return {"exists": False}
        sessions = self._req("GET", f"/{self.realm}/users/{user['id']}/sessions") or []
        creds = self._req("GET", f"/{self.realm}/users/{user['id']}/credentials") or []
        return {"exists": True, "enabled": user["enabled"], "sessions": len(sessions),
                "mfa_enrolled": any(c["type"] == "otp" for c in creds),
                "mfa_pending": OTP_ACTION in user.get("requiredActions", [])}


class KeycloakAdapter(MockAdapter):
    """Calls Keycloak first and records the call only if it succeeded."""

    def __init__(self, repo, kc: Keycloak):
        super().__init__(repo)
        self.kc = kc

    def require_mfa(self, user, key, t):
        self.kc.require_otp(user)
        return super().require_mfa(user, key, t)

    def revoke_sessions(self, user, key, t):
        self.kc.logout(user)
        return super().revoke_sessions(user, key, t)

    def disable_account(self, user, key, t):
        self.kc.update(user, enabled=False)
        return super().disable_account(user, key, t)

    def restore_account(self, user, key, t):
        self.kc.restore(user)
        return super().restore_account(user, key, t)
