"""A small JSON-over-HTTPS client on the standard library."""

from __future__ import annotations

import http.client
import json
import time
import urllib.error
import urllib.request
from dataclasses import dataclass

from .base import Unavailable

TIMEOUT = 30
MAX_WAIT = 10  # seconds; longer rate-limit waits are reported instead
sleep = time.sleep


@dataclass
class Response:
    status: int
    headers: dict[str, str]
    data: object  # parsed JSON, or None


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Redirects are not followed: the token must not go to another host, and a
    write must not turn into something else. A 3xx comes back as an answer."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: PLR0913
        return None


_opener = urllib.request.build_opener(_NoRedirect)


def _send(method: str, url: str, headers: dict[str, str], body: bytes | None):
    """One HTTP exchange: (status, headers, raw body). Replaced in tests."""
    request = urllib.request.Request(url, data=body, headers=headers, method=method)
    try:
        with _opener.open(request, timeout=TIMEOUT) as r:
            return r.status, dict(r.headers.items()), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers.items()) if e.headers else {}, e.read()


def request(
    method: str,
    url: str,
    headers: dict[str, str],
    payload: object = None,
    retry: bool = False,
) -> Response:
    """Send a request. With `retry`, a rate limit or server error is retried once.

    Only reads are retried: repeating a create could make a second ticket.
    """
    body = json.dumps(payload).encode() if payload is not None else None
    headers = {"Accept": "application/json", **headers}
    if body is not None:
        headers["Content-Type"] = "application/json"
    for attempt in (1, 2):
        try:
            status, raw_headers, raw = _send(method, url, headers, body)
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as e:
            if retry and attempt == 1:
                continue
            raise Unavailable(f"could not reach {url}: {getattr(e, 'reason', e)}") from e
        hdrs = {k.lower(): v for k, v in raw_headers.items()}
        if retry and attempt == 1 and (status == 429 or status >= 500):
            wait = _retry_after(hdrs)
            if wait <= MAX_WAIT:
                sleep(wait)
                continue
        try:
            data = json.loads(raw) if raw else None
        except ValueError:
            data = None
        return Response(status, hdrs, data)
    raise AssertionError("unreachable")


def _retry_after(headers: dict[str, str]) -> float:
    try:
        return max(0.0, float(headers.get("retry-after", "1")))
    except ValueError:
        return 1.0
