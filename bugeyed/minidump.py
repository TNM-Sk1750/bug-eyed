"""Read-only parser for Windows minidump (.dmp) files and Unreal CrashContext XML.

Only reads files on disk that the game/crash reporter already wrote. Never touches a
live process.
"""
import os
import re
import struct
import xml.etree.ElementTree as ET

EXCEPTION_NAMES = {
    0xC0000005: "EXCEPTION_ACCESS_VIOLATION",
    0xC0000006: "EXCEPTION_IN_PAGE_ERROR",
    0xC000001D: "EXCEPTION_ILLEGAL_INSTRUCTION",
    0xC0000094: "EXCEPTION_INT_DIVIDE_BY_ZERO",
    0xC00000FD: "EXCEPTION_STACK_OVERFLOW",
    0xC0000409: "STATUS_STACK_BUFFER_OVERRUN (fail-fast)",
    0xC0000374: "STATUS_HEAP_CORRUPTION",
    0x80000003: "EXCEPTION_BREAKPOINT",
    0xE06D7363: "C++ exception (MSVC)",
    0x887A0006: "DXGI_ERROR_DEVICE_HUNG",
    0x887A0005: "DXGI_ERROR_DEVICE_REMOVED",
    0x887A0007: "DXGI_ERROR_DEVICE_RESET",
    0x00004000: "Unreal fatal error (LowLevelFatalError / check)",
    0x00008000: "Unreal GPU crash",
}

STREAM_MODULE_LIST = 4
STREAM_EXCEPTION = 6
STREAM_SYSTEM_INFO = 7


def _read_mdstring(data, rva):
    if rva <= 0 or rva + 4 > len(data):
        return ""
    (length,) = struct.unpack_from("<I", data, rva)
    raw = data[rva + 4: rva + 4 + length]
    return raw.decode("utf-16-le", errors="replace")


def parse_minidump(path):
    """Return dict with exception code/name/address, faulting module+offset, module list."""
    with open(path, "rb") as f:
        data = f.read()
    if data[:4] != b"MDMP":
        return {"error": "not a minidump", "path": path}
    _sig, _ver, nstreams, dir_rva = struct.unpack_from("<IIII", data, 0)
    streams = {}
    for i in range(nstreams):
        stype, size, rva = struct.unpack_from("<III", data, dir_rva + i * 12)
        streams.setdefault(stype, (size, rva))

    out = {"path": path, "modules": []}

    if STREAM_MODULE_LIST in streams:
        _, rva = streams[STREAM_MODULE_LIST]
        (n,) = struct.unpack_from("<I", data, rva)
        off = rva + 4
        for _ in range(n):
            base, size, _cs, _ts, name_rva = struct.unpack_from("<QIIII", data, off)
            # VS_FIXEDFILEINFO starts at off+24: sig, strucver, FileVersionMS, FileVersionLS
            vsig, _sv, fv_ms, fv_ls = struct.unpack_from("<IIII", data, off + 24)
            version = ""
            if vsig == 0xFEEF04BD:
                version = "%d.%d.%d.%d" % (fv_ms >> 16, fv_ms & 0xFFFF, fv_ls >> 16, fv_ls & 0xFFFF)
            name = _read_mdstring(data, name_rva)
            out["modules"].append({"name": name, "base": base, "size": size, "version": version})
            off += 108

    if STREAM_EXCEPTION in streams:
        _, rva = streams[STREAM_EXCEPTION]
        thread_id, _align = struct.unpack_from("<II", data, rva)
        code, flags, _rec, addr, nparams, _ua = struct.unpack_from("<IIQQII", data, rva + 8)
        params = list(struct.unpack_from("<15Q", data, rva + 8 + 32))[:nparams]
        out["thread_id"] = thread_id
        out["exception_code"] = "0x%08X" % code
        out["exception_name"] = EXCEPTION_NAMES.get(code, "unknown exception")
        out["exception_address"] = "0x%016X" % addr
        if code == 0xC0000005 and len(params) >= 2:
            kind = {0: "reading", 1: "writing", 8: "executing (DEP)"}.get(params[0], "accessing")
            out["access_violation"] = "%s address 0x%016X" % (kind, params[1])
        for m in out["modules"]:
            if m["base"] <= addr < m["base"] + m["size"]:
                out["faulting_module"] = os.path.basename(m["name"])
                out["faulting_module_path"] = m["name"]
                out["faulting_module_version"] = m["version"]
                out["faulting_offset"] = "0x%X" % (addr - m["base"])
                break
        else:
            out["faulting_module"] = "(address not inside any loaded module)"

    return out


def interesting_modules(modules):
    """GPU-driver / graphics modules worth naming in a report (with versions)."""
    keys = ("amdxc", "amdxx", "amdvlk", "atiu", "aticfx", "atidxx", "nvwgf", "nvd3d", "nvoglv",
            "igd", "d3d12", "d3d11", "dxgi", "dxcompiler", "vulkan-1", "eac", "easyanticheat", "beclient")
    res = []
    for m in modules:
        b = os.path.basename(m["name"]).lower()
        if any(b.startswith(k) for k in keys):
            res.append({"name": os.path.basename(m["name"]), "version": m["version"]})
    return res


def parse_ue_crash_context(path):
    """Parse Unreal's CrashContext.runtime-xml: error message, callstack, GPU/engine info."""
    try:
        tree = ET.parse(path)
    except ET.ParseError:
        # UE sometimes writes stray characters; fall back to regex
        text = open(path, encoding="utf-8", errors="replace").read()
        tree = None
    fields = {}
    wanted = ["CrashGUID", "CrashType", "ErrorMessage", "GameName", "ExecutableName",
              "EngineVersion", "BuildVersion", "Misc.CPUBrand", "Misc.PrimaryGPUBrand",
              "RHI.RHIName", "RHI.AdapterName", "RHI.UserDriverVersion", "RHI.InternalDriverVersion",
              "RHI.DriverDate", "RHI.FeatureLevel", "Misc.OSVersionMajor", "MemoryStats.TotalPhysical",
              "MemoryStats.AvailablePhysical", "MemoryStats.UsedPhysical", "MemoryStats.PeakUsedPhysical",
              "bIsOOM", "CrashReportClientVersion", "SecondsSinceStart", "IsInDebugger", "PlatformCallbackResult"]
    if tree is not None:
        root = tree.getroot()
        for el in root.iter():
            tag = el.tag
            if tag in wanted and el.text and tag not in fields:
                fields[tag] = el.text.strip()
        callstack = ""
        for tag in ("CallStack", "PCallStack"):
            el = root.find(".//" + tag)
            if el is not None and el.text and el.text.strip():
                callstack = el.text.strip()
                if tag == "CallStack":
                    break
    else:
        for w in wanted:
            m = re.search(r"<%s>([^<]*)</%s>" % (re.escape(w), re.escape(w)), text)
            if m:
                fields[w] = m.group(1).strip()
        m = re.search(r"<CallStack>(.*?)</CallStack>", text, re.S) or re.search(r"<PCallStack>(.*?)</PCallStack>", text, re.S)
        callstack = m.group(1).strip() if m else ""
    lines = [l.strip() for l in callstack.splitlines() if l.strip()]
    fields["callstack_top"] = lines[:25]
    return fields


def analyze_crash_folder(folder):
    """Analyze an Unreal crash folder (UECC-...) or any folder containing .dmp files."""
    res = {"folder": folder, "files": sorted(os.listdir(folder))}
    for name in res["files"]:
        p = os.path.join(folder, name)
        low = name.lower()
        if low.endswith(".dmp"):
            try:
                d = parse_minidump(p)
                res["minidump"] = {k: v for k, v in d.items() if k != "modules"}
                res["graphics_modules"] = interesting_modules(d.get("modules", []))
            except Exception as e:  # corrupt / partial dump
                res["minidump"] = {"error": repr(e), "path": p}
        elif low.endswith(".runtime-xml") or low == "crashcontext.xml":
            try:
                res["crash_context"] = parse_ue_crash_context(p)
            except Exception as e:
                res["crash_context"] = {"error": repr(e)}
        elif low.endswith(".log"):
            try:
                with open(p, encoding="utf-8", errors="replace") as f:
                    tail = f.readlines()[-60:]
                res["log_tail"] = [l.rstrip() for l in tail]
            except OSError:
                pass
    return res


def one_line(c):
    md = c.get("minidump", {})
    cc = c.get("crash_context", {})
    mod = md.get("faulting_module", "?")
    off = md.get("faulting_offset", "")
    ver = md.get("faulting_module_version", "")
    exc = md.get("exception_name") or cc.get("ErrorMessage", "?")
    if md.get("exception_code") in ("0x00004000", "0x00008000") or exc == "unknown exception":
        em = cc.get("ErrorMessage", "")
        if em:
            exc = "%s: %s" % (exc, " ".join(em.split())[:220])
    av = md.get("access_violation", "")
    s = "%s%s in %s%s" % (exc, (" " + av) if av else "", mod, ("+" + off) if off else "")
    if ver:
        s += " (v%s)" % ver
    return s


if __name__ == "__main__":
    import json
    import sys
    for f in sys.argv[1:]:
        r = analyze_crash_folder(f) if os.path.isdir(f) else parse_minidump(f)
        if "modules" in r:
            r["modules"] = len(r["modules"])
        print(json.dumps(r, indent=2, default=str))
        if os.path.isdir(f):
            print("=>", one_line(r))
