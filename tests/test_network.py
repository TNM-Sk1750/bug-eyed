"""Checks the connection recorder. Needs no real reports:  .venv\\Scripts\\python.exe tests\\test_network.py"""
import os
import sys
import tempfile
import time

os.environ["BUGEYED_DATA"] = tempfile.mkdtemp(prefix="bugeyed_net_")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from bugeyed import netwatch as n  # noqa: E402

bad = []


def check(name, ok, info=""):
    print(("ok    " if ok else "FAIL  ") + name + ("" if ok else "  -> %s" % (info,)))
    if not ok:
        bad.append(name)


def rows(count=1200, router=2.0, net=20.0, **at):
    out = [{"t": 1000.0 + i, "router_ms": router, "internet_ms": net + i % 4, "down_mbps": 0.3, "up_mbps": 0.1} for i in range(count)]
    for i in range(100, count, 100):
        out[i].update(at)
    return out


v = n.judge(rows())
check("steady line is clean", v["verdict"] == "clean" and v["spikes"] == 0, v)
v = n.judge(rows(router_ms=400.0, internet_ms=430.0))
check("router slow at the same moment = home", v["verdict"] == "home" and v["spikes"] == 11, v)
v = n.judge(rows(internet_ms=300.0))
check("router fine = past the router", v["verdict"] == "provider" and v["spikes_at_home"] == 0, v)
v = n.judge(rows(internet_ms=n.LOST))
check("lost pings count as spikes", v["spikes"] == 11 and v["worst_spikes"][0]["worst_ms"] == "no answer", v)
v = n.judge(rows(router_ms=400.0))
check("a slow router answer alone is not lag", v["verdict"] == "clean", v)
v = n.judge(rows(router=None, internet_ms=300.0))
check("no router answer = doesn't guess", v["verdict"] == "unknown", v)
v = n.judge(rows(router=n.LOST, internet_ms=300.0))
check("router that ignores pings = doesn't guess", v["verdict"] == "unknown", v)
v = n.judge(rows(internet_ms=300.0, up_mbps=40.0))
check("a busy PC is mentioned", "This PC was downloading or uploading" in v["text"], v)
check("pings blocked = says so", n.judge(rows(net=n.LOST, count=300))["verdict"] in ("no answer",), "")
check("short session isn't judged", n.judge(rows(60))["verdict"] == "too short")
check("empty is fine", n.judge([])["verdict"] == "too short" and n.thin([]) == [])
r = rows(5000)
r[3333]["internet_ms"] = 777.0
t = n.thin(r)
check("thinning keeps the spike", len(t) == 600 and max(x["internet_ms"] for x in t) == 777.0)
with tempfile.TemporaryDirectory() as d:
    w = n.NetWatch(d)
    w.start()
    time.sleep(6)
    w.stop()
    got = n.load(w.path)
    check("records about once a second", 5 <= len(got) <= 8 and w.problem is None, (len(got), w.problem))
    check("file and memory agree", len(got) == len(w.rows))
    with open(w.path, "a") as f:
        f.write("2026-01-01 00:00:00.000,17")
    check("a half-written line is harmless", len(n.load(w.path)) <= len(got) + 1)
print("ALL PASSED" if not bad else "FAILED: %s" % bad)
sys.exit(bool(bad))
