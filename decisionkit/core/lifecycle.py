"""Leaving and deleting (plan p.4, p.12).

User exit deletes originals, extractions, reminders and search index entries for the workspace.
Every deletion is also written to an append-only tombstone log kept outside the database, and
restore() re-applies the log, so restoring an older backup never brings deleted data back.

The tombstone log travels with every backup (backup/tombstones.log). restore() merges the logs it can find (the
home's own log, the backup's log and any newer logs passed in `tombstones`). It refuses when no log exists at all,
and, in a fresh home (no log of its own), unless a newer log is passed in `tombstones` or the operator states that
this backup is the newest one (newest=True): a fresh home cannot know about deletions made after an older backup.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

from .db import WORKSPACE_TABLES
from .ids import now_iso


class RestoreRefused(RuntimeError):
    pass


def _log_lines(path: Path) -> list[str]:
    return [ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip()] if path.is_file() else []


class Lifecycle:
    def __init__(self, kit):
        self.kit = kit
        self.log = Path(kit.home) / "tombstones.log"

    def _tomb(self, entry: dict):
        entry = {**entry, "at": now_iso()}
        with open(self.log, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, sort_keys=True) + "\n")

    def exit_workspace(self, workspace_id: str) -> dict:
        db = self.kit.db
        counts = {}
        with db.tx() as c:
            for t in WORKSPACE_TABLES:
                counts[t] = c.execute(f"DELETE FROM {t} WHERE workspace_id=?", (workspace_id,)).rowcount
            c.execute("DELETE FROM workspaces WHERE workspace_id=?", (workspace_id,))
        self.kit.blobs.purge_workspace(workspace_id)
        self.kit.index_drop(workspace_id)
        self._tomb({"scope": "workspace", "workspace_id": workspace_id})
        return {"workspace_id": workspace_id, "deleted_rows": counts, "blobs": "purged", "index": "dropped"}

    @staticmethod
    def _delete_items(c, ws: str, e: dict):
        """The one deletion used both live and when a tombstone is re-applied after a restore, so both remove the same rows."""
        for r in e.get("result_ids", []):
            for t in ("results", "evidence", "result_sources", "todos", "dossier_items", "search_index"):
                c.execute(f"DELETE FROM {t} WHERE result_id=? AND workspace_id=?", (r, ws))
            if e.get("drop_reminders"):
                c.execute("DELETE FROM reminders WHERE result_id=? AND workspace_id=?", (r, ws))
            else:
                c.execute("UPDATE reminders SET state='revoked', note='deleted by the user' WHERE result_id=? AND workspace_id=?", (r, ws))
            c.execute("DELETE FROM handoffs WHERE from_result=? AND workspace_id=?", (r, ws))
        for rec in e.get("record_ids", []):
            c.execute("DELETE FROM records WHERE record_id=? AND workspace_id=?", (rec, ws))
        for h in e.get("handoff_ids", []):
            c.execute("DELETE FROM handoffs WHERE handoff_id=? AND workspace_id=?", (h, ws))
        for d in e.get("dossier_ids", []):
            c.execute("DELETE FROM dossier_items WHERE dossier_id=? AND workspace_id=?", (d, ws))
            c.execute("DELETE FROM dossiers WHERE dossier_id=? AND workspace_id=?", (d, ws))
        # ids or document references whose copies live in cached replies, events and to-dos
        for needle in [*e.get("result_ids", []), *e.get("refs", [])]:
            like = "%" + needle + "%"
            c.execute("DELETE FROM idempotency WHERE workspace_id=? AND response_json LIKE ?", (ws, like))
            c.execute("DELETE FROM events WHERE workspace_id=? AND payload_json LIKE ?", (ws, like))
        for ref in e.get("refs", []):
            c.execute("DELETE FROM todos WHERE workspace_id=? AND (dedup_key LIKE ? OR action_link LIKE ?)", (ws, f"%{ref}%", f"%{ref}%"))

    def purge_items(self, workspace_id: str, blob_ids=(), result_ids=(), record_ids=(), handoff_ids=(), refs=(),
                    drop_reminders: bool = False) -> dict:
        """Delete one document (or item) and everything derived from it, and write the same deletion to the tombstone log."""
        db = self.kit.db
        gone_blobs = []
        for b in blob_ids:
            gone_blobs += self.kit.blobs.delete(db, workspace_id, b)
        entry = {"scope": "items", "workspace_id": workspace_id, "blob_ids": gone_blobs,
                 "result_ids": list(result_ids), "record_ids": list(record_ids)}
        if handoff_ids:
            entry["handoff_ids"] = list(handoff_ids)
        if refs:
            entry["refs"] = list(refs)
        if drop_reminders:
            entry["drop_reminders"] = True
        with db.tx() as c:
            self._delete_items(c, workspace_id, entry)
        self._tomb(entry)
        return {"blobs": gone_blobs, "results": list(result_ids), "records": list(record_ids)}

    def forget_dossiers(self, workspace_id: str, dossier_ids) -> int:
        """Delete purchase records (their titles can come from a deleted document) and tombstone them, so a restored
        backup does not bring them back."""
        ids = [d for d in dossier_ids if d]
        if not ids:
            return 0
        n = 0
        with self.kit.db.tx() as c:
            for d in ids:
                c.execute("DELETE FROM dossier_items WHERE dossier_id=? AND workspace_id=?", (d, workspace_id))
                n += c.execute("DELETE FROM dossiers WHERE dossier_id=? AND workspace_id=?", (d, workspace_id)).rowcount
        self._tomb({"scope": "items", "workspace_id": workspace_id, "dossier_ids": ids})
        return n

    def backup(self, dest: str) -> str:
        dest_p = Path(dest)
        dest_p.mkdir(parents=True, exist_ok=True)
        src = sqlite3.connect(self.kit.db.path)
        dst = sqlite3.connect(str(dest_p / "toolkit.sqlite3"))
        with dst:
            src.backup(dst)
        src.close()
        dst.close()
        if (dest_p / "blobs").exists():
            shutil.rmtree(dest_p / "blobs")
        shutil.copytree(self.kit.blobs.root, dest_p / "blobs")
        # the tombstone log goes with the backup (an empty log when nothing was deleted yet); a home that has made a
        # backup always keeps a log, so a later restore here is never mistaken for a fresh home
        self.log.touch(exist_ok=True)
        (dest_p / "tombstones.log").write_text("".join(ln + "\n" for ln in _log_lines(self.log)), encoding="utf-8")
        return str(dest_p)

    def restore(self, src: str, tombstones=(), newest: bool = False) -> dict:
        """Restore a backup, then re-apply every known deletion. `tombstones`: extra tombstone logs or backup folders
        (for example the newest backup) whose deletions must also hold."""
        src_p = Path(src)
        extra = [tombstones] if isinstance(tombstones, (str, Path)) else list(tombstones or ())
        if not self.log.is_file() and not extra and not newest:
            raise RestoreRefused("this home has no tombstone log: pass the newest backup or the old home's tombstones.log as "
                                 "tombstones, or newest=True if this is the newest backup, so deleted data cannot come back")
        sources = [self.log, src_p / "tombstones.log"]
        for t in extra:
            tp = Path(t)
            sources.append(tp / "tombstones.log" if tp.is_dir() else tp)
        if not any(p.is_file() for p in sources):
            raise RestoreRefused("no tombstone log in this home, in the backup or given: restoring could bring deleted data back; "
                                 "pass the newest backup or the old home's tombstones.log")
        merged, seen = [], set()
        for p in sources:
            for ln in _log_lines(p):
                if ln not in seen:
                    seen.add(ln)
                    merged.append(ln)
        self.kit.db.close()
        shutil.copyfile(src_p / "toolkit.sqlite3", self.kit.db.path)
        for suffix in ("-wal", "-shm"):
            Path(self.kit.db.path + suffix).unlink(missing_ok=True)
        shutil.rmtree(self.kit.blobs.root, ignore_errors=True)
        shutil.copytree(src_p / "blobs", self.kit.blobs.root)
        self.log.write_text("".join(ln + "\n" for ln in merged), encoding="utf-8")
        reapplied = self.reapply()
        return {"restored_from": str(src_p), "tombstones_reapplied": reapplied}

    def reapply(self) -> int:
        if not self.log.exists():
            return 0
        n = 0
        for line in self.log.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            e = json.loads(line)
            if e["scope"] == "workspace":
                db = self.kit.db
                with db.tx() as c:
                    for t in WORKSPACE_TABLES:
                        c.execute(f"DELETE FROM {t} WHERE workspace_id=?", (e["workspace_id"],))
                    c.execute("DELETE FROM workspaces WHERE workspace_id=?", (e["workspace_id"],))
                self.kit.blobs.purge_workspace(e["workspace_id"])
                self.kit.index_drop(e["workspace_id"])
            else:
                ws = e["workspace_id"]
                for b in e.get("blob_ids", []):
                    p = Path(self.kit.blobs.root) / ws / b
                    p.unlink(missing_ok=True)
                with self.kit.db.tx() as c:
                    for b in e.get("blob_ids", []):
                        c.execute("DELETE FROM blobs WHERE blob_id=? AND workspace_id=?", (b, ws))
                    self._delete_items(c, ws, e)
            n += 1
        return n
