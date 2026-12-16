"""Simulated text recognition for photos and screenshots (no OCR service key in the demo).

A demo image is a real PNG whose tEXt chunks carry the text a recognizer would return and, optionally,
recognition boxes with per-character confidence. The reader returns exactly what the chunks say and labels
the output "simulated recognition", so the demo never claims to have read pixels. A PNG without the chunks
returns status "unreadable" and asks the user to paste the text or retake the photo.
"""
from __future__ import annotations

import json
import struct
import zlib

SIGNATURE = b"\x89PNG\r\n\x1a\n"
TEXT_KEY = "dk-text"
BOXES_KEY = "dk-boxes"


def _chunk(kind: bytes, data: bytes) -> bytes:
    return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)


def make_png(text: str, boxes: list | None = None, width: int = 320, height: int = 200, shade: int = 236) -> bytes:
    """Build a plain light-gray PNG that carries the recognition result in tEXt chunks."""
    raw = b"".join(b"\x00" + bytes([shade]) * width for _ in range(height))
    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    chunks = [_chunk(b"IHDR", ihdr), _chunk(b"tEXt", TEXT_KEY.encode() + b"\x00" + text.encode("latin-1", "replace"))]
    if boxes is not None:
        chunks.append(_chunk(b"tEXt", BOXES_KEY.encode() + b"\x00" + json.dumps(boxes).encode("latin-1", "replace")))
    chunks += [_chunk(b"IDAT", zlib.compress(raw, 9)), _chunk(b"IEND", b"")]
    return SIGNATURE + b"".join(chunks)


def read_png(data: bytes) -> dict:
    if not data.startswith(SIGNATURE):
        return {"status": "unreadable", "reason": "not a PNG image", "text": "", "boxes": [], "simulated": True}
    pos, texts = len(SIGNATURE), {}
    while pos + 8 <= len(data):
        (length,) = struct.unpack(">I", data[pos:pos + 4])
        kind = data[pos + 4:pos + 8]
        body = data[pos + 8:pos + 8 + length]
        if kind == b"tEXt" and b"\x00" in body:
            k, v = body.split(b"\x00", 1)
            texts[k.decode("latin-1")] = v.decode("latin-1")
        pos += 12 + length
        if kind == b"IEND":
            break
    if TEXT_KEY not in texts:
        return {"status": "unreadable", "reason": "no text could be recognized; paste the text or retake the photo",
                "text": "", "boxes": [], "simulated": True}
    boxes = json.loads(texts[BOXES_KEY]) if BOXES_KEY in texts else []
    return {"status": "ok", "text": texts[TEXT_KEY], "boxes": boxes, "simulated": True,
            "label": "Simulated recognition: text was embedded in this demo image."}
