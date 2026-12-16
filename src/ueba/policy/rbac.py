"""Minimal role model: analyst (decides on cases), auditor (read-only + audit trail), admin (policy + appeal review).
admin is the SOC manager. With UEBA_AUTH=keycloak the role comes from the login session (ueba.api.auth)."""
PERMISSIONS = {
    "approve": {"analyst", "admin"},
    "feedback": {"analyst", "admin"},
    "appeal_submit": {"analyst", "admin"},
    "appeal_review": {"admin"},
    "block_privileged": {"admin"},
    "set_mode": {"admin"},
    "kill_switch": {"admin"},
    "read_audit": {"auditor", "admin"},
    "read_cases": {"analyst", "auditor", "admin"},
}


class Forbidden(Exception):
    pass


def require(role: str, permission: str) -> None:
    if role not in PERMISSIONS[permission]:
        raise Forbidden(f"role '{role}' may not '{permission}'")
