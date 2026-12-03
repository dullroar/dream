"""The HTTP transport of the providers. It is the only module that opens a connection.

The transport never logs and never puts a header value in an error message. A header
can hold a credential.
"""
from __future__ import annotations

import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Mapping

from dream.providers.base import ProviderError


class TransportError(ProviderError):
    """No HTTP response came back. It is not known if the server got the request."""

    def __init__(self, message: str):
        super().__init__(message, retryable=True)


@dataclass(frozen=True)
class HttpResponse:
    """An HTTP response. The header names are in lower case."""

    status: int
    headers: dict[str, str] = field(default_factory=dict)
    body: bytes = b""


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """Do not follow a redirect: the request headers must not go to a different host."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: D102
        return None


def _safe_url(url: str) -> str:
    """Return the URL without the user information, the query and the fragment."""
    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return "<invalid URL>"
    host = parts.hostname or ""
    if parts.port:
        host = "%s:%d" % (host, parts.port)
    return urllib.parse.urlunsplit((parts.scheme, host, parts.path, "", ""))


class HttpTransport:
    """Send one HTTP request with `urllib.request`.

    `opener` is for tests only. It is an object with a method `open(request, timeout=...)`.
    """

    def __init__(self, opener: Any = None):
        self._opener = opener if opener is not None else urllib.request.build_opener(_NoRedirect())

    def request(
        self,
        method: str,
        url: str,
        headers: Mapping[str, str] | None = None,
        body: bytes | None = None,
        timeout: float = 60.0,
    ) -> HttpResponse:
        """Send the request and return the response for any HTTP status.

        The caller reads `status`. If no response comes back, raise `TransportError`.
        The transport does not follow a redirect and does not retry.
        """
        safe = _safe_url(url)
        try:
            scheme = urllib.parse.urlsplit(url).scheme.lower()
        except ValueError:
            scheme = ""
        if scheme != "https":
            raise ProviderError("the transport accepts only an https URL: " + safe)
        if body is not None and not isinstance(body, (bytes, bytearray)):
            raise TypeError("body must be bytes or None")
        req = urllib.request.Request(url, data=body, method=method.upper())
        for key, value in (headers or {}).items():
            req.add_header(key, value)
        try:
            with self._opener.open(req, timeout=timeout) as resp:
                return HttpResponse(
                    status=int(resp.status),
                    headers={k.lower(): v for k, v in resp.headers.items()},
                    body=resp.read(),
                )
        except urllib.error.HTTPError as exc:
            # A status of 300 or more. It is a response, not a transport failure.
            try:
                data = exc.read()
            except (OSError, ValueError):
                data = b""
            names = exc.headers.items() if exc.headers is not None else []
            return HttpResponse(
                status=int(exc.code),
                headers={k.lower(): v for k, v in names},
                body=data,
            )
        except (urllib.error.URLError, OSError) as exc:
            # The message has the type of the failure only: no header and no query.
            reason = getattr(exc, "reason", None)
            kind = type(reason).__name__ if isinstance(reason, BaseException) else type(exc).__name__
            raise TransportError("%s %s failed: %s" % (method.upper(), safe, kind)) from None
