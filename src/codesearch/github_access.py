"""Which repos of an organization can the signed-in person see?

Everything here fails closed: if GitHub cannot be asked, or answers oddly, an error is raised and no repo
is reported as accessible. A partial list is never returned.
"""
import base64
import hashlib
import re
import subprocess
from dataclasses import dataclass
from urllib.parse import quote

import httpx

from codesearch.github_auth import GitHubError, Token

API = "https://api.github.com"
USER_APP_PREFIX = "ghu_"                   # user access tokens issued to a GitHub App
MAX_PAGES = 100                            # 10,000 repos; beyond that something is wrong


@dataclass(frozen=True)
class Repo:
    full_name: str                         # "org/name"
    private: bool
    archived: bool
    fork: bool
    default_branch: str
    permission: str                        # highest of admin, maintain, write, triage, read


def _permission(flags: dict) -> str:
    for key, label in (("admin", "admin"), ("maintain", "maintain"), ("push", "write"),
                       ("triage", "triage"), ("pull", "read")):
        if flags.get(key):
            return label
    return "read"


def _repo(d: dict) -> Repo:
    return Repo(d["full_name"], bool(d.get("private")), bool(d.get("archived")), bool(d.get("fork")),
                d.get("default_branch") or "", _permission(d.get("permissions") or {}))


class GitHubClient:
    def __init__(self, token: Token, *, transport: httpx.BaseTransport | None = None):
        self._app_user_token = token.access_token.startswith(USER_APP_PREFIX)
        self._http = httpx.Client(
            transport=transport, timeout=30, base_url=API,
            headers={"Authorization": f"Bearer {token.access_token}", "Accept": "application/vnd.github+json",
                     "X-GitHub-Api-Version": "2022-11-28", "User-Agent": "codesearch"})

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    @property
    def signed_in_with_app(self) -> bool:
        return self._app_user_token

    def _get(self, url: str, params: dict | None = None) -> httpx.Response:
        try:
            r = self._http.get(url, params=params)
        except httpx.HTTPError as e:
            raise GitHubError(f"Could not reach GitHub ({type(e).__name__}).") from None
        if r.status_code == 200:
            return r
        if r.status_code == 401:
            raise GitHubError("GitHub rejected the sign-in (expired or revoked). Sign in again.")
        if r.status_code == 403 and "x-github-sso" in r.headers:
            raise GitHubError("The organization requires single sign-on: start an SSO session for it on "
                              "github.com, then sign in again.")
        if r.status_code == 404:
            raise GitHubError(f"GitHub found nothing at {r.request.url.path}: it does not exist, or this sign-in "
                              "has no access to it.")
        if r.status_code in (403, 429) and r.headers.get("x-ratelimit-remaining") == "0":
            raise GitHubError("GitHub's rate limit is used up. Try again later.")
        raise GitHubError(f"GitHub answered HTTP {r.status_code} for {r.request.url.path}.")

    def _pages(self, path: str, params: dict | None = None, key: str | None = None) -> list[dict]:
        items: list[dict] = []
        url, query = path, {"per_page": 100, **(params or {})}
        for _ in range(MAX_PAGES):
            r = self._get(url, query)
            body = r.json()
            items.extend(body[key] if key else body)
            nxt = r.links.get("next", {}).get("url")
            if not nxt:
                return items
            if not nxt.startswith(API + "/"):               # never send the token anywhere else
                raise GitHubError("GitHub pointed the next page somewhere unexpected.")
            url, query = nxt, None
        raise GitHubError("GitHub returned too many pages.")

    def login(self) -> str:
        return self._get("/user").json()["login"]

    def fetch_file(self, full_name: str, path: str, ref: str | None = None) -> bytes:
        """One file's exact bytes, read from GitHub with this sign-in (so GitHub itself enforces access).
        `ref` is a commit, branch or tag; default: the default branch. Files over 1 MB are refused, which is
        also the indexer's size limit."""
        if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", full_name):
            raise GitHubError(f"Not an owner/name repository: {full_name!r}")
        parts = path.replace("\\", "/").split("/")
        if any(p in ("", ".", "..") for p in parts):
            raise GitHubError(f"Not a repository-relative file path: {path!r}")
        url = f"/repos/{full_name}/contents/" + "/".join(quote(p, safe="") for p in parts)
        body = self._get(url, {"ref": ref} if ref else None).json()
        if not isinstance(body, dict) or body.get("type") != "file":
            raise GitHubError(f"{path!r} is not a file.")
        if body.get("encoding") != "base64":
            raise GitHubError(f"{path!r} is too large to read through this GitHub call.")
        data = base64.b64decode(body["content"])
        sha = body.get("sha", "")
        if _blob_sha(data) == sha:
            return data
        # The contents call converts some files (seen with a Windows-1252 apostrophe, turned into UTF-8).
        # The blob call returns the bytes git actually stores; accept them only if they match the fingerprint.
        data = base64.b64decode(self._get(f"/repos/{full_name}/git/blobs/{quote(sha, safe='')}").json()["content"])
        if _blob_sha(data) != sha:
            raise GitHubError(f"GitHub returned bytes for {path!r} that do not match its own fingerprint.")
        return data

    def accessible_repos(self, org: str) -> list[Repo]:
        """The repos of `org` this person can see, sorted by name.

        With a GitHub App sign-in this is the person's access *within the App's installation* on the org, so a
        repo the App was not given is not listed. With any other token it is everything the person can see."""
        wanted = org.lower()
        if self._app_user_token:
            installs = self._pages("/user/installations", key="installations")
            mine = [i for i in installs if i["account"]["login"].lower() == wanted]
            if not mine:
                seen = ", ".join(sorted(i["account"]["login"] for i in installs)) or "no account you can see"
                raise GitHubError(
                    f"Sign-in worked, but the GitHub App is not installed on '{org}' (or you have no access "
                    f"through it). It is installed on: {seen}. For an organization, an owner has to install it.")
            found = [d for i in mine
                     for d in self._pages(f"/user/installations/{i['id']}/repositories", key="repositories")]
        else:
            found = self._pages("/user/repos", {"affiliation": "owner,collaborator,organization_member"})
        repos = {d["full_name"].lower(): _repo(d) for d in found
                 if d["full_name"].split("/")[0].lower() == wanted}
        return [repos[k] for k in sorted(repos)]


# ---------- comparing what GitHub returned with what was indexed ----------

def _blob_sha(data: bytes) -> str:
    """Git's id for a file with these bytes."""
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()

def matches_index(data: bytes, file_hash: str) -> bool:
    """True if these bytes are the file that was indexed. Git stores LF line endings, while an index built
    from a Windows checkout hashed CRLF ones, so both forms are tried."""
    lf = data.replace(b"\r\n", b"\n")
    return file_hash in {hashlib.sha256(v).hexdigest() for v in (data, lf, lf.replace(b"\n", b"\r\n"))}


def file_lines(data: bytes, start: int = 1, end: int | None = None) -> list[str]:
    """Lines start..end (1-based, inclusive) of a file."""
    lines = [ln.rstrip("\r") for ln in data.decode("utf-8-sig", errors="replace").split("\n")]
    if lines and lines[-1] == "":
        lines.pop()
    return lines[max(start, 1) - 1:end]


# ---------- matching local registry entries to GitHub repos ----------

_REMOTE_RE = re.compile(r"^(?:https?://(?:[^/@]+@)?github\.com/|git@github\.com:|ssh://git@github\.com/)"
                        r"([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+?)(?:\.git)?/?$", re.IGNORECASE)


def parse_remote(url: str) -> str | None:
    """'owner/name' (lower case) for a github.com remote URL, else None."""
    m = _REMOTE_RE.match(url.strip())
    return f"{m.group(1)}/{m.group(2)}".lower() if m else None


def registry_github_names(registry: dict) -> dict[str, str]:
    """{'owner/name' (lower case): registry name} for registered checkouts whose origin is on github.com."""
    out: dict[str, str] = {}
    for name, repo in registry.items():
        try:
            url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=repo.path,
                                 capture_output=True, check=True, text=True, timeout=20).stdout
        except (OSError, subprocess.SubprocessError):
            continue
        full = parse_remote(url)
        if full:
            out[full] = name
    return out
