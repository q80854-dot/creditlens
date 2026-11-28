"""Minimal loopback HTTP client for smoke/E2E-style checks (stdlib only). Reads demo credentials
from secrets/demo_credentials.json; never prints secrets."""
import http.cookiejar
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

import pyotp

BASE = "http://127.0.0.1:8000"
ROOT = Path(__file__).resolve().parent.parent


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None


class Client:
    def __init__(self):
        self.jar = http.cookiejar.CookieJar()
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), NoRedirect)

    def req(self, method, path, data=None, headers=None, raw=None):
        body = raw if raw is not None else (urllib.parse.urlencode(data).encode() if data is not None else None)
        h = {"Origin": BASE, "Referer": BASE + "/"}
        if data is not None and raw is None:
            h["Content-Type"] = "application/x-www-form-urlencoded"
        h.update(headers or {})
        r = urllib.request.Request(BASE + path, data=body, method=method, headers=h)
        try:
            resp = self.op.open(r, timeout=60)
            return resp.status, dict(resp.headers), resp.read().decode("utf-8", "replace")
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read().decode("utf-8", "replace")

    def csrf(self, path):
        _, _, html = self.req("GET", path)
        m = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', html)
        return m.group(1) if m else ""

    def post(self, path, data, form_path=None):
        tok = self.csrf(form_path or path)
        return self.req("POST", path, {**data, "csrfmiddlewaretoken": tok})

    def login(self, username):
        cred = json.loads((ROOT / "secrets" / "demo_credentials.json").read_text())[username]
        st, h, _ = self.post("/login", {"username": username, "password": cred["password"]})
        if h.get("Location") == "/login/mfa":
            st, h, _ = self.post("/login/mfa", {"code": pyotp.TOTP(cred["totp_secret"]).now()})
        return st, h.get("Location")

    def select_ws(self, name_fragment=None):
        _, _, html = self.req("GET", "/workspaces")
        ids = re.findall(r'name="workspace_id" value="([0-9a-f-]+)"', html)
        tok = re.search(r'name="csrfmiddlewaretoken" value="([^"]+)"', html).group(1)
        return self.req("POST", "/workspaces", {"workspace_id": ids[0], "csrfmiddlewaretoken": tok})


if __name__ == "__main__":
    c = Client()
    print(c.login(sys.argv[1] if len(sys.argv) > 1 else "analyst_a"))
