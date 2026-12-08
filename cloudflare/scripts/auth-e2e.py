#!/usr/bin/env python3
"""End-to-end check of the Worker auth flows (cabinet account lifecycle).

Run against a local `wrangler dev` (see cloudflare/README.md):
wrangler dev sends no real mail, so the OTP codes and confirmation links
are read from the wrangler log file passed in BOOKBRIDGE_AUTH_LOG
(EMAIL_FROM must be empty in .dev.vars for the log fallback in
src/email.ts). A unique throwaway account is created and deleted, so
re-runs against a scratch local D1 are safe; never point this at
production data.

Usage:
  BOOKBRIDGE_AUTH_LOG=/path/to/wrangler-dev.log \
  python3 scripts/auth-e2e.py [--base http://localhost:8787]
"""

import argparse
import http.cookiejar
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request

LOG = os.environ.get("BOOKBRIDGE_AUTH_LOG", "")
CODE_RE = re.compile(r": (\d{6})\b")
TOKEN_RE = re.compile(r"delete-user/callback\?token=([A-Za-z0-9_-]+)")


def log_offset():
    try:
        return os.path.getsize(LOG)
    except OSError:
        return 0


def wait_from_log(offset, pattern, timeout=15):
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with open(LOG, encoding="utf-8", errors="replace") as handle:
                handle.seek(offset)
                text = handle.read()
        except OSError:
            text = ""
        matches = pattern.findall(text)
        if matches:
            return matches[-1]
        time.sleep(0.3)
    raise AssertionError(f"nothing matching {pattern.pattern!r} appeared in the wrangler log")


class Client:
    def __init__(self, base):
        self.base = base.rstrip("/")
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))

    def call(self, method, path, body=None):
        data = json.dumps(body).encode() if body is not None else None
        # Browser requests carry Origin (Better Auth rejects its absence
        # on sensitive endpoints); mimic the cabinet page exactly.
        headers = {"origin": self.base}
        if data:
            headers["content-type"] = "application/json"
        request = urllib.request.Request(self.base + path, data=data, method=method, headers=headers)
        try:
            with self.opener.open(request, timeout=30) as response:
                raw = response.read().decode()
                parsed = json.loads(raw) if raw else {}
                # get-session answers "null" without a session.
                return response.status, parsed if parsed is not None else {}
        except urllib.error.HTTPError as error:
            raw = error.read().decode()
            try:
                payload = json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                payload = {"raw": raw}
            return error.code, payload


def check(name, condition, detail=""):
    print(("PASS " if condition else "FAIL ") + name + (f" — {detail}" if detail and not condition else ""))
    if not condition:
        raise AssertionError(f"{name}: {detail}")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base", default=os.environ.get("BOOKBRIDGE_CF_URL", "http://localhost:8787"))
    args = parser.parse_args()
    stamp = int(time.time())
    email = f"e2e-{stamp}@example.com"
    new_email = f"e2e-renamed-{stamp}@example.com"
    password = "correct-horse-battery"
    client = Client(args.base)

    status, config = client.call("GET", "/api/cabinet/config")
    check("cabinet config", status == 200 and config.get("emailPassword") and config.get("emailOtp"), f"{status} {config}")
    google_enabled = bool(config.get("google"))

    status, _ = client.call("GET", "/api/health")
    check("health", status == 200)

    # Captain's log: sign-up sends a verification OTP through the mail fallback.
    offset = log_offset()
    status, _ = client.call("POST", "/api/auth/sign-up/email", {"name": "E2E User", "email": email, "password": password})
    check("sign-up", status in (200, 201), f"{status}")
    status, session = client.call("GET", "/api/auth/get-session")
    user = session.get("user") or {}
    check("session after sign-up", user.get("email") == email and user.get("emailVerified") is False, f"{user}")

    code = wait_from_log(offset, CODE_RE)
    status, _ = client.call("POST", "/api/auth/email-otp/verify-email", {"email": email, "otp": code})
    check("verify email by OTP", status == 200, f"{status}")
    status, session = client.call("GET", "/api/auth/get-session")
    check("emailVerified true", (session.get("user") or {}).get("emailVerified") is True, f"{session.get('user')}")

    status, _ = client.call("POST", "/api/auth/update-user", {"name": "E2E Renamed"})
    check("update name", status == 200, f"{status}")

    offset = log_offset()
    status, _ = client.call("POST", "/api/auth/email-otp/request-email-change", {"newEmail": new_email})
    check("request email change", status == 200, f"{status}")
    code = wait_from_log(offset, CODE_RE)
    status, _ = client.call("POST", "/api/auth/email-otp/change-email", {"newEmail": new_email, "otp": code})
    check("change email by OTP", status == 200, f"{status}")
    status, session = client.call("GET", "/api/auth/get-session")
    check("email changed", (session.get("user") or {}).get("email") == new_email, f"{session.get('user')}")

    status, _ = client.call("POST", "/api/auth/change-password", {"currentPassword": password, "newPassword": "new-password-2", "revokeOtherSessions": True})
    check("change password", status == 200, f"{status}")

    other = Client(args.base)
    status, _ = other.call("POST", "/api/auth/sign-in/email", {"email": new_email, "password": password})
    check("old password rejected", status >= 400, f"{status}")
    status, _ = other.call("POST", "/api/auth/sign-in/email", {"email": new_email, "password": "new-password-2"})
    check("new password works", status == 200, f"{status}")

    status, accounts = client.call("GET", "/api/auth/list-accounts")
    providers = [a.get("providerId") for a in accounts] if isinstance(accounts, list) else []
    check("list accounts has credential", "credential" in providers, f"{providers}")
    if google_enabled:
        check("google not linked yet", "google" not in providers, f"{providers}")

    status, sessions = client.call("GET", "/api/auth/list-sessions")
    check("list sessions", status == 200 and isinstance(sessions, list) and len(sessions) >= 1, f"{status}")

    # OTP sign-in in a fresh jar (code read from the mail log).
    otp_client = Client(args.base)
    offset = log_offset()
    status, _ = otp_client.call("POST", "/api/auth/email-otp/send-verification-otp", {"email": new_email, "type": "sign-in"})
    check("send sign-in OTP", status == 200, f"{status}")
    code = wait_from_log(offset, CODE_RE)
    status, _ = otp_client.call("POST", "/api/auth/sign-in/email-otp", {"email": new_email, "otp": code})
    check("sign-in by OTP", status == 200, f"{status}")

    # Password reset by OTP.
    offset = log_offset()
    status, _ = Client(args.base).call("POST", "/api/auth/email-otp/request-password-reset", {"email": new_email})
    check("request reset OTP", status == 200, f"{status}")
    code = wait_from_log(offset, CODE_RE)
    status, _ = otp_client.call("POST", "/api/auth/email-otp/reset-password", {"email": new_email, "otp": code, "password": "reset-password-3"})
    check("reset password by OTP", status == 200, f"{status}")

    # Google: off without secrets (error), on with them (redirect URL shape).
    status, payload = Client(args.base).call("POST", "/api/auth/sign-in/social", {"provider": "google", "callbackURL": "/cabinet"})
    if google_enabled:
        url = payload.get("url", "")
        check("google redirect", "accounts.google.com" in url and "client_id=" in url, f"{status} {payload}")
    else:
        check("google disabled without secrets", status >= 400, f"{status} {payload}")

    # Deletion always goes through the emailed confirmation link last.
    offset = log_offset()
    status, payload = client.call("POST", "/api/auth/delete-user", {"callbackURL": "/cabinet"})
    check("delete requests confirmation mail", status == 200 and payload.get("message") == "Verification email sent", f"{status} {payload}")
    token = wait_from_log(offset, TOKEN_RE)
    # The confirmation callback acts on the signed-in session, so it goes
    # through the same cookie jar that requested the deletion.
    callback_client_call(client, f"/api/auth/delete-user/callback?token={token}&callbackURL=%2Fcabinet")
    status, session = client.call("GET", "/api/auth/get-session")
    check("account deleted via emailed link", not session.get("user"), f"{session}")
    status, _ = Client(args.base).call("POST", "/api/auth/sign-in/email", {"email": new_email, "password": "reset-password-3"})
    check("deleted account cannot sign in", status >= 400, f"{status}")

    print("AUTH E2E PASS")


def callback_client_call(client, path):
    request = urllib.request.Request(client.base + path, method="GET")
    try:
        with client.opener.open(request, timeout=30) as response:
            return response.status, {}
    except urllib.error.HTTPError as error:
        return error.code, {}


if __name__ == "__main__":
    try:
        main()
    except AssertionError as error:
        print(f"FAIL {error}", file=sys.stderr)
        sys.exit(1)
