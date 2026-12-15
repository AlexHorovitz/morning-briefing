"""Small HTTP helper. Error text never includes the URL, which may be a secret."""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from morning_brief.errors import BriefError


def request_bytes(
    url: str,
    *,
    method: str = "GET",
    data: bytes | None = None,
    headers: dict | None = None,
    timeout: int = 30,
) -> bytes:
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            return response.read()
    except urllib.error.HTTPError as exc:
        raise BriefError(f"The service returned HTTP {exc.code}.") from exc
    except urllib.error.URLError as exc:
        raise BriefError("The service could not be reached.") from exc
    except TimeoutError as exc:
        raise BriefError("The service did not answer in time.") from exc


def request_json(url: str, **kwargs) -> dict:
    raw = request_bytes(url, **kwargs)
    try:
        data = json.loads(raw.decode("utf-8"))
    except json.JSONDecodeError as exc:
        raise BriefError("The service did not return JSON.") from exc
    if not isinstance(data, dict):
        raise BriefError("The service returned an unexpected payload.")
    return data
