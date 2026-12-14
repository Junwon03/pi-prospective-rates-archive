import http.client
import json
import time
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .protocol import UTC, utc_text

ENDPOINT = "https://api.stlouisfed.org/fred/series/observations"
MAX_RESPONSE = 256 * 1024


class FetchError(Exception):
    def __init__(self, code, retryable=False, retry_after=0):
        super().__init__(code)
        self.code = code
        self.retryable = retryable
        self.retry_after = retry_after


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def retry_delay(value, now):
    if value:
        try:
            return max(0, int(value))
        except ValueError:
            from email.utils import parsedate_to_datetime

            try:
                return max(0, (parsedate_to_datetime(value) - now()).total_seconds())
            except (TypeError, ValueError, OverflowError):
                pass
    return 0


def parse_observations(body, start, end):
    try:
        payload = json.loads(body)
    except (UnicodeError, json.JSONDecodeError):
        raise FetchError("invalid_json", retryable=True) from None

    try:
        observations = payload["observations"]
        if not isinstance(observations, list) or payload["count"] != len(observations):
            raise ValueError
        rows = []
        seen = set()
        for item in observations:
            obs = date.fromisoformat(item["date"])
            first = date.fromisoformat(item["realtime_start"])
            last = date.fromisoformat(item["realtime_end"])
            value = item["value"]
            if obs in seen or not start <= obs <= end or first > last:
                raise ValueError
            if not isinstance(value, str) or len(value) > 40:
                raise ValueError
            if value != "." and (value.strip() != value or not Decimal(value).is_finite()):
                raise ValueError
            seen.add(obs)
            rows.append((obs.isoformat(), first.isoformat(), last.isoformat(), value))
        return sorted(rows)
    except (KeyError, ValueError, TypeError, InvalidOperation):
        raise FetchError("invalid_schema") from None


def fetch_series(series, start, end, api_key, *, now=lambda: datetime.now(UTC),
                 sleep=time.sleep, opener=None):
    params = {
        "series_id": series,
        "observation_start": start.isoformat(),
        "observation_end": end.isoformat(),
        "file_type": "json",
        "units": "lin",
        "output_type": 1,
        "api_key": api_key,
    }
    request = Request(ENDPOINT + "?" + urlencode(params), headers={"Accept": "application/json"})
    open_request = opener or build_opener(NoRedirect()).open
    for attempt in range(1, 4):
        try:
            with open_request(request, timeout=12) as response:
                body = response.read(MAX_RESPONSE + 1)
                received = utc_text(now())
            if len(body) > MAX_RESPONSE:
                raise FetchError("response_too_large")
            rows = parse_observations(body, start, end)
            return rows, {
                "result": "ok", "attempts": attempt, "received_at_utc": received,
            }
        except HTTPError as error:
            failure = FetchError(
                f"http_{error.code}", error.code in (408, 429) or 500 <= error.code <= 599,
                retry_delay(error.headers.get("Retry-After") if error.headers else None, now),
            )
            error.close()
        except (URLError, OSError, http.client.HTTPException):
            failure = FetchError("transport_error", retryable=True)
        except FetchError as error:
            failure = error
        wait = max(2 ** (attempt - 1), failure.retry_after)
        if attempt == 3 or not failure.retryable or wait > 30:
            return [], {"result": "failed", "attempts": attempt, "error": failure.code}
        sleep(wait)
    raise AssertionError("retry loop exhausted")
