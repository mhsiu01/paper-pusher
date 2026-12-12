"""Talk to the paper APIs, spacing requests and retrying transient failures."""
import contextlib
import http.client
import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

from .config import OA_BASE, OA_KEY, OA_MAIL, S2_BASE, S2_KEY


class FetchError(RuntimeError):
    """A paper service request failed."""


class RateLimited(FetchError):
    """A paper service returned HTTP 429."""


_state = threading.local()
_EXPIRED = 'The paper service request time budget expired.'


def _remaining():
    deadline = getattr(_state, 'deadline', None)
    return None if deadline is None else max(0.0, deadline - time.monotonic())


def _check_budget():
    remaining = _remaining()
    if remaining is not None and remaining <= 0:
        raise FetchError(_EXPIRED)
    return remaining


def _sleep(seconds):
    remaining = _check_budget()
    if remaining is not None and seconds >= remaining:
        time.sleep(remaining)
        raise FetchError(_EXPIRED)
    time.sleep(seconds)
    _check_budget()


@contextlib.contextmanager
def budget(seconds):
    """Limit elapsed time across requests in this thread, including waits."""
    previous = getattr(_state, 'deadline', None)
    deadline = time.monotonic() + max(0.0, seconds)
    _state.deadline = min(previous, deadline) if previous is not None else deadline
    try:
        yield
    finally:
        _state.deadline = previous


class Limiter:
    """Space requests by at least the configured interval."""

    def __init__(self, per_sec):
        self.interval = 1.0 / per_sec if per_sec > 0 else 0.0
        self.last = 0.0
        self.lock = threading.Lock()

    def wait(self):
        remaining = _check_budget()
        if not self.lock.acquire(timeout=-1 if remaining is None else remaining):
            raise FetchError(_EXPIRED)
        try:
            _check_budget()
            gap = self.last + self.interval - time.monotonic()
            if gap > 0:
                _sleep(gap)
            self.last = time.monotonic()
        finally:
            self.lock.release()


s2_limiter = Limiter(float(os.environ.get('PAPERPUSHER_S2_RPS', '1')))
oa_limiter = Limiter(float(os.environ.get('PAPERPUSHER_OA_RPS', '5')))


def _http(url, data=None, headers=None, tries=3):
    hdrs = {'User-Agent': 'paper-pusher/0.1', 'Accept': 'application/json'}
    if headers:
        hdrs.update(headers)
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        hdrs['Content-Type'] = 'application/json'
    attempts = max(1, min(3, tries))
    last = None
    for attempt in range(attempts):
        remaining = _check_budget()
        timeout = min(10.0, remaining) if remaining is not None else 10.0
        req = urllib.request.Request(url, data=body, headers=hdrs)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                result = json.load(resp)
            _check_budget()
            return result
        except urllib.error.HTTPError as exc:
            exc.close()
            last = exc
            if exc.code == 429:
                raise RateLimited('The paper service returned HTTP 429 (rate limit). Try again later or configure an API key.') from exc
            if exc.code in (401, 403):
                raise FetchError(f'The paper service returned HTTP {exc.code}. Check your API key.') from exc
            if exc.code == 404:
                raise FetchError('Paper not found (HTTP 404). Check its DOI, arXiv ID, or link.') from exc
            if exc.code not in (500, 502, 503, 504):
                raise FetchError(f'The paper service returned HTTP {exc.code}: {exc.reason}.') from exc
        except (json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise FetchError(f'The paper service returned invalid JSON: {exc}.') from exc
        except (OSError, http.client.HTTPException) as exc:
            last = exc
        _check_budget()
        if attempt + 1 < attempts:
            _sleep(min(2 ** attempt, 5))
    raise FetchError(f'Could not fetch from the paper service after {attempts} attempt(s): {last}.') from last


def s2(path, params=None, post=None, tries=3):
    s2_limiter.wait()
    url = S2_BASE + path
    if params:
        url += '?' + urllib.parse.urlencode(params)
    headers = {'x-api-key': S2_KEY} if S2_KEY else None
    out = _http(url, data=post, headers=headers, tries=tries)
    if isinstance(out, dict) and 'code' in out and 'message' in out:
        raise FetchError(f"Semantic Scholar: {out['message']}")
    return out


def oa(path, params):
    oa_limiter.wait()
    merged = dict(params)
    merged['mailto'] = OA_MAIL
    if OA_KEY:
        merged['api_key'] = OA_KEY
    return _http(OA_BASE + path + '?' + urllib.parse.urlencode(merged))
