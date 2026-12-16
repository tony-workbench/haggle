"""Ids, digests and the clock. The clock can be pinned for tests and demos."""
from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import datetime, timezone

_PINNED: list[str] = []


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:20]}"


def canonical(obj) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def digest(obj) -> str:
    data = obj if isinstance(obj, (bytes, bytearray)) else (obj if isinstance(obj, str) else canonical(obj)).encode("utf-8")
    return "sha256:" + hashlib.sha256(data).hexdigest()


def pin_clock(iso: str | None):
    """Pin now() to an ISO time (or unpin with None). DK_NOW in the environment does the same."""
    _PINNED.clear()
    if iso:
        _PINNED.append(iso)


def now() -> datetime:
    pinned = _PINNED[0] if _PINNED else os.environ.get("DK_NOW")
    if pinned:
        dt = datetime.fromisoformat(pinned.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc)


def now_iso() -> str:
    return now().astimezone(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")
