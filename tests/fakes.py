"""A pretend watcher with a pretend running game, for tests."""
import math
import os
import tempfile
import time
import types

LIVE = os.path.join(tempfile.gettempdir(), "2026-12-11_21-00-00")


class FakeTailer:
    path = r"C:\Users\Player\AppData\Local\FakeGame\Saved\Logs\FakeGame.log"


class FakeSession:
    def __init__(self):
        self.key = "Pretend Game"
        self.dir = LIVE
        self.t0 = time.time() - 14 * 60
        self.done = False
        self.ending = False
        self.cfg = {"sample_seconds": 5}
        self.tailer = FakeTailer()
        self.samples = []
        for i in range(14 * 12):
            t = self.t0 + i * 5
            self.samples.append({"t": t, "game_ram_private_mb": 3500 + i * 9 + 300 * math.sin(i / 9),
                                 "game_vram_mb": 4200 + 800 * math.sin(i / 23) + (i * 4 if i > 80 else 0),
                                 "game_cpu_pct": 18 + 9 * math.sin(i / 5), "game_gpu_pct": 72 + 20 * math.sin(i / 7),
                                 "sys_vram_mb": 6000, "sys_cpu_pct": 35, "sys_ram_avail_mb": 20000})
        self.net = types.SimpleNamespace(rows=[
            {"t": self.t0 + i, "router_ms": 380.0 if i % 190 in (100, 101) else 2.0 + i % 3,
             "internet_ms": 420.0 if i % 190 in (100, 101) else 19.0 + i % 5, "down_mbps": 0.4, "up_mbps": 0.1} for i in range(14 * 60)])
        self.log_lines = [
            "2026-12-11 21:02:11.120 [GAME-LOG][WARNING] [2026.12.11-21.02.11:120][ 12]LogShaderCompilers: Warning: Shader cache miss 3",
            "2026-12-11 21:05:40.501 [GAME-LOG][ERROR] [2026.12.11-21.05.40:501][ 88]LogD3D12RHI: Error: PSO creation slow for material M_Rock_7",
            "2026-12-11 21:09:02.003 [GAME-LOG][WARNING] [2026.12.11-21.09.02:003][140]LogStreaming: Warning: Texture pool is 95% full",
        ]
        self.event_lines = [
            "2026-12-11 21:07:13.900 [EVENTLOG][WARNING] (relevant) System/Display id 4101 @2026-12-11T21:07:13Z: Display driver amdkmdag stopped responding and has successfully recovered.",
        ]


class FakeMonitor:
    def __init__(self, live=True):
        self.sessions = {"Pretend Game": FakeSession()} if live else {}
        self.paused = False
        self.cfg = {}
