"""HTTP to this machine's own server without any proxy.

A proxy set in the environment (or, on macOS, in the system settings that Python reads) can catch
requests to 127.0.0.1 and fail them. Requests to a loopback address go direct; anything else uses
the normal urllib settings.
"""

from __future__ import annotations

import urllib.parse
import urllib.request

_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))
LOOPBACK = {"127.0.0.1", "localhost", "::1"}


def urlopen(req, timeout=30):
    url = req.full_url if isinstance(req, urllib.request.Request) else req
    host = urllib.parse.urlsplit(url).hostname or ""
    if host in LOOPBACK:
        return _DIRECT.open(req, timeout=timeout)
    return urllib.request.urlopen(req, timeout=timeout)  # nosec B310 - caller-chosen service address
