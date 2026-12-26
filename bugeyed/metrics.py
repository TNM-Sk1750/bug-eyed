"""CPU / GPU / RAM / VRAM sampling via Windows performance counters (PDH).

Performance counters are read from the kernel / perf providers. Bug-Eyed never opens a
handle to the game process, never reads its memory.
"""
import time
import win32pdh

PDH_FMT = win32pdh.PDH_FMT_DOUBLE


def _expand(path):
    try:
        return win32pdh.ExpandCounterPath(path)
    except Exception:
        return []


class Sampler:
    """Samples system-wide and per-process (by PID set) counters."""

    def __init__(self):
        self.q = None
        self.counters = {}
        self.pids = set()
        self._built_for = None
        self._last_build = 0

    def _add(self, key, path):
        try:
            self.counters.setdefault(key, []).append(win32pdh.AddEnglishCounter(self.q, path))
        except Exception:
            pass

    def _build(self, pids):
        if self.q:
            try:
                win32pdh.CloseQuery(self.q)
            except Exception:
                pass
        self.q = win32pdh.OpenQuery()
        self.counters = {}
        self._add("sys_cpu", r"\Processor Information(_Total)\% Processor Utility")
        self._add("sys_ram_avail_mb", r"\Memory\Available MBytes")
        self._add("sys_commit", r"\Memory\Committed Bytes")
        for p in _expand(r"\GPU Adapter Memory(*)\Dedicated Usage"):
            self._add("sys_vram", p)
        # per-process: Process V2 instances are "name:pid"
        for p in _expand(r"\Process V2(*)\Process ID"):
            inst = p[p.find("(") + 1: p.rfind(")")]
            try:
                pid = int(inst.rsplit(":", 1)[1])
            except (IndexError, ValueError):
                continue
            if pid in pids:
                base = r"\Process V2(%s)" % inst
                self._add("proc_cpu", base + r"\% Processor Time")
                self._add("proc_private", base + r"\Private Bytes")
                self._add("proc_workingset", base + r"\Working Set")
                self._add("proc_handles", base + r"\Handle Count")
        for pid in pids:
            for p in _expand(r"\GPU Process Memory(pid_%d_*)\Dedicated Usage" % pid):
                self._add("proc_vram", p)
            for p in _expand(r"\GPU Engine(pid_%d_*)\Utilization Percentage" % pid):
                self._add("proc_gpu_engines", p)
        self._built_for = frozenset(pids)
        self._last_build = time.time()
        win32pdh.CollectQueryData(self.q)  # prime rate counters

    def sample(self, pids):
        pids = frozenset(pids)
        # GPU engine instances appear after the game creates its device: rebuild periodically
        if pids != self._built_for or time.time() - self._last_build > 60:
            self._build(pids)
            time.sleep(1.0)
        try:
            win32pdh.CollectQueryData(self.q)
        except Exception:
            self._built_for = None
            return None
        vals = {}
        for key, hs in self.counters.items():
            tot = 0.0
            mx = 0.0
            ok = False
            for h in hs:
                try:
                    _, v = win32pdh.GetFormattedCounterValue(h, PDH_FMT)
                    tot += v
                    mx = max(mx, v)
                    ok = True
                except Exception:
                    pass
            if ok:
                vals[key] = mx if key == "proc_gpu_engines" else tot
        cpu_count = _cpu_count()
        out = {
            "t": time.time(),
            "sys_cpu_pct": round(vals.get("sys_cpu", 0), 1),
            "sys_ram_avail_mb": round(vals.get("sys_ram_avail_mb", 0)),
            "sys_vram_mb": round(vals.get("sys_vram", 0) / 2**20),
            "game_cpu_pct": round(vals.get("proc_cpu", 0) / cpu_count, 1),
            "game_ram_private_mb": round(vals.get("proc_private", 0) / 2**20),
            "game_ram_workingset_mb": round(vals.get("proc_workingset", 0) / 2**20),
            "game_vram_mb": round(vals.get("proc_vram", 0) / 2**20),
            "game_gpu_pct": round(vals.get("proc_gpu_engines", 0), 1),
            "game_handles": int(vals.get("proc_handles", 0)),
        }
        return out


_CPUS = None


def _cpu_count():
    global _CPUS
    if _CPUS is None:
        import os
        _CPUS = os.cpu_count() or 1
    return _CPUS


def leak_verdict(samples, key, min_minutes=10.0, min_growth_mb=500, min_growth_pct=15, max_drop_pct=5):
    """Memory climbing all session and never dropping.

    Returns (verdict, explanation). verdict in {"likely leak", "no leak pattern", "too short"}.
    """
    pts = [(s["t"], s[key]) for s in samples if s and s.get(key)]
    if len(pts) < 5:
        return "too short", "not enough samples"
    minutes = (pts[-1][0] - pts[0][0]) / 60
    if minutes < min_minutes:
        return "too short", "session only %.1f min (need %.0f min to judge a leak)" % (minutes, min_minutes)
    # skip the first 10% (loading)
    skip = max(1, len(pts) // 10)
    body = pts[skip:]
    start, end = body[0][1], body[-1][1]
    peak = start
    worst_drop = 0.0
    for _, v in body:
        peak = max(peak, v)
        worst_drop = max(worst_drop, (peak - v) / peak * 100 if peak else 0)
    # least-squares slope MB/min
    n = len(body)
    mt = sum(t for t, _ in body) / n
    mv = sum(v for _, v in body) / n
    num = sum((t - mt) * (v - mv) for t, v in body)
    den = sum((t - mt) ** 2 for t, _ in body) or 1
    slope_per_min = num / den * 60
    growth = end - start
    growth_pct = growth / start * 100 if start else 0
    desc = ("%s went %d -> %d MB over %.0f min (%+.0f%%, %+.1f MB/min); biggest drop from a peak %.1f%%"
            % (key, start, end, minutes, growth_pct, slope_per_min, worst_drop))
    if growth >= min_growth_mb and growth_pct >= min_growth_pct and worst_drop <= max_drop_pct and slope_per_min > 0:
        return "likely leak", desc
    return "no leak pattern", desc
