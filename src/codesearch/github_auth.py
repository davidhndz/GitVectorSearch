"""Signing in to GitHub.

The real sign-in is GitHub's device flow with a GitHub App: the program shows a short code, the person types it
on github.com and approves, and we receive a *user access token*. Such a token can only do what both the person
and the App are allowed to do, which is what later limits search results to repos the person can already open.

`gh_cli_token` borrows the login of the GitHub CLI instead. It is for development only: that token is far more
powerful than we need (it can write), and a shared server could never use it.

Tokens are kept in memory only. Nothing here writes one to disk or puts one in a message or log.
"""
import subprocess
import time
from dataclasses import dataclass

import httpx

DEVICE_CODE_URL = "https://github.com/login/device/code"
TOKEN_URL = "https://github.com/login/oauth/access_token"
DEVICE_GRANT = "urn:ietf:params:oauth:grant-type:device_code"


class GitHubError(RuntimeError):
    pass


@dataclass(repr=False)                     # no repr: a token must not end up in a traceback or log line
class Token:
    access_token: str
    expires_in: int | None = None          # seconds; None when the token does not expire
    refresh_token: str | None = None


def _post(client: httpx.Client, url: str, data: dict) -> dict:
    try:
        r = client.post(url, data=data, headers={"Accept": "application/json"})
        body = r.json()
    except (httpx.HTTPError, ValueError) as e:
        raise GitHubError(f"Could not reach GitHub sign-in ({type(e).__name__}).") from None
    if r.status_code >= 400 and "error" not in body:
        hint = " Check the client ID." if r.status_code == 404 else ""
        raise GitHubError(f"GitHub sign-in failed with HTTP {r.status_code}.{hint}")
    return body


def _explain(error: str, description: str = "") -> str:
    known = {
        "device_flow_disabled": "Device flow is not enabled for this app: tick 'Enable Device Flow' in its settings.",
        "incorrect_client_credentials": "GitHub does not recognise this client ID.",
        "access_denied": "Sign-in was cancelled on github.com.",
        "expired_token": "The code expired before it was entered. Run the command again.",
        "Not Found": "GitHub does not recognise this client ID.",
    }
    return known.get(error, f"GitHub sign-in failed: {error}. {description}".strip())


def device_login(client_id: str, notify, *, transport: httpx.BaseTransport | None = None,
                 sleep=time.sleep, clock=time.monotonic) -> Token:
    """Run the device flow. `notify(url, code)` is called once with what the person has to do; the call then
    waits until they approve, refuse, or the code expires."""
    with httpx.Client(transport=transport, timeout=30) as client:
        start = _post(client, DEVICE_CODE_URL, {"client_id": client_id})
        if "error" in start:
            raise GitHubError(_explain(start["error"], start.get("error_description", "")))
        notify(start["verification_uri"], start["user_code"])
        interval = int(start.get("interval", 5))
        deadline = clock() + int(start.get("expires_in", 900))
        while clock() < deadline:
            sleep(interval)
            body = _post(client, TOKEN_URL,
                         {"client_id": client_id, "device_code": start["device_code"], "grant_type": DEVICE_GRANT})
            if body.get("access_token"):
                return Token(body["access_token"], body.get("expires_in"), body.get("refresh_token"))
            error = body.get("error", "unknown error")
            if error == "authorization_pending":
                continue
            if error == "slow_down":
                interval = int(body.get("interval", interval + 5))
                continue
            raise GitHubError(_explain(error, body.get("error_description", "")))
    raise GitHubError(_explain("expired_token"))


def gh_cli_token(run=subprocess.run) -> Token:
    """Development shortcut: the token of the signed-in GitHub CLI (`gh auth login`)."""
    try:
        out = run(["gh", "auth", "token"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        raise GitHubError("The GitHub CLI (gh) is not installed or did not answer.") from None
    token = (out.stdout or "").strip()
    if out.returncode != 0 or not token:
        raise GitHubError("The GitHub CLI is not signed in. Run: gh auth login")
    return Token(token)
