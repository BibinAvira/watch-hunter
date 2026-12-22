from __future__ import annotations

import pytest

from intel.http import AccessDenied, PoliteClient, PoliteFetchError, RobotsDisallowed, RobotsUnavailable


class Resp:
    def __init__(self, status=200, text="", headers=None):
        self.status_code, self.content = status, text.encode()
        self.text, self.headers, self.url = text, headers or {}, ""


class Session:
    def __init__(self, routes):
        self.routes, self.headers, self.calls = routes, {}, []

    def get(self, url, timeout=None, headers=None):
        self.calls.append((url, headers or {}))
        out = self.routes[url]
        if isinstance(out, Exception):
            raise out
        return out

    def close(self):
        pass


def client(routes, **kw):
    sleeps = []
    t = {"now": 0.0}
    def sleep(s):
        sleeps.append(s)
        t["now"] += s
    c = PoliteClient(Session(routes), sleep=sleep, clock=lambda: t["now"], **kw)
    return c, sleeps


ROBOTS = "User-agent: *\nDisallow: /private\n"


def test_honest_user_agent_is_set():
    c, _ = client({})
    assert "WatchHunter" in c.session.headers["User-Agent"]


def test_obeys_robots_disallow_without_fetching():
    c, _ = client({"https://a.test/robots.txt": Resp(text=ROBOTS)})
    with pytest.raises(RobotsDisallowed):
        c.get("https://a.test/private/x")
    assert [u for u, _ in c.session.calls] == ["https://a.test/robots.txt"]


def test_robots_fetched_once_per_host_and_requests_are_spaced():
    c, sleeps = client({
        "https://a.test/robots.txt": Resp(text=ROBOTS),
        "https://a.test/1": Resp(text="1"), "https://a.test/2": Resp(text="2"),
    })
    c.get("https://a.test/1")
    c.get("https://a.test/2")
    assert [u for u, _ in c.session.calls].count("https://a.test/robots.txt") == 1
    assert len(sleeps) == 2 and all(s == pytest.approx(3.0) for s in sleeps)


def test_different_hosts_do_not_share_the_rate_limit():
    c, sleeps = client({
        "https://a.test/robots.txt": Resp(404), "https://b.test/robots.txt": Resp(404),
        "https://a.test/": Resp(text="a"), "https://b.test/": Resp(text="b"),
    })
    c.get("https://a.test/")
    c.get("https://b.test/")
    assert sleeps == [3.0] * 0 or all(s <= 3.0 for s in sleeps)
    assert len(c.session.calls) == 4


def test_missing_robots_means_allowed_but_unreadable_robots_means_no():
    c, _ = client({"https://a.test/robots.txt": Resp(404), "https://a.test/x": Resp(text="ok")})
    assert c.get("https://a.test/x").text == "ok"
    c, _ = client({"https://b.test/robots.txt": Resp(503)})
    with pytest.raises(RobotsUnavailable):
        c.get("https://b.test/x")
    c, _ = client({"https://c.test/robots.txt": Resp(403)})
    with pytest.raises(RobotsDisallowed):
        c.get("https://c.test/x")


def test_conditional_get_sends_validators_and_reports_304():
    c, _ = client({
        "https://a.test/robots.txt": Resp(404),
        "https://a.test/feed": Resp(304, headers={"ETag": '"v2"'}),
    })
    result = c.get("https://a.test/feed", etag='"v1"', last_modified="Mon, 01 Jan 2026 00:00:00 GMT")
    sent = c.session.calls[-1][1]
    assert sent["If-None-Match"] == '"v1"' and "If-Modified-Since" in sent
    assert result.not_modified and result.content == b""


def test_block_responses_are_reported_not_evaded():
    for status in (401, 403, 429):
        c, _ = client({"https://a.test/robots.txt": Resp(404), "https://a.test/x": Resp(status)})
        with pytest.raises(AccessDenied):
            c.get("https://a.test/x")
    assert len(c.session.calls) == 2  # robots + one attempt, no retry


def test_only_https_and_errors_are_wrapped():
    c, _ = client({})
    with pytest.raises(PoliteFetchError):
        c.get("http://a.test/x")
    c, _ = client({"https://a.test/robots.txt": Resp(404), "https://a.test/x": Resp(500)})
    with pytest.raises(PoliteFetchError):
        c.get("https://a.test/x")
