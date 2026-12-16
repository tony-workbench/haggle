"""Hand-off files: carry an accepted hand-off from one tool's repository to another's (plan p.2, p.8).

The five tools live in five repositories. A hand-off between two of them leaves the first as a small JSON file and
enters the second through the same rules as a hand-off inside one toolkit:

- Export works only on a hand-off the user accepted, and the file holds only the fields that hand-off may carry
  (`dossier.HANDOFF_FIELDS`), the purchase title and a digest of the fields. No ids, tokens, times or account data.
- Import checks the format, that this repository runs the receiving tool, that every field is on the list for that
  pair, and the digest. It stores the file as a read-only source record and proposes the hand-off again; nothing
  passes until the user accepts it here, exactly as inside one toolkit, and declining leaves only the source record.

The file is deterministic: the same accepted hand-off always gives the same bytes, so a chain of repositories can be
checked file by file (`handoffs/` in each repository).
"""
from __future__ import annotations

import hashlib
import json

from . import dossier
from .ids import new_id, now_iso

FORMAT = "decisionkit-handoff/1"
MAX_BYTES = 64 * 1024


class HandoffFileError(ValueError):
    pass


def fields_digest(from_product: str, to_product: str, fields: dict) -> str:
    raw = json.dumps({"from": from_product, "to": to_product, "fields": fields}, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(raw.encode()).hexdigest()


def build(from_product: str, to_product: str, fields: dict, purchase_title: str) -> dict:
    allowed = dossier.HANDOFF_FIELDS.get((from_product, to_product))
    if allowed is None:
        raise HandoffFileError(f"no hand-off from {from_product} to {to_product}")
    extra = sorted(set(fields) - set(allowed))
    if extra:
        raise HandoffFileError("fields not allowed for this hand-off: " + ", ".join(extra))
    clean = {k: fields[k] for k in allowed if k in fields}
    return {"format": FORMAT, "from_product": from_product, "to_product": to_product, "purchase_title": (purchase_title or "")[:120],
            "fields": clean, "fields_digest": fields_digest(from_product, to_product, clean), "accepted_by_user": True}


def dumps(doc: dict) -> str:
    return json.dumps(doc, indent=2, sort_keys=True) + "\n"


def export(db, workspace_id: str, handoff_id: str) -> dict:
    """The file for one accepted hand-off of this workspace."""
    row = db.one("SELECT h.*, r.product AS from_product FROM handoffs h JOIN results r ON r.result_id=h.from_result "
                 "WHERE h.handoff_id=? AND h.workspace_id=?", (handoff_id or "", workspace_id))
    if row is None:
        raise PermissionError("no such hand-off in this workspace")
    if row["state"] != "accepted":
        raise HandoffFileError(f"this hand-off is {row['state']}; only a hand-off the user accepted can leave as a file")
    title = ""
    if row["dossier_id"]:
        d = db.one("SELECT title FROM dossiers WHERE dossier_id=? AND workspace_id=?", (row["dossier_id"], workspace_id))
        title = d["title"] if d is not None else ""
    return build(row["from_product"], row["to_product"], json.loads(row["fields_json"]), title)


def check(doc, installed: tuple) -> dict:
    """Validate a parsed file. Returns the clean document or raises HandoffFileError."""
    if not isinstance(doc, dict):
        raise HandoffFileError("a hand-off file is one JSON object")
    if len(json.dumps(doc)) > MAX_BYTES:
        raise HandoffFileError("hand-off file too large")
    if doc.get("format") != FORMAT:
        raise HandoffFileError(f"unknown format {doc.get('format')!r}; expected {FORMAT}")
    frm, to = doc.get("from_product"), doc.get("to_product")
    if to not in installed:
        raise HandoffFileError(f"this hand-off goes to {to}, which this repository does not run (it runs {', '.join(installed)})")
    allowed = dossier.HANDOFF_FIELDS.get((frm, to))
    if allowed is None:
        raise HandoffFileError(f"no hand-off from {frm} to {to}")
    fields = doc.get("fields")
    if not isinstance(fields, dict) or not all(isinstance(v, (str, int, float, bool)) for v in fields.values()):
        raise HandoffFileError("fields must be an object of plain values")
    extra = sorted(set(fields) - set(allowed))
    if extra:
        raise HandoffFileError("fields not allowed for this hand-off: " + ", ".join(extra))
    if doc.get("fields_digest") != fields_digest(frm, to, fields):
        raise HandoffFileError("the fields do not match their digest; the file was changed after export")
    if doc.get("accepted_by_user") is not True:
        raise HandoffFileError("only a hand-off the user accepted can be imported")
    return {"from_product": frm, "to_product": to, "fields": fields, "purchase_title": str(doc.get("purchase_title") or "")[:120]}


def import_file(db, workspace_id: str, doc, installed: tuple, dossier_id: str | None = None) -> dict:
    """Store the file as a source record and propose the hand-off. The user still has to accept it here."""
    clean = check(doc, installed)
    rid = new_id("res")
    body = {"result_id": rid, "product": clean["from_product"], "status": "imported", "data": {**clean["fields"], "title": clean["purchase_title"]},
            "summary": f"Hand-off file from {clean['from_product']}", "evidence": [], "missing": [], "sources": []}
    raw = json.dumps(doc, sort_keys=True)
    with db.tx() as c:
        c.execute("INSERT INTO results VALUES (?,?,?,?,?,?,?,?,?,?,0,NULL,0,NULL,?)",
                  (rid, workspace_id, clean["from_product"], "imported", FORMAT, now_iso(),
                   "sha256:" + hashlib.sha256(raw.encode()).hexdigest(), raw, json.dumps(body, sort_keys=True), None, 0))
    if dossier_id is None and clean["purchase_title"]:
        dossier_id = dossier.create(db, workspace_id, clean["purchase_title"])
    if dossier_id is not None:
        with db.tx() as c:
            dossier.attach(c, workspace_id, dossier_id, clean["from_product"], None, rid)
    prop = dossier.propose(db, workspace_id, {"product": clean["from_product"], "result_id": rid}, clean["to_product"],
                           clean["fields"], dossier_id)
    return {**prop, "imported_result_id": rid, "dossier_id": dossier_id, "from_product": clean["from_product"],
            "to_product": clean["to_product"], "next": "accept or decline this hand-off; nothing passes until you accept"}
