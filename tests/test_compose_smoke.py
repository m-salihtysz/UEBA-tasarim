"""Compose smoke (docs/TASARIM.md section 8, item 9): a running `docker compose up` answers /health with 200.
Skipped when no API is reachable, so `make test` stays independent of Docker."""
import os

import httpx
import pytest

URL = os.environ.get("UEBA_SMOKE_URL", "http://localhost:8000")


def test_compose_api_health_and_default_mode():
    try:
        r = httpx.get(f"{URL}/health", timeout=3)
    except httpx.TransportError:
        pytest.skip(f"no API at {URL} (start it with `docker compose up -d`)")
    assert r.status_code == 200
    mode = httpx.get(f"{URL}/policy/mode", timeout=3)
    assert mode.status_code == 401 or mode.json()["mode"] == "SHADOW"      # 401: staff login is enabled
