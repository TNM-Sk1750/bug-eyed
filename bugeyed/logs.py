"""Find the game's live log and tail it.

Finding: Bug-Eyed watches folders for files being written (ReadDirectoryChangesW) and
scans the usual places (install folder, AppData, LocalLow, Documents, Saved Games,
Unreal's Saved/Logs). It never opens the game process. Without admin rights Windows
can't say *which process* wrote a file, so candidates are matched by location, name
and timing (written during this session, growing).

Tailing: open -> read new bytes -> close, every second, opened with FILE_SHARE_READ |
WRITE | DELETE (Python's open() does not share DELETE), so the game can always rename,
rotate or delete its log while Bug-Eyed watches it.
"""
import os
import re
import threading

import pywintypes
import win32con
import win32event
import win32file

from .util import APPDATA, LOCALAPPDATA, LOCALLOW, USERPROFILE, compact, documents_dir

LOG_EXT = (".log", ".txt")
BAD_NAME = re.compile(r"(cef|chromium|steam|crashreport|launcher|install|backup|debug_gpu|vulkan|nvidia|amd_|eos|overlay|easyanticheat|battleye|redist|license|readme|eula|credits|third|psocache|shadercache|shader_?compil)", re.I)
GOOD_NAME = re.compile(r"(game|player|output|client|log)", re.I)

SEV_CRIT = re.compile(r"\b(fatal|critical|crash(ed|ing)?|assert(ion)?\s*failed|unhandled exception|access violation|gpu hang|device (removed|hung|lost)|out of (video )?memory)\b", re.I)
SEV_ERR = re.compile(r"(\berror\b|\berr\b|\bexception\b|\[e\]|<error>|\bsevere\b)", re.I)
SEV_WARN = re.compile(r"(\bwarn(ing)?\b|\[w\]|<warn>)", re.I)


def read_shared(path, offset=0, length=None):
    """Read bytes without ever blocking the writer from renaming/deleting the file."""
    h = win32file.CreateFile(path, win32con.GENERIC_READ,
                             win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE | win32con.FILE_SHARE_DELETE,
                             None, win32con.OPEN_EXISTING, 0, None)
    try:
        if offset:
            win32file.SetFilePointer(h, offset, win32con.FILE_BEGIN)
        chunks = []
        remaining = length
        while remaining is None or remaining > 0:
            n = 1 << 20 if remaining is None else min(remaining, 1 << 20)
            _, data = win32file.ReadFile(h, n)
            if not data:
                break
            chunks.append(bytes(data))
            if remaining is not None:
                remaining -= len(data)
        return b"".join(chunks)
    finally:
        h.Close()


def file_head(path, n=256):
    try:
        return read_shared(path, 0, n)
    except pywintypes.error:
        return b""


def classify(line):
    if SEV_CRIT.search(line):
        return "CRITICAL"
    if SEV_ERR.search(line):
        return "ERROR"
    if SEV_WARN.search(line):
        return "WARNING"
    return None


SECRET = re.compile(r"(?i)\b([\w-]*(?:password|passwd|token|secret|api_?key|auth_?code|exchange_?code|session_?id)[\w-]*)"
                    r"(\s*[=:]\s*\(?\"?)([^\s\")&,;]{6,})")


def redact(line):
    """Hide login codes, passwords and tokens that some games write into their logs (e.g. their command line)."""
    return SECRET.sub(lambda m: m.group(1) + m.group(2) + "<hidden>", line)


def is_ours(path):
    """Bug-Eyed's own reports and settings are never a game's log."""
    from .util import ROOT
    p, r = os.path.normcase(os.path.abspath(path)), os.path.normcase(os.path.abspath(ROOT))
    return p == r or p.startswith(r + os.sep)


def candidate_dirs(tokens, install_dir, ue_projects):
    """Folders where this game's logs usually live."""
    dirs = []
    if install_dir:
        dirs.append(install_dir)
    docs = documents_dir()
    bases = [LOCALAPPDATA, APPDATA, docs, os.path.join(docs, "My Games"),
             os.path.join(USERPROFILE, "Saved Games")]
    ctoks = [compact(t) for t in tokens if len(compact(t)) >= 4]
    for b in bases:
        try:
            for e in os.scandir(b):
                if e.is_dir() and _matches(compact(e.name), ctoks):
                    dirs.append(e.path)
        except OSError:
            pass
    # Unity: LocalLow\<Company>\<Game>
    try:
        for comp in os.scandir(LOCALLOW):
            if not comp.is_dir():
                continue
            try:
                for g in os.scandir(comp.path):
                    if g.is_dir() and _matches(compact(g.name), ctoks):
                        dirs.append(g.path)
            except OSError:
                pass
    except OSError:
        pass
    for p in ue_projects:
        dirs.append(os.path.join(LOCALAPPDATA, p, "Saved"))
        if install_dir:
            dirs.append(os.path.join(install_dir, p, "Saved"))
    out = []
    for d in dirs:
        if os.path.isdir(d) and d.lower() not in [o.lower() for o in out]:
            out.append(d)
    return out


def _matches(cname, ctoks):
    return any(t in cname or (len(cname) >= 5 and cname in t) for t in ctoks)


def scan_logs(dirs, since, max_depth=5, max_entries=60000):
    """Return {path: (size, mtime)} for log-like files modified at/after `since`."""
    found = {}
    budget = [max_entries]

    def walk(d, depth):
        if depth > max_depth or budget[0] <= 0:
            return
        try:
            it = list(os.scandir(d))
        except OSError:
            return
        budget[0] -= len(it)
        for e in it:
            try:
                if is_ours(e.path):
                    continue
                if e.is_dir(follow_symlinks=False):
                    n = e.name.lower()
                    if n in ("content", "paks", "shadercache", "derivedddatacache", "binaries", "engine", "data", "streamingassets", "__pycache__"):
                        continue
                    walk(e.path, depth + 1)
                elif e.name.lower().endswith(LOG_EXT):
                    st = e.stat()
                    if st.st_mtime >= since:
                        found[e.path] = (st.st_size, st.st_mtime)
            except OSError:
                pass

    for d in dirs:
        walk(d, 0)
    return found


def score_candidate(path, tokens, grew, install_dir):
    name = os.path.basename(path)
    low = path.lower()
    s = 0
    if grew:
        s += 4
    if re.search(r"[\\/](logs?|saved[\\/]logs)[\\/]", low):
        s += 3
    if any(compact(t) and compact(t) in compact(name) for t in tokens):
        s += 3
    if GOOD_NAME.search(name):
        s += 2
    if BAD_NAME.search(name):
        s -= 6
    if name.lower().endswith(".txt") and "log" not in name.lower():
        s -= 3
    if install_dir and low.startswith(install_dir.lower()):
        s += 1
    return s


class DirWatcher(threading.Thread):
    """Reports files written under a folder tree (log-like extensions only)."""

    def __init__(self, path, callback, stop_event):
        super().__init__(daemon=True)
        self.path, self.cb, self.stop_event = path, callback, stop_event

    def run(self):
        try:
            h = win32file.CreateFile(
                self.path, 0x0001,  # FILE_LIST_DIRECTORY
                win32con.FILE_SHARE_READ | win32con.FILE_SHARE_WRITE | win32con.FILE_SHARE_DELETE,
                None, win32con.OPEN_EXISTING,
                win32con.FILE_FLAG_BACKUP_SEMANTICS | win32con.FILE_FLAG_OVERLAPPED, None)
        except pywintypes.error:
            return
        ov = pywintypes.OVERLAPPED()
        ov.hEvent = win32event.CreateEvent(None, True, False, None)
        buf = win32file.AllocateReadBuffer(64 * 1024)
        flags = win32con.FILE_NOTIFY_CHANGE_FILE_NAME | win32con.FILE_NOTIFY_CHANGE_SIZE | win32con.FILE_NOTIFY_CHANGE_LAST_WRITE
        try:
            while not self.stop_event.is_set():
                win32event.ResetEvent(ov.hEvent)
                win32file.ReadDirectoryChangesW(h, buf, True, flags, ov)
                while not self.stop_event.is_set():
                    rc = win32event.WaitForSingleObject(ov.hEvent, 500)
                    if rc == win32event.WAIT_OBJECT_0:
                        break
                if self.stop_event.is_set():
                    win32file.CancelIo(h)
                    break
                n = win32file.GetOverlappedResult(h, ov, True)
                if n == 0:
                    continue  # buffer overflow: changes lost, scans will catch up
                for _action, fn in win32file.FILE_NOTIFY_INFORMATION(buf, n):
                    if fn.lower().endswith(LOG_EXT):
                        self.cb(os.path.join(self.path, fn))
        except pywintypes.error:
            pass
        finally:
            try:
                h.Close()
            except Exception:
                pass


class Tailer:
    """Open-read-close tailing so the game can always rename/rotate its log."""

    def __init__(self, path, start_at_zero=True):
        self.path = path
        self.pos = 0
        if not start_at_zero:
            try:
                self.pos = os.path.getsize(path)
            except OSError:
                self.pos = 0
        self.partial = ""
        self.rotations = 0

    def read_new(self):
        try:
            size = os.path.getsize(self.path)
        except OSError:
            return []
        if size < self.pos:  # truncated or replaced
            self.pos = 0
            self.partial = ""
            self.rotations += 1
        if size == self.pos:
            return []
        try:
            data = read_shared(self.path, self.pos, size - self.pos)
        except pywintypes.error:
            return []
        self.pos += len(data)
        text = self.partial + data.decode("utf-8", errors="replace")
        lines = text.split("\n")
        self.partial = lines.pop()
        return [l.rstrip("\r") for l in lines]


def find_archived_log(log_path, since):
    """After the game closes: newest log in the archive/backup folder(s) written this session."""
    if not log_path:
        return None, []
    d = os.path.dirname(log_path)
    stem = os.path.splitext(os.path.basename(log_path))[0].lower()
    places = [d]
    try:
        for e in os.scandir(d):
            if e.is_dir() and re.search(r"(backup|archive|old|history|prev)", e.name, re.I):
                places.append(e.path)
    except OSError:
        pass
    best = None
    for p in places:
        try:
            for e in os.scandir(p):
                if not e.is_file() or not e.name.lower().endswith(LOG_EXT) or e.path.lower() == log_path.lower():
                    continue
                n = e.name.lower()
                if p == d and not (n.startswith(stem) and n != stem):
                    continue  # same folder: only "<stem>-backup-..." style siblings
                st = e.stat()
                if st.st_mtime >= since and (best is None or st.st_mtime > best[1]):
                    best = (e.path, st.st_mtime)
        except OSError:
            pass
    return (best[0] if best else None), places
