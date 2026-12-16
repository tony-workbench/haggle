"""Make a Linux folder act like the Mac's disk (APFS) for the cloud dry run only.

Loaded by Python at start-up when tests/mac_dry_run.py puts this folder first on PYTHONPATH.
Under the folder named by $APFS_ROOT (the dry run's temp folder) it copies two APFS habits that a
Linux disk does not have:
1. Names are case- and normalization-insensitive: "A.txt" and "a.txt" are one file, so a
   second create opens the first one, and listdir shows one name.
2. A removed folder's identity (inode) is not handed to the next new folder: os.rmdir moves
   the empty folder into $APFS_ROOT/.apfs-graveyard instead, so its inode stays taken.
Paths given with dir_fd are not folded. SQLite and other C code open files without Python, so
they are not folded either.
"""

import builtins
import io
import itertools
import os
import unicodedata

_ROOT = os.environ.get("APFS_ROOT")


def _key(name):
    return unicodedata.normalize("NFC", name).casefold()


if _ROOT:
    _ROOT = os.path.realpath(_ROOT)
    _real = {n: getattr(os, n) for n in ("open", "stat", "lstat", "mkdir", "rmdir", "remove", "unlink",
                                         "rename", "replace", "listdir", "scandir", "chmod", "utime",
                                         "access")}
    _open = builtins.open
    _count = itertools.count()

    def _fold(path):
        """Map each part of a path under APFS_ROOT onto an existing name that differs only in case."""
        if isinstance(path, int):
            return path
        raw = os.fspath(path)
        if isinstance(raw, bytes):
            return path
        full = os.path.abspath(raw)
        if not (full == _ROOT or full.startswith(_ROOT + os.sep)):
            return path
        cur = _ROOT
        for part in full[len(_ROOT):].split(os.sep):
            if not part:
                continue
            nxt = os.path.join(cur, part)
            try:
                _real["lstat"](nxt)
            except OSError:
                try:
                    k = _key(part)
                    match = next((n for n in _real["listdir"](cur) if _key(n) == k), None)
                except OSError:
                    match = None
                if match is not None:
                    nxt = os.path.join(cur, match)
            cur = nxt
        return cur

    class _Plain:
        """A callable that is not a method when stored on a class (Python 3.9's pathlib
        keeps os.stat and friends as class attributes, which would bind a plain function)."""

        def __init__(self, fn, name):
            self.fn, self.__name__ = fn, name

        def __call__(self, *a, **kw):
            return self.fn(*a, **kw)

    def _wrap1(name):
        real = _real[name]

        def f(path, *a, **kw):
            if kw.get("dir_fd") is None:
                path = _fold(path)
            return real(path, *a, **kw)
        return _Plain(f, name)

    for _n in ("open", "stat", "lstat", "remove", "unlink", "listdir", "scandir", "chmod", "utime", "access"):
        setattr(os, _n, _wrap1(_n))

    def mkdir(path, mode=0o777, *, dir_fd=None):
        if dir_fd is None:
            path = _fold(path)
        return _real["mkdir"](path, mode, dir_fd=dir_fd)
    os.mkdir = _Plain(mkdir, "mkdir")

    def _grave():
        g = os.path.join(_ROOT, ".apfs-graveyard")
        try:
            _real["mkdir"](g)
        except FileExistsError:
            pass
        return os.path.join(g, "%d-%d" % (os.getpid(), next(_count)))

    def rmdir(path, *, dir_fd=None):
        if dir_fd is None:
            p = _fold(path)
            full = os.path.abspath(os.fspath(p))
            if full.startswith(_ROOT + os.sep) and ".apfs-graveyard" not in full:
                if _real["listdir"](full):
                    raise OSError(66, "Directory not empty", full)
                return _real["rename"](full, _grave())
            return _real["rmdir"](p)
        fd = _real["open"](path, os.O_RDONLY, dir_fd=dir_fd)
        try:
            if _real["listdir"](fd):
                raise OSError(66, "Directory not empty", path)
        finally:
            os.close(fd)
        return _real["rename"](path, _grave(), src_dir_fd=dir_fd)
    os.rmdir = _Plain(rmdir, "rmdir")

    def _wrap2(name):
        real = _real[name]

        def f(src, dst, *a, **kw):
            if kw.get("src_dir_fd") is None:
                src = _fold(src)
            if kw.get("dst_dir_fd") is None:
                dst = _fold(dst)
            return real(src, dst, *a, **kw)
        return _Plain(f, name)
    os.rename = _wrap2("rename")
    os.replace = _wrap2("replace")

    def _open_folded(file, *a, **kw):
        if not isinstance(file, int):
            file = _fold(file)
        return _open(file, *a, **kw)
    builtins.open = _Plain(_open_folded, "open")
    io.open = builtins.open
