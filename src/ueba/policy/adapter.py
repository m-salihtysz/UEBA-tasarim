"""Action adapters. Only MockAdapter exists: it records the call in the database and touches nothing real."""
from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime


@dataclass
class AdapterResult:
    ok: bool
    duplicate: bool
    reversible: bool
    compensable: bool


class ActionAdapter(ABC):
    """require_mfa and disable_account are reversible; revoke_sessions is irreversible (only compensable)."""

    @abstractmethod
    def require_mfa(self, user: str, key: str, t: datetime) -> AdapterResult: ...

    @abstractmethod
    def revoke_sessions(self, user: str, key: str, t: datetime) -> AdapterResult: ...

    @abstractmethod
    def disable_account(self, user: str, key: str, t: datetime) -> AdapterResult: ...

    @abstractmethod
    def restore_account(self, user: str, key: str, t: datetime) -> AdapterResult: ...


class MockAdapter(ActionAdapter):
    REVERSIBLE = {"require_mfa": True, "disable_account": True, "restore_account": True, "revoke_sessions": False}

    def __init__(self, repo):
        self.repo, self.calls = repo, 0

    def _do(self, action: str, user: str, key: str, t: datetime) -> AdapterResult:
        if self.repo.q("SELECT 1 AS x FROM adapter_calls WHERE idempotency_key = %s AND action = %s", (key, action)):
            return AdapterResult(True, True, self.REVERSIBLE[action], not self.REVERSIBLE[action])
        self.repo.log_adapter(t, user, action, key, self.REVERSIBLE[action], "mock-ok")
        self.calls += 1
        return AdapterResult(True, False, self.REVERSIBLE[action], not self.REVERSIBLE[action])

    def require_mfa(self, user, key, t):
        return self._do("require_mfa", user, key, t)

    def revoke_sessions(self, user, key, t):
        return self._do("revoke_sessions", user, key, t)

    def disable_account(self, user, key, t):
        return self._do("disable_account", user, key, t)

    def restore_account(self, user, key, t):
        return self._do("restore_account", user, key + ":restore", t)
