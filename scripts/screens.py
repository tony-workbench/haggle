"""Real-browser check of every page at 1440 x 900, for the owner's Mac (run_on_mac.sh).

Starts the local server with fresh data on a free 127.0.0.1 port, then for each page below asks
Chrome twice, in one shared profile (so the session made on the first page is used by the rest):
  1. --dump-dom of the page with ?measure=1: site/assets/app.js waits until the page's requests
     have settled and writes what the browser shows into <pre id="dk-measure">;
  2. --screenshot of the same address.
Each page must: give the page 1440 x 900 px, settle, make no failed request and no script error,
show no error box and no leftover "Loading", show no "undefined", "NaN", "[object Object]" or
"Invalid Date", no CJK character, nothing wider than the window, no cut-off text, no broken
picture, no text under 12 px, its own key parts (and filled where it should have a result), and
give a PNG of exactly 1440 x 900 that is not one flat colour and was written by this run.
Text that is hidden on purpose for screen readers (.sr-only) is left out of the layout checks.
Pages that open a sample result get a second picture, <name>-result.png: the page is opened in a
window tall enough for all of it, the result part's place is read from the page (?focus=<id>), and
the 1440 x 900 slice that starts just above it is kept, so the picture shows the result itself.

Pages whose tables scroll sideways in their own box (Recall Check's evidence and batch tables) are also
opened at phone width (390 px): there each table must be wider than its box and move when the box is
scrolled, and the page itself must stay as wide as the screen.

Headless Chrome can give the page fewer pixels than the window (a Mac has given the page 813 of 900),
so it first finds the window height at which the page gets 900 px. Writes <out>/report.json and a
PNG per page; prints PASS or FAIL per page; exits 1 if a page fails and 2 if the browser cannot run.
Usage: python3 scripts/screens.py [--chrome PATH] [--out DIR]
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import time
import urllib.request
import zlib
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
MAC_CHROME = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"
W, H = 1440, 900
BUDGET_MS = 6000
DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))   # loopback only: never through a proxy

# name, address, parts that must be on the page, parts that must hold at least this many characters,
# and (for sample results) the part to show in a second picture, "<name>-result.png"
ALL_PAGES = [
    ("home", "/", ["ask", "capture", "route"], {"ask": 100}),
    ("haggle", "/haggle/", ["haggle-form", "out"], {"evalbox": 200}),
    ("haggle-over-budget", "/haggle/?sample=1", ["haggle-form"], {"out": 500}, "out"),
    ("haggle-compare-three", "/haggle/?sample=compare", ["haggle-form"], {"out": 300}, "out"),
    ("fineprint", "/fineprint/", ["own"], {"evalbox": 300}),
    ("fineprint-contract", "/fineprint/?sample=page4-demo", ["own"], {"out": 1000, "doc": 500}, "out"),
    ("policybook", "/policybook/", ["lookup-form"], {"cov-body": 500}),
    ("policybook-store", "/policybook/?merchant=harbor-and-pine", ["lookup-form"], {"result": 500, "hist-body": 50}, "result"),
    ("returnby", "/returnby/", ["import-form"], {"evalbox": 100, "sample-buttons": 50}),
    ("returnby-order", "/returnby/?sample=can-i-return", ["import-form"], {"out": 1000}, "out"),
    ("recallcheck", "/recallcheck/", ["typed-form", "samples"], {"evaluation": 200, "snapshot": 100}),
    ("recallcheck-label", "/recallcheck/?sample=missing-number", ["confirm-form"], {"recog": 200, "fields": 100}, "recog"),
    ("recallcheck-photo", "/recallcheck/?sample=child-seat", ["confirm-form", "imgbox"], {"recog": 200}, "imgbox"),
    ("recallcheck-evidence", "/recallcheck/?sample=missing-number", ["confirm-form"], {"conditions": 100}, "conditions"),
    ("recallcheck-batch", "/recallcheck/?batch=sample", ["batch-details"], {"batch-table": 100}, "batch-table"),
    ("dossier", "/dossier/", ["pending", "list"], {}),
    ("household", "/household/", ["mine", "create", "join"], {}),
    ("help", "/help.html", ["del", "support"], {}),
    ("status", "/status.html", [], {"out": 200}),
]
# pages whose tables sit in a box that scrolls sideways: also opened at phone width (PHONE), where the box must
# be a scroll box, the table must be wider than it and really move when it is scrolled, and the page itself must
# stay as wide as the screen
SCROLL_PAGES = {"recallcheck-evidence": "conditions", "recallcheck-batch": "batch-table"}
PHONE = (390, 844)
sys.path.insert(0, str(REPO))
from decisionkit import PRODUCTS   # noqa: E402  only the pages of the tools this repository runs, plus the shared pages


def page_product(address):
    """The tool a page belongs to (its first path part), or None for the shared pages."""
    first = address.split("?")[0].strip("/").split("/")[0]
    return first if first in ("haggle", "fineprint", "policybook", "returnby", "recallcheck") else None


PAGES = [pg for pg in ALL_PAGES if page_product(pg[1]) in (None,) + tuple(PRODUCTS)]


class Stopped(Exception):
    pass


def find_chrome(arg):
    for c in (arg, os.environ.get("CHROME"), MAC_CHROME, shutil.which("google-chrome"), shutil.which("chromium")):
        if c and Path(c).exists():
            return c
    return None


def chrome(binary, profile, args, window_h, timeout=60, width=W):
    cmd = [binary, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--no-default-browser-check",
           "--disable-extensions", "--user-data-dir=%s" % profile, "--window-size=%d,%d" % (width, window_h),
           "--force-device-scale-factor=1", "--enable-logging=stderr", "--v=0"] + args
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Stopped("the browser did not finish within %d s" % timeout) from None


def with_measure(url):
    return url + ("&" if "?" in url else "?") + "measure=1"


def measure(binary, profile, url, window_h, width=W):
    r = chrome(binary, profile, ["--virtual-time-budget=%d" % BUDGET_MS, "--dump-dom", with_measure(url)], window_h, width=width)
    m = re.search(r'<pre id="dk-measure"[^>]*>(.*?)</pre>', r.stdout or "", re.S)
    if r.returncode != 0 or not m:
        raise Stopped("could not read what the browser drew for %s (exit %s): %s"
                      % (url, r.returncode, (r.stderr or "").strip()[-300:]))
    out = json.loads(html.unescape(m.group(1)))
    out["browser_errors"] = sorted({ln.strip()[:200] for ln in (r.stderr or "").splitlines() if "Uncaught" in ln})
    return out


def find_window(binary, profile, url):
    """Window height at which the page gets 900 px, found by asking the page."""
    h = H
    got = None
    for _ in range(4):
        got = measure(binary, profile, url, h)["viewport"]
        if got[0] != W:
            raise Stopped("the page got %d px of width, not %d" % (got[0], W))
        if got[1] == H:
            return h
        h += H - got[1]
    raise Stopped("no window height gives the page %d px (last %s)" % (H, got))


def png_read(path):
    """(width, height, rows of RGB bytes) for an 8-bit RGB or RGBA PNG, no extra libraries."""
    data = Path(path).read_bytes()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("not a PNG")
    pos, idat, ihdr = 8, [], None
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            ihdr = body
        elif kind == b"IDAT":
            idat.append(body)
        pos += 12 + n
    w, h, depth, ctype = struct.unpack(">IIBB", ihdr[:10])
    if depth != 8 or ctype not in (2, 6) or ihdr[12] != 0:
        raise ValueError("PNG depth %d colour type %d is not handled" % (depth, ctype))
    bpp = 3 if ctype == 2 else 4
    raw = zlib.decompress(b"".join(idat))
    stride = w * bpp
    prev = bytearray(stride)
    rows = []
    for y in range(h):
        f = raw[y * (stride + 1)]
        line = bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if f == 1:
                line[x] = (line[x] + a) & 255
            elif f == 2:
                line[x] = (line[x] + b) & 255
            elif f == 3:
                line[x] = (line[x] + ((a + b) >> 1)) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[x] = (line[x] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append(bytes(line) if bpp == 3 else bytes(v for i, v in enumerate(line) if i % 4 != 3))
        prev = line
    return w, h, rows


def png_write(path, w, rows):
    def chunk(kind, body):
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xffffffff)
    raw = b"".join(b"\x00" + r for r in rows)
    Path(path).write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, len(rows), 8, 2, 0, 0, 0))
                           + chunk(b"IDAT", zlib.compress(raw, 6)) + chunk(b"IEND", b""))


def cuts_line(y, bands):
    """True when a picture starting y px down would show only the lower part of a line of text."""
    return any(b[0] < y < b[1] for b in bands)


def clear_start(top, limit, bands, reach=780):
    """The nearest start at or above `top` (and at most `limit`) that does not cut a line of text.
    It looks at most `reach` px higher, so the part the picture is for stays in it; when every start in
    that range cuts a line it keeps `top`, and cuts_line() then reports the cut."""
    want = max(0, min(top, limit))
    y = want
    for _ in range(500):
        hit = [b for b in bands if b[0] < y < b[1]]
        if not hit:
            return y if want - y <= reach else want
        y = max(0, min(b[0] for b in hit) - 2)
    return want


def shoot(binary, profile, url, png, window_h, started, top=0, bands=()):
    """Screenshot, kept to the 1440 x 900 slice of the page that starts `top` px down."""
    r = chrome(binary, profile, ["--virtual-time-budget=%d" % BUDGET_MS, "--screenshot=%s" % png, with_measure(url)], window_h)
    p = Path(png)
    if r.returncode != 0 or not p.is_file():
        raise Stopped("screenshot failed for %s (exit %s): %s" % (url, r.returncode, (r.stderr or "").strip()[-300:]))
    if p.stat().st_mtime < started:
        raise Stopped("%s is older than this run" % p.name)
    w, h, rows = png_read(png)
    cropped = False
    top = clear_start(top, max(0, h - H), bands)
    if w == W and h > H:   # some Chrome builds shoot the whole window; a tall window holds the whole page
        png_write(png, w, rows[top:top + H])
        w, h, rows = png_read(png)
        cropped = True
    colours = set()
    for y in range(0, h, 7):
        row = rows[y]
        for x in range(0, len(row) - 2, 3 * 11):
            colours.add(row[x:x + 3])
            if len(colours) > 64:
                break
    return {"png_size": [w, h], "cropped_from_window": cropped, "top": top, "distinct_colours_sampled": min(len(colours), 65)}


def shoot_result(binary, profile, url, part, png, window_h, m, started):
    """Second picture for a sample result: open the page in a window tall enough for all of it, find where
    the result part sits, and keep the 1440 x 900 slice that starts just above it."""
    tall = min(max(window_h, int(m.get("doc_height") or 0) + (window_h - H) + 40), 12000)
    url = url + ("&" if "?" in url else "?") + "focus=" + part
    fm = measure(binary, profile, url, tall)
    f = fm.get("focus") or {}
    problems = []
    if f.get("missing"):
        problems.append("result picture: #%s not on the page" % part)
    elif not f.get("shown"):
        problems.append("result picture: #%s hidden" % part)
    elif fm.get("doc_height") and f.get("height", 0) <= 0:   # a browser with layout must draw it
        problems.append("result picture: #%s not drawn" % part)
    # start the picture where the page says no line of text is cut (safe_top), else a little above the part
    start = f.get("safe_top")
    if start is None:
        start = max(0, int(f.get("top") or 0) - 24)
    shot = shoot(binary, profile, url, png, tall, started, top=int(start), bands=f.get("bands") or [])
    shot.update(window_height=tall, focus=f)
    if shot["png_size"] != [W, H]:
        problems.append("result picture is %s, not %d x %d" % (shot["png_size"], W, H))
    if shot["distinct_colours_sampled"] < 4:
        problems.append("result picture is blank (%d colours)" % shot["distinct_colours_sampled"])
    if f.get("height", 0) > 0 and not (shot["top"] <= f["top"] < shot["top"] + H):
        problems.append("result picture does not reach #%s (at %s px)" % (part, f["top"]))
    if cuts_line(shot["top"], f.get("bands") or []):
        problems.append("result picture cuts a line of text at its top edge (%s px)" % shot["top"])
    # the page as laid out in the tall window gets the same layout rules as the first picture
    problems += ["in the tall window: " + p for p in layout_problems(fm)]
    return shot, problems


def phone_check(binary, profile, url, part):
    """The page at phone width (390 px): the table box `part` fits, or scrolls sideways inside its box, and nothing else
    makes the page wider than the screen."""
    m = measure(binary, profile, url, PHONE[1], width=PHONE[0])
    vw = (m.get("viewport") or [0])[0]
    problems = []
    boxes = m.get("scroll_boxes") or []
    mine = [b for b in boxes if b.get("id") == part]
    if (m.get("doc_width") or 0) > vw:
        problems.append("at phone width the page is %s px wide in a %s px screen" % (m["doc_width"], vw))
    if m.get("js_errors"):
        problems.append("at phone width: script error: %s" % "; ".join(map(str, m["js_errors"][:3])))
    if not mine:
        problems.append("at phone width: #%s not on the page" % part)
    for b in mine:
        if b.get("overflow_x") not in ("auto", "scroll"):
            problems.append("at phone width: #%s does not scroll (overflow-x %s)" % (part, b.get("overflow_x")))
        elif not b.get("wider_than_box"):
            continue   # laid out to fit the phone: nothing to scroll
        elif not b.get("scrolls"):
            problems.append("at phone width: the table in #%s is %s px in a %s px box but does not move when scrolled"
                            % (part, b.get("content_w"), b.get("box_w")))
    return {"viewport": m.get("viewport"), "doc_width": m.get("doc_width"), "scroll_boxes": boxes}, problems


LAYOUT_RULES = (("wider_than_window", "wider than the window"), ("cut_text", "cut-off text"),
                ("overlap", "text drawn over other text or a box"), ("input_cut", "value does not fit its box"),
                ("squeezed", "text squeezed to a word or two per line"), ("split_tokens", "date or code split across lines"),
                ("outside_panel", "sticks out of its panel"), ("scrolled_on_load", "page scrolled by itself while loading"))


def layout_problems(m):
    """Layout findings from the page's own self-check (?measure=1); each needs a browser that lays out the page."""
    return ["%s: %s" % (label, "; ".join(map(str, m[k][:4]))) for k, label in LAYOUT_RULES if m.get(k)]


def judge(name, m, shot, need, filled):
    problems = []
    if m.get("viewport") != [W, H]:
        problems.append("page got %s, not %d x %d" % (m.get("viewport"), W, H))
    if not m.get("settled"):
        problems.append("requests did not settle")
    bad_requests = [f for f in m.get("failed_requests", [])]
    if bad_requests:
        problems.append("failed requests: " + ", ".join("%s %s" % (f["path"], f["status"]) for f in bad_requests[:5]))
    for k, label in (("js_errors", "script error"), ("browser_errors", "browser reported"), ("alerts", "error box shown"),
                     ("leftover_loading", "still loading"), ("bad_text", "broken text"), ("broken_images", "broken picture")):
        if m.get(k):
            problems.append("%s: %s" % (label, "; ".join(map(str, m[k][:4]))))
    problems += layout_problems(m)
    if m.get("cjk"):
        problems.append("CJK characters shown")
    if (m.get("doc_width") or 0) > W:
        problems.append("page is %s px wide" % m["doc_width"])
    if 0 < (m.get("min_text_px") or 0) < 12:
        problems.append("text at %s px" % m["min_text_px"])
    if (m.get("text_chars") or 0) < 200:
        problems.append("only %s characters of text shown" % m.get("text_chars"))
    ids = m.get("ids", {})
    for i in need:
        if i not in ids:
            problems.append("#%s missing" % i)
        elif ids[i] < 0:
            problems.append("#%s hidden" % i)
    for i, n in filled.items():
        if ids.get(i, -1) < n:
            problems.append("#%s holds %s characters, expected at least %d" % (i, ids.get(i, "no"), n))
    if shot.get("png_size") != [W, H]:
        problems.append("screenshot is %s, not %d x %d" % (shot.get("png_size"), W, H))
    if shot.get("distinct_colours_sampled", 0) < 4:
        problems.append("screenshot is blank (%d colours)" % shot.get("distinct_colours_sampled", 0))
    return problems


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def start_server(home):
    port = free_port()
    env = dict(os.environ, DK_HOME=str(home), PYTHONPATH=str(REPO), PYTHONDONTWRITEBYTECODE="1")
    Path(home).mkdir(parents=True, exist_ok=True)
    log = open(Path(home) / "server.log", "w")
    proc = subprocess.Popen([sys.executable, "-m", "decisionkit", "serve", "--host", "127.0.0.1", "--port", str(port)],
                            cwd=str(REPO), env=env, stdout=log, stderr=subprocess.STDOUT)
    base = "http://127.0.0.1:%d" % port
    for _ in range(100):
        if proc.poll() is not None:
            raise Stopped("the local server stopped at start (see %s)" % log.name)
        try:
            with DIRECT.open(base + "/", timeout=2) as r:
                if r.status == 200:
                    return proc, base
        except OSError:
            time.sleep(0.1)
    proc.terminate()
    raise Stopped("the local server did not answer on %s" % base)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--chrome")
    ap.add_argument("--out", default=str(REPO / ".mac-run" / "screens"))
    ap.add_argument("--only", nargs="*", help="page names to check (default: all)")
    a = ap.parse_args(argv)
    binary = find_chrome(a.chrome)
    out = Path(a.out)
    if out.exists():
        shutil.rmtree(out)   # no picture or report from an earlier run can count
    out.mkdir(parents=True)
    report = {"made_by": "scripts/screens.py", "size": [W, H], "pages": [], "ok": False}
    if not binary:
        print("STOPPED: no Chrome found (set CHROME or --chrome)")
        (out / "report.json").write_text(json.dumps(dict(report, stopped="no Chrome"), indent=1) + "\n")
        return 2
    started = time.time()
    home = Path(tempfile.mkdtemp(prefix="dk-screens-"))
    profile = home / "chrome-profile"
    proc = None
    failed = 0
    try:
        v = subprocess.run([binary, "--version"], capture_output=True, text=True, timeout=30)
        report["chrome"] = (v.stdout or v.stderr).strip()
        proc, base = start_server(home / "data")
        window_h = find_window(binary, profile, base + "/")
        report["window_height_for_900"] = window_h
        print("window %d x %d gives the page %d x %d" % (W, window_h, W, H), flush=True)
        for name, path, need, filled, *focus in PAGES:
            if a.only and name not in a.only:
                continue
            m = measure(binary, profile, base + path, window_h)
            shot = shoot(binary, profile, base + path, str(out / (name + ".png")), window_h, started)
            problems = judge(name, m, shot, need, filled)
            entry = {"page": name, "address": path, "png": name + ".png", "problems": problems, "measure": m, "screenshot": shot}
            if focus:
                rshot, rproblems = shoot_result(binary, profile, base + path, focus[0], str(out / (name + "-result.png")),
                                                window_h, m, started)
                problems += rproblems
                entry.update(result_png=name + "-result.png", result_screenshot=rshot)
            if name in SCROLL_PAGES:
                phone, pproblems = phone_check(binary, profile, base + path, SCROLL_PAGES[name])
                problems += pproblems
                entry["phone"] = phone
            failed += bool(problems)
            m.pop("ids", None)
            report["pages"].append(entry)
            print(("PASS page %s" % name) if not problems else ("FAIL page %s: %s" % (name, "; ".join(problems))), flush=True)
    except Stopped as e:
        print("STOPPED: %s" % e, flush=True)
        report["stopped"] = str(e)
        (out / "report.json").write_text(json.dumps(report, indent=1) + "\n")
        return 2
    finally:
        if proc:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
        shutil.rmtree(home, ignore_errors=True)
    report["ok"] = failed == 0
    report["seconds"] = round(time.time() - started, 1)
    (out / "report.json").write_text(json.dumps(report, indent=1) + "\n")
    print("%d pages checked, %d failed" % (len(report["pages"]), failed), flush=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
