"""Private object storage: one folder per workspace, content-addressed, never shared between workspaces.

Stands in for the plan's private object store (p.9). Files are written with owner-only permissions.
"""
from __future__ import annotations

import hashlib
import os
import shutil
from pathlib import Path

from .ids import new_id, now_iso


class BlobStore:
    def __init__(self, root: str | os.PathLike):
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _dir(self, workspace_id: str) -> Path:
        if not workspace_id or "/" in workspace_id or ".." in workspace_id:
            raise ValueError("bad workspace id")
        d = self.root / workspace_id
        d.mkdir(parents=True, exist_ok=True, mode=0o700)
        return d

    def put(self, db, workspace_id: str, data: bytes, name: str, media_type: str, derived_from: str | None = None) -> str:
        cd = "sha256:" + hashlib.sha256(data).hexdigest()
        blob_id = new_id("blob")
        path = self._dir(workspace_id) / blob_id
        with open(path, "wb") as f:
            f.write(data)
        os.chmod(path, 0o600)
        with db.tx() as c:
            c.execute("INSERT INTO blobs VALUES (?,?,?,?,?,?,?,?)",
                      (blob_id, workspace_id, cd, media_type, name[:200], len(data), now_iso(), derived_from))
        return blob_id

    def get(self, db, workspace_id: str, blob_id: str) -> bytes:
        row = db.one("SELECT workspace_id FROM blobs WHERE blob_id=?", (blob_id,))
        if row is None or row["workspace_id"] != workspace_id:
            raise PermissionError("no such blob in this workspace")
        return (self._dir(workspace_id) / blob_id).read_bytes()

    def delete(self, db, workspace_id: str, blob_id: str) -> list[str]:
        """Delete a blob and every blob derived from it. Returns the deleted ids."""
        gone = []
        stack = [blob_id]
        while stack:
            b = stack.pop()
            row = db.one("SELECT workspace_id FROM blobs WHERE blob_id=?", (b,))
            if row is None or row["workspace_id"] != workspace_id:
                continue
            for child in db.query("SELECT blob_id FROM blobs WHERE derived_from=? AND workspace_id=?", (b, workspace_id)):
                stack.append(child["blob_id"])
            (self._dir(workspace_id) / b).unlink(missing_ok=True)
            with db.tx() as c:
                c.execute("DELETE FROM blobs WHERE blob_id=?", (b,))
            gone.append(b)
        return gone

    def purge_workspace(self, workspace_id: str):
        shutil.rmtree(self.root / workspace_id, ignore_errors=True)
