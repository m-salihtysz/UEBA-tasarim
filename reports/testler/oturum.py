"""Logs in as the demo SOC staff through the real Keycloak form and returns the session cookies."""
import os

from playwright.sync_api import sync_playwright

BASE = os.environ.get("BASE", "http://localhost:8080")
PASSWORD = os.environ.get("SOC_USER_PASSWORD", "soc-1234")  # compose demo default


def sessions(*users):
    out, flags = {}, {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for user in users:
            ctx = browser.new_context()
            page = ctx.new_page()
            page.goto(BASE)
            page.wait_for_selector("input[name=username]", timeout=60000)
            page.fill("input[name=username]", user)
            page.fill("input[name=password]", PASSWORD)
            page.click("[type=submit]")
            page.wait_for_selector("aside nav button", timeout=60000)
            cookie = next(c for c in ctx.cookies() if c["name"] == "ueba_session")
            out[user] = f"ueba_session={cookie['value']}"
            flags[user] = {k: cookie[k] for k in ("httpOnly", "secure", "sameSite", "path")}
            ctx.close()
        browser.close()
    return out, flags
