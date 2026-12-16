"""A missing part printed as the word "null", caught without a browser.

`Element.append(null)` and `replaceChildren(null)` print the text "null" (round 2 of the Mac check found it under the
Haggle over-budget result). The page self-check catches it on the pages it opens; this scan catches it in every
state of every page: no argument handed straight to append, replaceChildren, prepend, after, before or replaceWith may
be a `cond ? x : null` choice, an `a && b` (which can print "false"), a bare null, or a call to a page function that
can return nothing. Use `el()` (it skips empty parts) or `DK.put` / `DK.fill` (append and replace, skipping them).
"""

import re
import unittest
from pathlib import Path

SITE = Path(__file__).resolve().parent.parent / "site"
CALL = re.compile(r"\.(append|replaceChildren|prepend|after|before|replaceWith)\(")
COMMENT = re.compile(r"(?m)^[ \t]*//.*$|(?<=[;{}),])[ \t]*//[^\n]*")


def match_paren(s, i):
    """Index of the bracket that closes the one at s[i], skipping strings."""
    depth, j, q = 0, i, None
    while j < len(s):
        c = s[j]
        if q:
            if c == "\\":
                j += 2
                continue
            if c == q:
                q = None
        elif c in "\"'`":
            q = c
        elif c in "([{":
            depth += 1
        elif c in ")]}":
            depth -= 1
            if depth == 0:
                return j
        j += 1
    return -1


def split_top(s):
    """Split call arguments on the commas that are not inside brackets or strings."""
    out, depth, q, cur, j = [], 0, None, "", 0
    while j < len(s):
        c = s[j]
        if q:
            cur += c
            if c == "\\" and j + 1 < len(s):
                cur += s[j + 1]
                j += 2
                continue
            if c == q:
                q = None
        elif c in "\"'`":
            q = c
            cur += c
        elif c in "([{":
            depth += 1
            cur += c
        elif c in ")]}":
            depth -= 1
            cur += c
        elif c == "," and depth == 0:
            out.append(cur)
            cur = ""
        else:
            cur += c
        j += 1
    if cur.strip():
        out.append(cur)
    return out


def top_level(s):
    """The argument with everything inside brackets and strings blanked out."""
    out, depth, q, j = [], 0, None, 0
    while j < len(s):
        c = s[j]
        if q:
            if c == "\\":
                out.append("  ")
                j += 2
                continue
            if c == q:
                q = None
            out.append(" ")
        elif c in "\"'`":
            q = c
            out.append(" ")
        elif c in "([{":
            out.append(c if depth == 0 else " ")
            depth += 1
        elif c in ")]}":
            depth -= 1
            out.append(c if depth == 0 else " ")
        else:
            out.append(c if depth == 0 else " ")
        j += 1
    return "".join(out)


def can_return_nothing(src):
    """Names of functions in this script whose own body has `return null` or a bare `return;`."""
    names = set()
    for fm in re.finditer(r"function\s+(\w+)\s*\([^)]*\)\s*\{", src):
        end = match_paren(src, fm.end() - 1)
        body = re.sub(r"function\s*\w*\s*\([^)]*\)\s*\{.*", "", src[fm.end():end], flags=re.S)
        if re.search(r"return null\b|return;", body):
            names.add(fm.group(1))
    return names


def scan_source(src, where="", line_offset=0):
    src = COMMENT.sub(lambda k: " " * len(k.group(0)), src)
    nothing = can_return_nothing(src)
    hits = []
    for m in CALL.finditer(src):
        end = match_paren(src, m.end() - 1)
        if end < 0:
            continue
        for a in split_top(src[m.end():end]):
            t = top_level(a)
            name = re.match(r"\s*(\w+)\s*\(", a)
            if (re.search(r"[:?]\s*(null|undefined)\b", t) or "&&" in t or re.fullmatch(r"\s*(null|undefined)\s*", a)
                    or (name and name.group(1) in nothing)):
                line = line_offset + src[:m.start()].count("\n") + 1
                hits.append("%s:%d %s(%s)" % (where, line, m.group(1), " ".join(a.split())[:80]))
    return hits


def scan(root=SITE):
    hits = []
    for p in sorted(root.rglob("*")):
        if p.suffix == ".js":
            hits += scan_source(p.read_text(), str(p.relative_to(root)))
        elif p.suffix == ".html":
            text = p.read_text()
            for m in re.finditer(r"<script\b[^>]*>(.*?)</script>", text, re.S):
                hits += scan_source(m.group(1), str(p.relative_to(root)), text[:m.start(1)].count("\n"))
    return hits


class NoNullPrinted(unittest.TestCase):
    def test_no_page_hands_an_empty_part_to_append(self):
        self.assertEqual(scan(), [])

    def test_the_round_2_fault_is_found(self):
        src = ('function reasonList(t, rows) {\n  if (!rows.length) return null;\n  return el("ul");\n}\n'
               'box.append(reasonList("Why it is blocked", d.block_reasons));\n')
        self.assertEqual(len(scan_source(src, "haggle.js")), 1)

    def test_other_empty_parts_are_found(self):
        for src in ('out.replaceChildren(el("p"), s.flag ? el("div") : null);',
                    'box.append(d.ok ? null : el("p"));',
                    'box.append(d.note && el("p", {}, d.note));',
                    'box.append(null);',
                    'list.prepend(x ? y : undefined);'):
            with self.subTest(src=src):
                self.assertEqual(len(scan_source(src)), 1, src)

    def test_safe_forms_pass(self):
        for src in ('box.append(el("p", {}, d.flag ? el("b") : null));',   # el() skips empty parts
                    'DK.fill(out, s.flag ? el("div") : null);',
                    'add(box, reasonList("x", rows));',
                    'box.append(el("p", {}, "a: b"), " ", msg);',
                    '// box.append(null) would print null\nbox.append(el("p"));',
                    'box.append(el("a", { onclick: (ev) => { if (a && b) go(); } }, "Go"));'):
            with self.subTest(src=src):
                self.assertEqual(scan_source(src), [], src)


if __name__ == "__main__":
    unittest.main()
