"""Fake game for testing Bug-Eyed: UE-style log + rotation, steady memory growth, a crash folder, then a real crash."""
import ctypes, os, shutil, sys, time
base = os.path.join(os.environ["LOCALAPPDATA"], "BugEyedFakeGame", "Saved")
logd = os.path.join(base, "Logs"); os.makedirs(logd, exist_ok=True)
log = os.path.join(logd, "BugEyedFakeGame.log")
if os.path.exists(log):  # UE-style rotation at launch
    os.replace(log, os.path.join(logd, "BugEyedFakeGame-backup-%d.log" % int(time.time())))
secs = int(sys.argv[1]) if len(sys.argv) > 1 else 80
hog = []
with open(log, "w", encoding="utf-8", buffering=1) as f:
    f.write("[2026.12.11-00.00.00:000][  0]LogInit: Display: Starting game\n")
    for i in range(secs):
        hog.append(bytearray(12 * 2**20))  # +12 MB/s, never freed
        f.write("[%d]LogTemp: Display: tick %d\n" % (i, i))
        if i % 10 == 3:
            f.write("[%d]LogShaderCompilers: Warning: Shader cache miss %d\n" % (i, i))
        if i % 25 == 7:
            f.write("[%d]LogD3D12RHI: Error: PSO creation slow for material M_Test_%d\n" % (i, i))
        time.sleep(1)
    f.write("[end]LogWindows: Error: === Critical error: === about to crash\n")
    if len(sys.argv) > 3 and sys.argv[3] == "sc":
        f.write("[end]LogFinal: Error: LAST-LINE-ONLY-IN-ARCHIVE\n")
if len(sys.argv) > 3 and sys.argv[3] == "sc":  # Star Citizen style: live log moved to archive at exit
    os.makedirs(os.path.join(logd, "logbackups"), exist_ok=True)
    os.replace(log, os.path.join(logd, "logbackups", "BugEyedFakeGame Build(1) %d.log" % int(time.time())))
src = sys.argv[2] if len(sys.argv) > 2 else None
if src:
    shutil.copytree(src, os.path.join(base, "Crashes", "UECC-Windows-FAKETEST_0000"), dirs_exist_ok=True)
time.sleep(1)
ctypes.windll.kernel32.SetErrorMode(0x0002 | 0x0001)  # no WER popup on screen
import faulthandler; faulthandler._read_null()  # real access violation, uncaught
