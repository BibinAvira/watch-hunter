"""Polite HTTP for Phase 2 sources.

* honest User-Agent
* robots.txt is fetched once per host and obeyed (unreachable robots.txt = do not fetch)
* at most one request per `min_interval` seconds per host (shared by every caller of the client)
* conditional GET (ETag / Last-Modified) so unchanged feeds cost almost nothing
* no login, CAPTCHA or paywall handling: a 401/403/429 is reported, never worked around
"""

from __future__ import annotations

import logging
import time
import urllib.robotparser
from dataclasses import dataclass, field
from urllib.parse import urlparse

import requests

logger = logging.getLogger(__name__)

USER_AGENT = "WatchHunter/2.0 (personal, non-commercial watch availability monitor)"
DEFAULT_MIN_INTERVAL = 3.0
MAX_BYTES = 8_000_000


class PoliteFetchError(Exception):
    """The request failed or was not allowed."""


class RobotsDisallowed(PoliteFetchError):
    """robots.txt does not allow this URL for our User-Agent."""


class RobotsUnavailable(PoliteFetchError):
    """robots.txt could not be read, so we do not fetch."""


class AccessDenied(PoliteFetchError):
    """HTTP 401/403/429: the site does not want this client. We do not retry or evade."""


@dataclass(frozen=True, slots=True)
class FetchResult:
    url: str
    status: int
    content: bytes
    headers: dict[str, str] = field(default_factory=dict)
    not_modified: bool = False

    @property
    def text(self) -> str:
        return self.content.decode("utf-8", errors="replace")

    @property
    def etag(self) -> str | None:
        return self.headers.get("etag")

    @property
    def last_modified(self) -> str | None:
        return self.headers.get("last-modified")


class PoliteClient:
    def __init__(
        self,
        session: requests.Session | None = None,
        min_interval: float = DEFAULT_MIN_INTERVAL,
        timeout: float = 20,
        user_agent: str = USER_AGENT,
        sleep=time.sleep,
        clock=time.monotonic,
    ) -> None:
        self.session = session or requests.Session()
        self.session.headers["User-Agent"] = user_agent
        self.user_agent = user_agent
        self.min_interval = min_interval
        self.timeout = timeout
        self._sleep, self._clock = sleep, clock
        self._last: dict[str, float] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser | RobotsUnavailable] = {}

    # ------------------------------------------------------------------ robots

    def _robots_for(self, scheme: str, host: str) -> urllib.robotparser.RobotFileParser:
        key = f"{scheme}://{host}"
        cached = self._robots.get(key)
        if cached is None:
            cached = self._load_robots(scheme, host)
            self._robots[key] = cached
        if isinstance(cached, RobotsUnavailable):
            raise cached
        return cached

    def _load_robots(self, scheme: str, host: str):
        url = f"{scheme}://{host}/robots.txt"
        try:
            response = self._request(host, url, {})
        except requests.RequestException as exc:
            return RobotsUnavailable(f"Could not read {url}: {type(exc).__name__}")
        parser = urllib.robotparser.RobotFileParser()
        if response.status_code == 200:
            parser.parse(response.text.splitlines())
        elif response.status_code in (401, 403):
            parser.disallow_all = True
        elif 400 <= response.status_code < 500:
            parser.allow_all = True  # no robots.txt: everything allowed (RFC 9309)
        else:
            return RobotsUnavailable(f"{url} answered HTTP {response.status_code}")
        return parser

    def allowed(self, url: str) -> bool:
        parts = urlparse(url)
        return self._robots_for(parts.scheme, parts.hostname or "").can_fetch(self.user_agent, url)

    # --------------------------------------------------------------------- GET

    def _request(self, host: str, url: str, headers: dict[str, str]) -> requests.Response:
        wait = self._last.get(host, float("-inf")) + self.min_interval - self._clock()
        if wait > 0:
            self._sleep(wait)
        try:
            return self.session.get(url, timeout=self.timeout, headers=headers)
        finally:
            self._last[host] = self._clock()

    def get(
        self,
        url: str,
        *,
        accept: str = "*/*",
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> FetchResult:
        parts = urlparse(url)
        if parts.scheme != "https" or not parts.hostname:
            raise PoliteFetchError(f"Only absolute https URLs are fetched: {url}")
        if not self.allowed(url):
            raise RobotsDisallowed(f"robots.txt disallows {url}")

        headers = {"Accept": accept}
        if etag:
            headers["If-None-Match"] = etag
        if last_modified:
            headers["If-Modified-Since"] = last_modified
        try:
            response = self._request(parts.hostname, url, headers)
        except requests.Timeout as exc:
            raise PoliteFetchError(f"Timed out: {url}") from exc
        except requests.RequestException as exc:
            raise PoliteFetchError(f"Request failed: {url} ({type(exc).__name__})") from exc

        lowered = {k.lower(): v for k, v in response.headers.items()}
        if response.status_code == 304:
            return FetchResult(url, 304, b"", lowered, not_modified=True)
        if response.status_code in (401, 403, 429):
            raise AccessDenied(f"HTTP {response.status_code} from {parts.hostname}: {url}")
        if response.status_code >= 400:
            raise PoliteFetchError(f"HTTP {response.status_code}: {url}")
        if len(response.content) > MAX_BYTES:
            raise PoliteFetchError(f"Response larger than {MAX_BYTES} bytes: {url}")
        return FetchResult(str(response.url or url), response.status_code, response.content, lowered)

    def close(self) -> None:
        self.session.close()

    def __enter__(self) -> PoliteClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()
