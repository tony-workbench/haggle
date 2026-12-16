"""Text size on the pages, checked without a browser.

The Mac check measures text size in real Chrome; this scan catches the same mistake in the cloud: every
font size written in the site's CSS, inline styles and scripts must come to 12 px or more (with the 16 px
page base), and the elements browsers draw smaller by default (small, sub, sup) need a stated size.
"""

import re
import unittest
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
BASE_PX = 16.0
MIN_PX = 12.0
SIZE = re.compile(r"(?:font-size\s*:\s*|fontSize\s*[:=]\s*[\"']?|font\s*:\s*(?:(?:italic|bold|normal|[1-9]00)\s+)*)"
                  r"(\d*\.?\d+)\s*(px|rem|em|pt|%)", re.I)
KEYWORD = re.compile(r"font-size\s*:\s*(xx-small|x-small|small|smaller)\b", re.I)
SMALL_TAGS = re.compile(r"<(small|sub|sup)\b|el\(\s*[\"'](small|sub|sup)[\"']", re.I)


def px(value, unit):
    v = float(value)
    return {"px": v, "pt": v * 4 / 3, "rem": v * BASE_PX, "em": v * BASE_PX, "%": v * BASE_PX / 100}[unit.lower()]


def scan(root=SITE):
    """[(file:line, what)] for every text size under 12 px."""
    hits = []
    for p in sorted(root.rglob("*")):
        if not p.is_file() or p.suffix not in {".css", ".html", ".js"}:
            continue
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            where = "%s:%d" % (p.relative_to(root), i)
            for m in SIZE.finditer(line):
                if px(m.group(1), m.group(2)) < MIN_PX:
                    hits.append((where, m.group(0).strip()))
            for m in KEYWORD.finditer(line):
                hits.append((where, m.group(0).strip()))
            for m in SMALL_TAGS.finditer(line):
                hits.append((where, "default-size <%s> element" % (m.group(1) or m.group(2)).lower()))
    return hits


class TextSize(unittest.TestCase):
    def test_no_text_under_12_px(self):
        self.assertEqual(scan(), [], "text sizes under %d px" % MIN_PX)

    def test_the_scan_finds_small_sizes(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            (root / "a.css").write_text(".x { font-size: 11px }\n.y { font: bold 0.6rem sans-serif }\n.z { font-size: 12px }\n")
            (root / "b.html").write_text('<style>.k { font-size: x-small }</style><p>a<small>b</small></p>\n')
            (root / "c.js").write_text('el("span", { style: "font-size: 8pt" }, "x");\n')
            found = sorted(w for w, _ in scan(root))
            self.assertEqual(found, ["a.css:1", "a.css:2", "b.html:1", "b.html:1", "c.js:1"])


if __name__ == "__main__":
    unittest.main()
