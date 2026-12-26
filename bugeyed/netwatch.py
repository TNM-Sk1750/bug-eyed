"""Records the connection once a second while a game runs, so lag spikes can be explained afterwards.

Each second: one tiny ping to the router, one each to two big internet addresses, and how much this
PC is downloading/uploading. A spike that also shows on the router ping is inside the home (router,
Wi-Fi or mesh link, cable); one that only shows on the internet pings is past the router.

Uses Windows' own ping and network counters. No admin rights, and nothing touches the game: which
server the game talks to is not looked at, so trouble on the game's own server doesn't show here.
"""
import csv
import ctypes
import os
import statistics
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from ctypes import wintypes

from .util import now_str

INTERNET = ("1.1.1.1", "8.8.8.8")  # two, so one of them being slow on its own isn't mistaken for lag
TIMEOUT_MS = 1000
LOST = float(TIMEOUT_MS)  # a ping that never came back is stored and drawn as this
FIELDS = ("time", "t", "router_ms", "internet_ms", "down_mbps", "up_mbps")
FILE = "network.csv"

_ip = ctypes.WinDLL("iphlpapi")
_ip.IcmpCreateFile.restype = wintypes.HANDLE
_ip.IcmpCloseHandle.argtypes = [wintypes.HANDLE]
_ip.IcmpSendEcho.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.WORD, ctypes.c_void_p,
                             ctypes.c_void_p, wintypes.DWORD, wintypes.DWORD]


class _Route(ctypes.Structure):  # MIB_IPFORWARDROW
    _fields_ = [(n, wintypes.DWORD) for n in ("dest", "mask", "policy", "next_hop", "if_index", "type", "proto", "age",
                                              "next_as", "metric1", "metric2", "metric3", "metric4", "metric5")]


class _Interface(ctypes.Structure):  # MIB_IFROW
    _fields_ = [("name", ctypes.c_wchar * 256), ("index", wintypes.DWORD), ("type", wintypes.DWORD), ("mtu", wintypes.DWORD),
                ("speed", wintypes.DWORD), ("mac_len", wintypes.DWORD), ("mac", ctypes.c_ubyte * 8), ("admin", wintypes.DWORD),
                ("oper", wintypes.DWORD), ("last_change", wintypes.DWORD), ("in_bytes", wintypes.DWORD), ("in_ucast", wintypes.DWORD),
                ("in_nucast", wintypes.DWORD), ("in_discards", wintypes.DWORD), ("in_errors", wintypes.DWORD),
                ("in_unknown", wintypes.DWORD), ("out_bytes", wintypes.DWORD), ("out_ucast", wintypes.DWORD),
                ("out_nucast", wintypes.DWORD), ("out_discards", wintypes.DWORD), ("out_errors", wintypes.DWORD),
                ("out_queue", wintypes.DWORD), ("descr_len", wintypes.DWORD), ("descr", ctypes.c_ubyte * 256)]


def _addr(text):
    return int.from_bytes(bytes(int(x) for x in text.split(".")), "little")


def ping(addr):
    """Milliseconds, or LOST."""
    h = _ip.IcmpCreateFile()
    try:
        data = b"bug-eyed"
        reply = ctypes.create_string_buffer(256)
        n = _ip.IcmpSendEcho(h, addr, data, len(data), None, reply, len(reply), TIMEOUT_MS)
        _, status, ms = (int.from_bytes(reply.raw[i:i + 4], "little") for i in (0, 4, 8))  # ICMP_ECHO_REPLY
        return float(ms) if n and status == 0 else LOST
    finally:
        _ip.IcmpCloseHandle(h)


def route():
    """(router address or None, network adapter number) that internet traffic uses right now."""
    r = _Route()
    if _ip.GetBestRoute(_addr(INTERNET[0]), 0, ctypes.byref(r)):
        return None, None
    return r.next_hop or None, r.if_index


def traffic(if_index):
    """(bytes received, bytes sent) so far; the counters wrap at 4 GB."""
    row = _Interface(index=if_index or 0)
    return None if not if_index or _ip.GetIfEntry(ctypes.byref(row)) else (row.in_bytes, row.out_bytes)


class NetWatch(threading.Thread):
    def __init__(self, folder):
        super().__init__(daemon=True, name="net-watch")
        self.path = os.path.join(folder, FILE)
        self.rows, self.problem = [], None
        self._stop_now = threading.Event()

    def stop(self):
        self._stop_now.set()
        self.join(5)

    def run(self):
        try:
            self._watch()
        except Exception as e:  # the game session goes on without it
            self.problem = repr(e)

    def _watch(self):
        targets = [_addr(a) for a in INTERNET]
        router, card = route()
        last, last_t, checked = traffic(card), time.monotonic(), time.monotonic()
        with open(self.path, "w", newline="", encoding="utf-8") as f, ThreadPoolExecutor(3) as pool:
            out = csv.DictWriter(f, fieldnames=FIELDS)
            out.writeheader()
            due = time.monotonic()
            while not self._stop_now.is_set():
                if time.monotonic() - checked > 30:  # the PC can switch network, or a VPN can come up
                    checked = time.monotonic()
                    new = route()
                    if new != (router, card):
                        router, card = new
                        last = None
                t = time.time()
                pings = [pool.submit(ping, a) for a in targets]
                home = pool.submit(ping, router) if router else None
                row = {"t": round(t, 1), "router_ms": home.result() if home else None,
                       "internet_ms": min(p.result() for p in pings), "down_mbps": None, "up_mbps": None}
                now, at = traffic(card), time.monotonic()
                if now and last:
                    row["down_mbps"], row["up_mbps"] = (
                        round(((b - a) % 2 ** 32) * 8 / 1e6 / max(at - last_t, 0.1), 2) for a, b in zip(last, now))
                last, last_t = now, at
                self.rows.append(row)
                out.writerow({"time": now_str(t), **row})
                if len(self.rows) % 10 == 0:
                    f.flush()
                due = max(due + 1, time.monotonic())  # after a slow second, don't rush to catch up
                self._stop_now.wait(due - time.monotonic())


# ---------------------------------------------------------------- reading it back
def load(path):
    rows = []
    try:
        with open(path, encoding="utf-8", newline="") as f:
            for r in csv.DictReader(f):
                try:
                    rows.append({k: float(r[k]) if r.get(k) else None for k in FIELDS[1:]})
                except ValueError:
                    pass  # a half-written last line
    except OSError:
        pass
    return [r for r in rows if r["t"] is not None]


def thin(rows, most=600):
    """Fewer points for a chart, keeping the worst value of each stretch so no spike disappears."""
    if len(rows) <= most:
        return rows
    size = len(rows) / most
    out = []
    for i in range(most):
        part = rows[int(i * size):int((i + 1) * size)]
        out.append({"t": part[0]["t"], **{k: max((r[k] for r in part if r[k] is not None), default=None) for k in FIELDS[2:]}})
    return out


def _median(values):
    good = [v for v in values if v is not None and v < LOST]
    return statistics.median(good) if good else None


def judge(rows):
    """What the recording says: numbers, the spikes, and where the trouble was."""
    rows = [r for r in rows if r["internet_ms"] is not None]
    if len(rows) < 120:
        return {"verdict": "too short", "text": "The game wasn't open long enough to judge the connection."}
    usual = _median(r["internet_ms"] for r in rows)
    usual_home = _median(r["router_ms"] for r in rows)
    lost = sum(r["internet_ms"] >= LOST for r in rows)
    if usual is None:
        return {"verdict": "no answer", "text": "No ping came back all session, so this can't judge the connection. "
                                               "A VPN or firewall may be blocking pings, or there was no internet."}
    limit, limit_home = usual + 60, (usual_home or 0) + 40

    def slow_home(r):
        return usual_home is not None and r["router_ms"] is not None and r["router_ms"] > limit_home
    spikes = []
    for i, r in enumerate(rows):
        if r["internet_ms"] <= limit:
            continue
        near = rows[max(0, i - 1):i + 2]
        if spikes and r["t"] - spikes[-1]["end"] <= 3:
            s = spikes[-1]
        else:
            s = {"start": r["t"], "end": r["t"], "worst_ms": 0, "lost": 0, "home": False, "down_mbps": 0, "up_mbps": 0}
            spikes.append(s)
        s["end"] = r["t"]
        s["worst_ms"] = max(s["worst_ms"], r["internet_ms"])
        s["lost"] += r["internet_ms"] >= LOST
        s["home"] = s["home"] or any(slow_home(x) for x in near)
        for k in ("down_mbps", "up_mbps"):
            s[k] = max([s[k]] + [x[k] for x in near if x[k] is not None])
    minutes = max((rows[-1]["t"] - rows[0]["t"]) / 60, 1)
    home = sum(s["home"] for s in spikes)
    out = {"minutes": round(minutes, 1), "usual_ms": usual, "usual_router_ms": usual_home,
           "worst_ms": max(r["internet_ms"] for r in rows), "lost_percent": round(100 * lost / len(rows), 2),
           "spikes": len(spikes), "spikes_at_home": home, "spikes_past_router": len(spikes) - home,
           "worst_spikes": [{"at": now_str(s["start"])[11:19], "seconds": round(s["end"] - s["start"] + 1),
                             "worst_ms": "no answer" if s["worst_ms"] >= LOST else s["worst_ms"], "pings_lost": s["lost"],
                             "where": "home" if s["home"] else "past the router" if usual_home is not None else "unknown",
                             "pc_down_mbps": round(s["down_mbps"], 1), "pc_up_mbps": round(s["up_mbps"], 1)}
                            for s in sorted(sorted(spikes, key=lambda s: -s["worst_ms"] - s["lost"] * LOST)[:25], key=lambda s: s["start"])]}
    if not spikes or (len(spikes) / minutes < 0.1 and lost < 5):
        out["verdict"] = "clean"
        out["text"] = ("Your connection was steady: usually %d ms, %s in %d minutes. If the game still lagged, "
                       "look at the game's server or the game itself." % (
                           usual, "no lag spikes" if not spikes else "%d lag spike%s" % (len(spikes), "" if len(spikes) == 1 else "s"), minutes))
        return out
    many = "%d lag spike%s in %d minutes (usually %d ms)" % (len(spikes), "" if len(spikes) == 1 else "s", minutes, usual)
    if usual_home is None:
        out["verdict"] = "unknown"
        out["text"] = many + ". Your router doesn't answer pings, so this can't tell your home network from your internet provider."
    elif home >= 0.7 * len(spikes):
        out["verdict"] = "home"
        out["text"] = many + (". %s your router slowed down at the same moment, so the trouble is inside your home: the router, "
                              "the Wi-Fi or mesh link, or a cable. It isn't the game or your internet provider." % (
                                  "That time" if len(spikes) == 1 else "Every time" if home == len(spikes) else "In %d of them" % home))
    elif home <= 0.3 * len(spikes):
        out["verdict"] = "provider"
        out["text"] = many + (". Your router kept answering quickly%s, so the trouble is past it: most likely your internet provider, "
                              "or a very busy connection." % ("" if not home else " in %d of them" % (len(spikes) - home)))
    else:
        out["verdict"] = "mixed"
        out["text"] = many + ". %d were inside your home (router, Wi-Fi or mesh link, cable) and %d were past your router." % (home, len(spikes) - home)
    busy = sum(s["down_mbps"] >= 50 or s["up_mbps"] >= 10 for s in spikes)
    out["spikes_while_pc_busy"] = busy
    if busy >= 0.5 * len(spikes):
        out["text"] += " This PC was downloading or uploading a lot during %d of them, which can cause lag by itself." % busy
    return out
