"""The hub's HTTP client for the upstream. Takes an ``httpx.Client`` so tests can wire it to
another app in the same process; nothing here logs a response body (bootstrap carries PIN
and token hashes)."""

from __future__ import annotations

from typing import Any

import httpx

from ..errors import VoidPosError


class UpstreamUnreachable(VoidPosError):
    """No answer from the upstream (offline, DNS, timeout, a 5xx). Retried with back-off."""

    status_code = 503
    code = "upstream_unreachable"


class UpstreamRefused(VoidPosError):
    """The upstream answered and said no (the key is wrong or revoked, or the venue differs)."""

    status_code = 502
    code = "upstream_refused"


class HubClient:
    def __init__(self, base_url: str, key: str, *, http: httpx.Client | None = None) -> None:
        self._http = http or httpx.Client(timeout=20.0)
        self._base = base_url.rstrip("/")
        self._headers = {"Authorization": f"Bearer {key}"}

    def _call(self, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        try:
            response = self._http.request(
                method, self._base + path, headers=self._headers, **kwargs
            )
        except httpx.HTTPError as exc:
            raise UpstreamUnreachable(
                f"can't reach the upstream server ({type(exc).__name__})"
            ) from exc
        if response.status_code >= 500:
            raise UpstreamUnreachable(f"the upstream server is unwell (HTTP {response.status_code})")
        if response.status_code >= 400:
            detail = ""
            try:
                detail = str(response.json().get("detail", ""))
            except (ValueError, AttributeError):
                pass
            raise UpstreamRefused(
                f"the upstream refused the hub (HTTP {response.status_code}): {detail}".rstrip(": ")
            )
        # A sign-in page from the venue's router or a redirect is not the upstream answering.
        try:
            body = response.json() if response.status_code == 200 else None
        except ValueError:
            body = None
        if not isinstance(body, dict):
            raise UpstreamUnreachable(
                f"the answer did not come from a Void POS server (HTTP {response.status_code})"
            )
        return body

    def bootstrap(self, *, cursor: str | None) -> dict[str, Any]:
        return self._call("GET", "/hub/bootstrap", params={"cursor": cursor} if cursor else None)

    def events(self, *, cursor: str | None, limit: int, since: str | None) -> dict[str, Any]:
        params: dict[str, Any] = {"limit": limit}
        if cursor:
            params["cursor"] = cursor
        if since:
            params["since"] = since
        return self._call("GET", "/hub/events", params=params)

    def replicate(self, events: list[dict[str, Any]]) -> dict[str, Any]:
        return self._call("POST", "/hub/replicate", json={"events": events})
