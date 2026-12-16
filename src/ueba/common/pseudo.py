"""HMAC-SHA256 pseudonymization. The key never appears in code, logs or output."""
import hashlib
import hmac
import os
from functools import lru_cache
from pathlib import Path

from ueba.common.config import ROOT

INTERNAL_DOMAIN = "dtaa.com"


def load_key(cfg: dict) -> bytes:
    p = Path(os.environ.get("UEBA_HMAC_KEY_FILE", cfg["paths"]["hmac_key"]))
    p = p if p.is_absolute() else ROOT / p
    key = p.read_text().strip().encode()
    if len(key) < 16:
        raise ValueError(f"HMAC key in {p} is too short")
    return key


class Pseudonymizer:
    def __init__(self, key: bytes):
        self._key = key
        self.pseudo = lru_cache(maxsize=None)(self._pseudo)
        self.addr = lru_cache(maxsize=500_000)(self._addr)

    def _pseudo(self, value: str) -> str:
        return hmac.new(self._key, value.encode(), hashlib.sha256).hexdigest()[:16]

    def _addr(self, address: str) -> str | None:
        """Internal addresses -> 'u:<pseudonym>'; external addresses keep only the domain: 'd:<domain>'."""
        a = address.strip().lower()
        if not a:
            return None
        domain = a.rsplit("@", 1)[-1] if "@" in a else a
        if domain == INTERNAL_DOMAIN:
            return "u:" + self.pseudo(a)
        return "d:" + domain
