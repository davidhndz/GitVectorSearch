"""GitHub sign-in and "which repos can I see", against a fake GitHub (nothing leaves the machine)."""
import base64
import hashlib
import subprocess
from types import SimpleNamespace
from urllib.parse import parse_qs

import httpx
import pytest

from codesearch import github_access as access
from codesearch import github_auth as auth

SECRET = "ghu_SUPERSECRETVALUE"


def transport(handler):
    return httpx.MockTransport(handler)


# ---- device flow ----

def device_flow(replies):
    """Fake github.com: the first call hands out a code, later calls pop `replies`."""
    seen = []

    def handler(request):
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        seen.append((str(request.url), form))
        if str(request.url) == auth.DEVICE_CODE_URL:
            return httpx.Response(200, json={"device_code": "dev1", "user_code": "ABCD-1234", "interval": 5,
                                             "verification_uri": "https://github.com/login/device",
                                             "expires_in": 900})
        return httpx.Response(200, json=replies.pop(0))
    return handler, seen


def test_device_login_waits_for_approval_and_slows_down_when_asked():
    handler, seen = device_flow([{"error": "authorization_pending"}, {"error": "slow_down", "interval": 10},
                                 {"access_token": SECRET, "expires_in": 28800, "refresh_token": "ghr_x"}])
    told, waits = [], []
    token = auth.device_login("Iv1.client", lambda *a: told.append(a), transport=transport(handler),
                              sleep=waits.append)
    assert token.access_token == SECRET and token.expires_in == 28800 and token.refresh_token == "ghr_x"
    assert told == [("https://github.com/login/device", "ABCD-1234")]
    assert waits == [5, 5, 10]
    assert seen[0][1] == {"client_id": "Iv1.client"}                     # no scope, no secret
    assert seen[-1][1]["grant_type"] == auth.DEVICE_GRANT and "client_secret" not in seen[-1][1]


@pytest.mark.parametrize("error, expected", [("access_denied", "cancelled"), ("expired_token", "expired"),
                                             ("device_flow_disabled", "Enable Device Flow"), ("weird", "weird")])
def test_device_login_reports_refusal(error, expected):
    handler, _ = device_flow([{"error": error}])
    with pytest.raises(auth.GitHubError, match=expected):
        auth.device_login("Iv1.client", lambda *a: None, transport=transport(handler), sleep=lambda s: None)


def test_device_login_gives_up_when_the_code_expires():
    handler, _ = device_flow([{"error": "authorization_pending"}] * 5)
    ticks = iter([0, 100, 1000])
    with pytest.raises(auth.GitHubError, match="expired"):
        auth.device_login("c", lambda *a: None, transport=transport(handler), sleep=lambda s: None,
                          clock=lambda: next(ticks))


def test_unknown_client_id():
    t = transport(lambda r: httpx.Response(404, json={"error": "Not Found"}))
    with pytest.raises(auth.GitHubError, match="client ID"):
        auth.device_login("nope", lambda *a: None, transport=t)


def test_token_never_shows_in_repr():
    assert SECRET not in repr(auth.Token(SECRET))


def test_gh_cli_token():
    ok = lambda *a, **k: SimpleNamespace(returncode=0, stdout="gho_abc\n")
    assert auth.gh_cli_token(run=ok).access_token == "gho_abc"
    with pytest.raises(auth.GitHubError, match="gh auth login"):
        auth.gh_cli_token(run=lambda *a, **k: SimpleNamespace(returncode=1, stdout=""))

    def missing(*a, **k):
        raise FileNotFoundError
    with pytest.raises(auth.GitHubError, match="not installed"):
        auth.gh_cli_token(run=missing)


# ---- listing repos ----

def gh_repo(full_name, **kw):
    return {"full_name": full_name, "private": True, "default_branch": "main", "permissions": {"pull": True}, **kw}


def client(handler, token=SECRET):
    return access.GitHubClient(auth.Token(token), transport=transport(handler))


def test_app_sign_in_lists_only_the_installation_on_that_org_across_pages():
    calls = []

    def handler(r):
        calls.append(r.url.path)
        assert r.headers["authorization"] == f"Bearer {SECRET}" and r.url.host == "api.github.com"
        if r.url.path == "/user/installations":
            return httpx.Response(200, json={"installations": [{"id": 7, "account": {"login": "Acme"}},
                                                               {"id": 8, "account": {"login": "someone"}}]})
        assert r.url.path == "/user/installations/7/repositories"
        if "page=2" in str(r.url):
            return httpx.Response(200, json={"repositories": [
                gh_repo("Acme/alpha", permissions={"push": True, "pull": True})]})
        nxt = f'<{access.API}/user/installations/7/repositories?per_page=100&page=2>; rel="next"'
        return httpx.Response(200, json={"repositories": [gh_repo("Acme/zeta")]}, headers={"link": nxt})

    repos = client(handler).accessible_repos("acme")
    assert [(x.full_name, x.permission) for x in repos] == [("Acme/alpha", "write"), ("Acme/zeta", "read")]
    assert "/user/repos" not in calls and "/user/installations/8/repositories" not in calls


def test_app_not_installed_on_the_org_is_an_error_not_an_empty_list():
    h = lambda r: httpx.Response(200, json={"installations": []})
    with pytest.raises(auth.GitHubError, match="not installed"):
        client(h).accessible_repos("acme")


def test_other_tokens_list_the_users_repos_filtered_to_the_org():
    def handler(r):
        assert r.url.path == "/user/repos" and "organization_member" in r.url.params["affiliation"]
        return httpx.Response(200, json=[gh_repo("acme/one", archived=True), gh_repo("me/private"),
                                         gh_repo("acme-evil/two")])
    repos = client(handler, "gho_cli").accessible_repos("Acme")
    assert [x.full_name for x in repos] == ["acme/one"] and repos[0].archived


@pytest.mark.parametrize("status, headers, expected", [
    (401, {}, "Sign in again"),
    (403, {"x-github-sso": "required; url=https://github.com/x"}, "single sign-on"),
    (403, {"x-ratelimit-remaining": "0"}, "rate limit"),
    (500, {}, "HTTP 500"),
])
def test_errors_fail_closed_without_leaking_the_token(status, headers, expected):
    h = lambda r: httpx.Response(status, headers=headers, json={"message": "no"})
    with pytest.raises(auth.GitHubError, match=expected) as e:
        client(h).accessible_repos("acme")
    assert SECRET not in str(e.value)


def test_a_failing_second_page_returns_nothing():
    def handler(r):
        if "page=2" in str(r.url):
            return httpx.Response(502)
        return httpx.Response(200, json=[gh_repo("acme/one")],
                              headers={"link": f'<{access.API}/user/repos?page=2>; rel="next"'})
    with pytest.raises(auth.GitHubError):
        client(handler, "gho_cli").accessible_repos("acme")


def test_token_is_never_sent_to_another_host():
    hosts = []

    def handler(r):
        hosts.append(r.url.host)
        return httpx.Response(200, json=[], headers={"link": '<https://evil.example/x>; rel="next"'})
    with pytest.raises(auth.GitHubError, match="unexpected"):
        client(handler, "gho_cli").accessible_repos("acme")
    assert hosts == ["api.github.com"]


# ---- reading files from GitHub ----

def blob_sha(data: bytes) -> str:
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def file_reply(data: bytes, sha: str | None = None):
    return {"type": "file", "encoding": "base64", "content": base64.encodebytes(data).decode(),
            "sha": sha or blob_sha(data)}


def test_a_file_the_contents_call_converted_is_re_read_as_a_blob():
    stored, converted = b"it\x92s\n", "it\u2019s\n".encode()

    def handler(r):
        if "/git/blobs/" in r.url.path:
            assert r.url.path.endswith(blob_sha(stored))
            return httpx.Response(200, json={"content": base64.encodebytes(stored).decode()})
        return httpx.Response(200, json=file_reply(converted, sha=blob_sha(stored)))
    assert client(handler).fetch_file("acme/one", "a.cs") == stored


def test_bytes_that_never_match_their_fingerprint_are_refused():
    def handler(r):
        if "/git/blobs/" in r.url.path:
            return httpx.Response(200, json={"content": base64.encodebytes(b"wrong").decode()})
        return httpx.Response(200, json=file_reply(b"also wrong", sha="0" * 40))
    with pytest.raises(auth.GitHubError, match="fingerprint"):
        client(handler).fetch_file("acme/one", "a.cs")


def test_fetch_file_reads_the_commit_and_escapes_the_path():
    def handler(r):
        assert r.url.raw_path.startswith(b"/repos/acme/one/contents/a%20dir/x%23y.cs")
        assert r.url.params["ref"] == "abc1234"
        return httpx.Response(200, json=file_reply(b"line1\r\nline2\r\nline3\r\n"))
    data = client(handler).fetch_file("acme/one", "a dir/x#y.cs", "abc1234")
    assert access.file_lines(data, 2, 3) == ["line2", "line3"]


@pytest.mark.parametrize("repo, path", [("acme/one", "../secret"), ("acme/one", "/etc/passwd"),
                                        ("acme/one", "a//b"), ("acme", "x"), ("acme/one/../two", "x")])
def test_fetch_file_refuses_odd_names_without_calling_github(repo, path):
    def handler(r):
        raise AssertionError("no request expected")
    with pytest.raises(auth.GitHubError):
        client(handler).fetch_file(repo, path)


def test_fetch_file_without_access_is_an_error():
    with pytest.raises(auth.GitHubError, match="no access"):
        client(lambda r: httpx.Response(404, json={})).fetch_file("acme/secret", "a.cs")


def test_fetch_file_refuses_directories_and_oversized_files():
    with pytest.raises(auth.GitHubError, match="not a file"):
        client(lambda r: httpx.Response(200, json=[{"type": "file"}])).fetch_file("acme/one", "src")
    big = {"type": "file", "encoding": "none", "content": ""}
    with pytest.raises(auth.GitHubError, match="too large"):
        client(lambda r: httpx.Response(200, json=big)).fetch_file("acme/one", "big.json")


def test_matches_index_accepts_either_line_ending_but_not_changed_text():
    windows = hashlib.sha256(b"a\r\nb\r\n").hexdigest()
    assert access.matches_index(b"a\nb\n", windows) and access.matches_index(b"a\r\nb\r\n", windows)
    assert not access.matches_index(b"a\nc\n", windows)


# ---- matching local checkouts ----

@pytest.mark.parametrize("url, expected", [
    ("https://github.com/Acme/Repo", "acme/repo"),
    ("https://github.com/Acme/Repo.git\n", "acme/repo"),
    ("git@github.com:Acme/my.repo.git", "acme/my.repo"),
    ("https://user@github.com/Acme/Repo/", "acme/repo"),
    ("https://gitlab.com/Acme/Repo", None),
    ("https://github.com.evil.example/Acme/Repo", None),
])
def test_parse_remote(url, expected):
    assert access.parse_remote(url) == expected


def test_registry_checkouts_are_matched_by_origin(tmp_path):
    for name, url in (("a", "https://github.com/Acme/Alpha.git"), ("b", None)):
        d = tmp_path / name
        d.mkdir()
        subprocess.run(["git", "init", "-q"], cwd=d, check=True)
        if url:
            subprocess.run(["git", "remote", "add", "origin", url], cwd=d, check=True)
    reg = {n: SimpleNamespace(path=tmp_path / n) for n in ("a", "b")}
    assert access.registry_github_names(reg) == {"acme/alpha": "a"}
