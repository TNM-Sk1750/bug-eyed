"""Which AI explains the sessions. Picked in Settings:

  claude  - Claude Code CLI, signed in with a Claude plan
  local   - a model on this PC, run by a private Ollama that only lives while a report is written
  chatgpt - Codex CLI, signed in with a ChatGPT account
  gemini  - Antigravity CLI (agy), signed in with a Google account
  api     - any OpenAI-compatible address (LM Studio, or an online service with a key)

Anything that runs on this PC's graphics card never runs while a game is open.
The evidence contains text written by games, so every CLI is run without write access or tools.
"""
import base64
import json
import os
import re
import shutil
import socket
import string
import subprocess
import threading
import time
import urllib.error
import urllib.request
import uuid
from urllib.parse import urlparse

from .util import CONFIG, SETTINGS_DIR, load_config, load_json, save_json

CREATE_NO_WINDOW = 0x08000000
CREATE_NEW_CONSOLE = 0x00000010
WORK = os.path.join(SETTINGS_DIR, "ai_work")
KEY_FILE = os.path.join(SETTINGS_DIR, "ai_key.json")
TOKEN_FILE = os.path.join(SETTINGS_DIR, "claude_signin.json")  # Claude's long-lasting sign-in, encrypted
GAME_RUNNING = "a game is running"
LOCAL_TIMEOUT = 1200
FITS_MB = 11000  # what fits on a 16 GB graphics card next to Windows
MAX_LOCAL_CHARS = 42000  # evidence size a local model can take in one go

PROVIDERS = ("claude", "local", "chatgpt", "gemini", "api")
PRESETS = [
    {"name": "LM Studio (on this PC)", "url": "http://127.0.0.1:1234/v1"},
    {"name": "OpenAI", "url": "https://api.openai.com/v1"},
    {"name": "Google Gemini API", "url": "https://generativelanguage.googleapis.com/v1beta/openai"},
    {"name": "OpenRouter", "url": "https://openrouter.ai/api/v1"},
]


class Stopped(Exception):
    """Cancelled because a game started."""


# ---------------------------------------------------------------- is a game running?
_game_check = lambda: False  # noqa: E731


def set_game_check(fn):
    global _game_check
    _game_check = fn


def game_running():
    try:
        return bool(_game_check())
    except Exception:
        return False


# ---------------------------------------------------------------- choice / settings
def choice(cfg=None):
    cfg = cfg or load_config()
    p = cfg.get("ai_provider", "claude")
    return p if p in PROVIDERS else "claude"


def model_for(provider, cfg=None):
    cfg = cfg or load_config()
    m = (cfg.get("ai_models") or {}).get(provider, "")
    if not m and provider == "local":
        m = recommended_local()
    return m


def is_local_url(url):
    return (urlparse(url or "").hostname or "").lower() in ("127.0.0.1", "localhost", "::1")


def uses_this_pc(cfg=None):
    cfg = cfg or load_config()
    p = choice(cfg)
    return p == "local" or (p == "api" and is_local_url(cfg.get("ai_base_url")))


def name(cfg=None):
    """Short name shown in the app, e.g. 'Claude' or 'your local AI'."""
    cfg = cfg or load_config()
    p = choice(cfg)
    return {"claude": "Claude", "local": "Local AI", "chatgpt": "ChatGPT", "gemini": "Gemini",
            "api": "LM Studio" if ":1234" in (cfg.get("ai_base_url") or "") else "Your AI service"}[p]


def full_name(cfg=None):
    cfg = cfg or load_config()
    m = model_for(choice(cfg), cfg)
    return "%s: %s" % (name(cfg), m) if m else name(cfg)


def save_choice(provider, model=None, base_url=None, key=None, clear_key=False):
    if provider not in PROVIDERS:
        raise ValueError("unknown AI")
    raw = load_json(CONFIG, {})
    if not isinstance(raw, dict):
        raw = {}
    if model is not None:
        model = str(model).strip()
        if len(model) > 200 or not re.fullmatch(r"[\w.:/@+\- ]*", model):
            raise ValueError("that model name has characters that aren't allowed")
        if provider == "local" and model and model not in [m["name"] for m in local_models()]:
            raise ValueError("that model isn't on this PC")
        models = dict(raw.get("ai_models") or {})
        models[provider] = model
        raw["ai_models"] = {k: v for k, v in models.items() if v}
    if provider == "api":
        url = (base_url if base_url is not None else raw.get("ai_base_url", "")).strip().rstrip("/")
        u = urlparse(url)
        if u.scheme not in ("http", "https") or not u.hostname or u.username or u.query or u.fragment:
            raise ValueError("the address must look like https://example.com/v1")
        if u.scheme == "http" and not is_local_url(url):
            raise ValueError("online addresses must start with https:// so your key and reports are encrypted")
        if not raw.get("ai_models", {}).get("api"):
            raise ValueError("type the model name the service should use")
        raw["ai_base_url"] = url
        if clear_key:
            _delete_key()
        elif key:
            _save_key(url, key.strip())
    raw["ai_provider"] = provider
    if provider == "claude":
        raw.pop("ai_provider")  # the default
    save_json(CONFIG, raw)


# --- key: encrypted by Windows for this user's account, and tied to the address it was typed for
def _encrypt(text):
    import win32crypt
    return base64.b64encode(win32crypt.CryptProtectData(text.encode("utf-8"), "Bug-Eyed", None, None, None, 1)).decode("ascii")


def _decrypt(blob):
    import win32crypt
    return win32crypt.CryptUnprotectData(base64.b64decode(blob), None, None, None, 1)[1].decode("utf-8")


def save_claude_token(text):
    """The code `claude setup-token` shows, pasted by the user. Copying from the window can add line breaks."""
    tok = re.sub(r"\s+", "", text or "")
    if not re.fullmatch(r"sk-ant-oat\d\d-[\w\-]{40,400}", tok):
        raise ValueError("that doesn't look like the whole code. It starts with sk-ant-oat and is about 100 characters long")
    save_json(TOKEN_FILE, {"saved": time.time(), "token": _encrypt(tok)})


def forget_claude_token():
    try:
        os.remove(TOKEN_FILE)
    except OSError:
        pass


def _claude_env():
    """Windows' settings minus anything that would send Claude to another account or address."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("ANTHROPIC_", "CLAUDE_CODE_", "CLAUDECODE"))}
    tok = load_json(TOKEN_FILE, {}).get("token")
    if tok:
        env["CLAUDE_CODE_OAUTH_TOKEN"] = _decrypt(tok)
    return env


def _save_key(url, key):
    save_json(KEY_FILE, {"url": url, "key": _encrypt(key)})


def _delete_key():
    try:
        os.remove(KEY_FILE)
    except OSError:
        pass


def has_key(url):
    d = load_json(KEY_FILE, {})
    return bool(d.get("key")) and d.get("url") == url


def _load_key(url):
    if not has_key(url):
        return None
    return _decrypt(load_json(KEY_FILE, {})["key"])


# ---------------------------------------------------------------- local models (read from disk)
def _models_dir():
    # real path: Ollama can't follow a folder link (.ollama\models can be one)
    return os.path.realpath(os.environ.get("OLLAMA_MODELS") or os.path.expandvars(r"%USERPROFILE%\.ollama\models"))


def find_ollama():
    # an Ollama kept in the same folder tree as the models comes first, so another version never converts those files
    d = os.path.dirname(_models_dir())
    while d != os.path.dirname(d):
        own = os.path.join(d, "bin", "ollama", "ollama.exe")
        if os.path.exists(own):
            return own
        d = os.path.dirname(d)
    p = _which("ollama")
    c = os.path.expandvars(r"%LOCALAPPDATA%\Programs\Ollama\ollama.exe")
    return p or (c if os.path.exists(c) else None)


def local_models():
    """Installed models, without starting anything."""
    base = os.path.join(_models_dir(), "manifests")
    out = []
    for dp, _, files in os.walk(base):
        for f in files:
            parts = os.path.relpath(os.path.join(dp, f), base).split(os.sep)
            if len(parts) < 3:
                continue
            man = load_json(os.path.join(dp, f), {})
            mb = sum(l.get("size", 0) for l in man.get("layers", [])) / 1e6
            host, path, tag = parts[0], parts[1:-1], parts[-1]
            if host == "registry.ollama.ai":
                path = path[1:] if path[0] == "library" else path
            else:
                path = [host] + path
            nm = "/".join(path) + ":" + tag
            if "embed" in nm.lower() or mb < 300:
                continue  # search helpers, can't write text
            out.append({"name": nm, "gb": round(mb / 1000, 1), "fits": mb <= FITS_MB})
    out.sort(key=lambda m: (not m["fits"], m["name"].lower()))
    return out


def recommended_local():
    ms = local_models()
    skip = tuple(x.lower() for x in load_config().get("local_ai_skip") or [])
    ms = [m for m in ms if not (skip and m["name"].lower().startswith(skip))]
    plain = [m for m in ms if m["fits"] and not re.search(r"vision|vl|code", m["name"], re.I)]
    pick = sorted(plain or [m for m in ms if m["fits"]] or ms, key=lambda m: -m["gb"])
    return pick[0]["name"] if pick else ""


# ---------------------------------------------------------------- running command-line AIs
def _kill_tree(p):
    subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True, creationflags=CREATE_NO_WINDOW)


def _run_cli(cmd, text, timeout, env=None):
    """(exit code, stdout, stderr). Text goes in on stdin, never on the command line."""
    os.makedirs(WORK, exist_ok=True)
    p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                         cwd=WORK, creationflags=CREATE_NO_WINDOW, env=env)
    try:
        out, err = p.communicate((text or "").encode("utf-8"), timeout=timeout)
    except subprocess.TimeoutExpired:
        _kill_tree(p)
        try:
            p.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            pass
        raise TimeoutError("no answer after %d seconds" % timeout)
    return p.returncode, out.decode("utf-8", "replace").strip(), err.decode("utf-8", "replace").strip()


def _which(name):
    """Like shutil.which, but also sees tools installed after Bug-Eyed started."""
    import winreg
    p = shutil.which(name)
    if p:
        return p
    dirs = [os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links")]
    for hive, key in ((winreg.HKEY_CURRENT_USER, "Environment"),
                      (winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
        try:
            with winreg.OpenKey(hive, key) as k:
                dirs.append(os.path.expandvars(winreg.QueryValueEx(k, "Path")[0]))
        except OSError:
            pass
    return shutil.which(name, path=os.pathsep.join(dirs))


def find_claude():
    p = _which("claude")
    if p:
        return p
    for c in (os.path.expandvars(r"%USERPROFILE%\.local\bin\claude.exe"),
              os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links\claude.exe")):
        if os.path.exists(c):
            return c
    return None


def find_codex():
    c = os.path.expandvars(r"%APPDATA%\npm\codex.cmd")
    return _which("codex.cmd") or _which("codex.exe") or (c if os.path.exists(c) else None)


def find_agy():
    c = os.path.expandvars(r"%LOCALAPPDATA%\Microsoft\WinGet\Links\agy.exe")
    return _which("agy") or (c if os.path.exists(c) else None)


def _ask_claude(prompt, model, cfg):
    exe = find_claude()
    if not exe:
        raise RuntimeError("Claude isn't installed on this PC")
    cmd = [exe, "-p", "--tools", "", "--strict-mcp-config", "--no-session-persistence"]
    if model:
        cmd += ["--model", model]
    code, out, err = _run_cli(cmd, prompt, cfg.get("claude_timeout_seconds", 420), _claude_env())
    if code or not out:
        raise RuntimeError("\n".join(x for x in (out, err) if x)[:500] or "no answer")
    return out


def _ask_chatgpt(prompt, model, cfg):
    exe = find_codex()
    if not exe:
        raise RuntimeError("the ChatGPT tool (Codex) isn't installed on this PC")
    os.makedirs(WORK, exist_ok=True)
    outfile = os.path.join(WORK, "answer_%s.txt" % uuid.uuid4().hex)
    cmd = [exe, "exec", "-s", "read-only", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config",
           "--color", "never", "-o", outfile]
    if model:
        cmd += ["-m", model]
    try:
        code, out, err = _run_cli(cmd + ["-"], prompt, cfg.get("claude_timeout_seconds", 420))
        try:
            with open(outfile, encoding="utf-8", errors="replace") as f:
                ans = f.read().strip()
        except OSError:
            ans = ""
    finally:
        if os.path.exists(outfile):
            os.remove(outfile)
    if code or not ans:
        raise RuntimeError((err or out or "no answer")[-500:])
    return ans


def gemini_models():
    exe = find_agy()
    if not exe:
        return []
    code, out, _ = _run_cli([exe, "models"], "", 45)
    return re.findall(r"\bgemini-[\w.\-]+", out) if code == 0 else []


def _ask_gemini(prompt, model, cfg):
    exe = find_agy()
    if not exe:
        raise RuntimeError("the Gemini tool (Antigravity) isn't installed on this PC")
    os.makedirs(WORK, exist_ok=True)
    tag = uuid.uuid4().hex
    pfile, sfile = os.path.join(WORK, "prompt_%s.md" % tag), os.path.join(WORK, "settings_%s.json" % tag)
    with open(pfile, "w", encoding="utf-8") as f:
        f.write(prompt)
    # agy can write files anywhere unless every drive is denied; it may only read the prompt file
    drives = ["%s:\\" % d for d in string.ascii_uppercase if os.path.exists("%s:\\" % d)]
    save_json(sfile, {"permissions": {"allow": ["read_file(%s)" % pfile],
                                      "deny": ["write_file(%s)" % d for d in drives]}})
    timeout = cfg.get("claude_timeout_seconds", 420)
    cmd = [exe, "-p", "Your full task is in the file %s. Read it completely, then reply with the answer it asks "
                      "for, as plain text. Do not create or change any files." % pfile,
           "--output-format", "json", "--print-timeout", "%ds" % timeout, "--settings", sfile]
    if model:
        cmd += ["--model", model]
    try:
        code, out, err = _run_cli(cmd, "", timeout + 30)
    finally:
        for p in (pfile, sfile):
            if os.path.exists(p):
                os.remove(p)
    ans = ""
    for line in reversed(out.splitlines()):
        try:
            d = json.loads(line)
        except ValueError:
            continue
        if isinstance(d, dict) and "response" in d:
            ans = (d.get("response") or "").strip()
            break
    if not ans:
        raise RuntimeError((err or out or "no answer (exit %s)" % code)[-500:])
    return ans


# ---------------------------------------------------------------- HTTP AIs
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):  # never carry the key to another address
        return None


_opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect)


def _post_json(url, body, timeout, headers=None, stop_for_game=False, on_stop=None):
    """POST in a helper thread so a starting game can interrupt it."""
    box = {}

    def go():
        try:
            req = urllib.request.Request(url, json.dumps(body).encode("utf-8"),
                                         {"Content-Type": "application/json", "User-Agent": "BugEyed", **(headers or {})})
            with _opener.open(req, timeout=timeout) as r:
                box["r"] = json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            box["e"] = RuntimeError("the AI answered with error %s: %s" % (e.code, e.read()[:300].decode("utf-8", "replace")))
        except Exception as e:
            box["e"] = RuntimeError("couldn't reach the AI: %s" % e)
    t = threading.Thread(target=go, daemon=True)
    t.start()
    end = time.time() + timeout
    while t.is_alive():
        t.join(1)
        if stop_for_game and game_running():
            if on_stop:
                on_stop()
            raise Stopped(GAME_RUNNING)
        if time.time() > end:
            if on_stop:
                on_stop()
            raise TimeoutError("no answer after %d seconds" % timeout)
    if "e" in box:
        raise box["e"]
    return box["r"]


def _ask_api(prompt, model, cfg):
    base = cfg.get("ai_base_url") or ""
    if not base or not model:
        raise RuntimeError("the address or model name is missing in Settings")
    local = is_local_url(base)
    key = _load_key(base)
    body = {"model": model, "messages": [{"role": "user", "content": prompt}]}
    r = _post_json(base + "/chat/completions", body, LOCAL_TIMEOUT if local else cfg.get("claude_timeout_seconds", 420),
                   {"Authorization": "Bearer " + key} if key else None, stop_for_game=local)
    try:
        return _strip_thinking(r["choices"][0]["message"]["content"] or "")
    except (KeyError, IndexError, TypeError):
        raise RuntimeError("the AI sent back something unexpected")


def _strip_thinking(t):
    return re.sub(r"(?s)^\s*<think>.*?</think>", "", t).strip()


# Small models fill gaps with plausible inventions; these rules are for them only.
LOCAL_RULES = """

---- FINAL RULES (more important than anything above) ----
- Talk to the player as "you". Use the headings **What happened**, **Most likely cause**, **Other things worth noticing**,
  **What you can try**, **What only the developers can fix**, with short bullet points and real numbers under each.
- Quote exact file names, error texts, counts and times from the evidence. If the evidence doesn't say, write "not known".
- A file like amdxc64.dll or nvwgf2umx.dll belongs to the graphics driver, not to the game.
- Never say that the player did, tried or saw something unless it is in the player's own notes.
- "What was already tried" may only list drivers and graphics modes named in crash_history. Otherwise write "not known".
- A driver version the same crash already happened on is ruled out. Never suggest going back to it.
- Never suggest deleting, moving or editing any files, folders, saves, settings or the registry.
- If nothing crashed, say so first, then name the specific things that failed and how many times.
- Reply with both parts and their exact marker lines: === DIAGNOSIS === and === BUG REPORT ===
"""


class PrivateOllama:
    """Our own Ollama on its own port, for the length of one report. Windows ends it (and the model
    runner it starts) together with Bug-Eyed, so nothing is ever left holding video memory."""

    def __enter__(self):
        import win32api
        import win32con
        import win32job
        exe = find_ollama()
        if not exe:
            raise RuntimeError("Ollama isn't installed on this PC")
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        self.url = "http://127.0.0.1:%d" % port
        env = dict(os.environ, OLLAMA_MODELS=_models_dir(), OLLAMA_HOST="127.0.0.1:%d" % port, OLLAMA_NOPRUNE="1",  # never delete model files
                   OLLAMA_NUM_PARALLEL="1", OLLAMA_MAX_LOADED_MODELS="1", OLLAMA_NO_TRAY="1")
        self.job = win32job.CreateJobObject(None, "")
        info = win32job.QueryInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation)
        info["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(self.job, win32job.JobObjectExtendedLimitInformation, info)
        os.makedirs(WORK, exist_ok=True)
        self.log = open(os.path.join(WORK, "ollama.log"), "wb")
        self.p = subprocess.Popen([exe, "serve"], env=env, cwd=WORK, stdin=subprocess.DEVNULL,
                                  stdout=self.log, stderr=self.log, creationflags=CREATE_NO_WINDOW)
        try:
            h = win32api.OpenProcess(win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE, False, self.p.pid)
            win32job.AssignProcessToJobObject(self.job, h)
            for _ in range(60):
                if self.p.poll() is not None:
                    raise RuntimeError("the local AI couldn't start (details in Settings\\ai_work\\ollama.log)")
                try:
                    with _opener.open(self.url + "/api/version", timeout=2):
                        return self
                except OSError:
                    time.sleep(0.5)
            raise RuntimeError("the local AI took too long to start")
        except BaseException:
            self.stop()
            raise

    def stop(self):
        import win32job
        try:
            win32job.TerminateJobObject(self.job, 1)
        except Exception:
            pass
        try:
            self.p.wait(10)
        except subprocess.TimeoutExpired:
            _kill_tree(self.p)
        if not self.log.closed:
            self.log.close()

    def __exit__(self, *a):
        self.stop()


def _ask_local(prompt, model, cfg):
    if not model:
        raise RuntimeError("no AI model is installed on this PC")
    if game_running():
        raise Stopped(GAME_RUNNING)
    with PrivateOllama() as o:
        show = _post_json(o.url + "/api/show", {"model": model}, 30)
        ctx = min(32768, max(8192, (int(len(prompt) / 2.4) + 9500 + 4095) // 4096 * 4096))
        body = {"model": model, "stream": False, "keep_alive": "1m",
                "messages": [{"role": "system", "content": "You are a careful PC game crash analyst. Follow the user's "
                              "format exactly and never state anything the evidence does not show."},
                             {"role": "user", "content": prompt + (LOCAL_RULES if "SESSION EVIDENCE" in prompt else "")}],
                "options": {"num_ctx": ctx, "num_predict": 9000, "temperature": 0.3}}
        if "thinking" in (show.get("capabilities") or []):
            body["think"] = "SESSION EVIDENCE" in prompt  # worth the extra minute for a report, not for the test button
        r = _post_json(o.url + "/api/chat", body, LOCAL_TIMEOUT, stop_for_game=True, on_stop=o.stop)
        return _strip_thinking((r.get("message") or {}).get("content") or "")


_ASK = {"claude": _ask_claude, "local": _ask_local, "chatgpt": _ask_chatgpt, "gemini": _ask_gemini, "api": _ask_api}
_one_local = threading.Lock()


def ask(prompt, cfg=None):
    """(answer, None) or (None, why not). 'why' is GAME_RUNNING if it should be tried again later."""
    cfg = cfg or load_config()
    p = choice(cfg)
    here = uses_this_pc(cfg)
    try:
        if here:
            with _one_local:  # two models at once would not fit on the card
                if game_running():
                    raise Stopped(GAME_RUNNING)
                out = _ASK[p](prompt, model_for(p, cfg), cfg)
        else:
            out = _ASK[p](prompt, model_for(p, cfg), cfg)
        return (out, None) if out else (None, "the answer was empty")
    except Stopped:
        return None, GAME_RUNNING
    except Exception as e:
        return None, "%s: %s" % (name(cfg), e)


# ---------------------------------------------------------------- status for the Settings page
def _claude_status():
    exe = find_claude()
    if not exe:
        return {"state": "missing", "text": "Not installed on this PC"}
    tok = load_json(TOKEN_FILE, {})
    if tok.get("token"):
        left = tok.get("saved", 0) + 365 * 86400
        t = time.localtime(left)
        text = "Long-lasting sign-in, good until about %d %s" % (t.tm_mday, time.strftime("%b %Y", t))
        return {"state": "expiring" if left - time.time() < 14 * 86400 else "ready", "text": text, "long": True}
    code, out, _ = _run_cli([exe, "auth", "status"], "", 30, _claude_env())
    try:
        d = json.loads(out)
    except ValueError:
        d = {}
    if not d.get("loggedIn"):
        return {"state": "signed_out", "text": "Not signed in"}
    text = "Signed in"
    m = re.match(r"(\d{4})-(\d\d)-(\d\d)", d.get("loginExpiresAt") or "")
    if m:
        t = time.strptime("-".join(m.groups()), "%Y-%m-%d")
        text += " - this sign-in runs out on %d %s" % (t.tm_mday, time.strftime("%b %Y", t))
        if time.mktime(t) - time.time() < 5 * 86400:
            return {"state": "expiring", "text": text + ". Sign in again before then."}
    return {"state": "ready", "text": text}


def _chatgpt_status():
    exe = find_codex()
    if not exe:
        return {"state": "missing", "text": "Not installed on this PC"}
    code, out, err = _run_cli([exe, "login", "status"], "", 30)
    ok = code == 0 and "not logged in" not in (out + err).lower()
    return {"state": "ready", "text": "Signed in"} if ok else {"state": "signed_out", "text": "Not signed in"}


def _gemini_status():
    if not find_agy():
        return {"state": "missing", "text": "Not installed on this PC"}
    ms = gemini_models()
    return {"state": "ready", "text": "Signed in", "models": ms} if ms else {"state": "signed_out", "text": "Not signed in"}


def _local_status():
    if not find_ollama():
        return {"state": "missing", "text": "Ollama isn't installed on this PC"}
    ms = local_models()
    if not ms:
        return {"state": "missing", "text": "Ollama is installed but has no models"}
    return {"state": "ready", "text": "Ready - %d models on this PC" % len(ms), "models": ms, "recommended": recommended_local()}


def _api_status():
    cfg = load_config()
    url = cfg.get("ai_base_url") or ""
    if not url:
        return {"state": "signed_out", "text": "Not set up"}
    return {"state": "ready", "text": "Set up for %s%s" % (urlparse(url).hostname, " (key saved)" if has_key(url) else " (no key)")}


_STATUS = {"claude": _claude_status, "local": _local_status, "chatgpt": _chatgpt_status,
           "gemini": _gemini_status, "api": _api_status}


def overview():
    """Everything the Settings page shows. Never includes the key."""
    res = {}

    def one(p):
        try:
            res[p] = _STATUS[p]()
        except Exception as e:
            res[p] = {"state": "problem", "text": "Couldn't check: %s" % e}
    ts = [threading.Thread(target=one, args=(p,), daemon=True) for p in PROVIDERS]
    for t in ts:
        t.start()
    for t in ts:
        t.join(50)
    cfg = load_config()
    url = cfg.get("ai_base_url") or ""
    return {"provider": choice(cfg), "models": {p: model_for(p, cfg) for p in PROVIDERS}, "base_url": url,
            "has_key": has_key(url), "presets": PRESETS, "name": name(cfg),
            "status": {p: res.get(p, {"state": "problem", "text": "No answer"}) for p in PROVIDERS}}


# each maker's own package in winget, the app installer built into Windows
PACKAGES = {"claude": "Anthropic.ClaudeCode", "chatgpt": "OpenAI.Codex", "gemini": "Google.AntigravityCLI", "local": "Ollama.Ollama"}


def install(provider):
    """Open a window where winget installs the tool. The player sees it happen and can close it."""
    winget = _which("winget")
    if not winget:
        raise ValueError('Windows\' app installer is missing. Get "App Installer" from the Microsoft Store, then try again.')
    subprocess.Popen(["cmd.exe", "/k", winget, "install", "-e", "--id", PACKAGES[provider], "--source", "winget"],
                     cwd=os.environ.get("USERPROFILE") or None, creationflags=CREATE_NEW_CONSOLE)


def _login_env():
    env = _claude_env()
    env.pop("CLAUDE_CODE_OAUTH_TOKEN", None)
    return env


def sign_in(provider):
    """Open the service's own sign-in (its window and web page). Bug-Eyed never sees the password."""
    cmd = {"claude": lambda: [find_claude(), "auth", "login"], "claude_long": lambda: ["cmd.exe", "/k", find_claude(), "setup-token"], "chatgpt": lambda: [find_codex(), "login"],
           "gemini": lambda: [find_agy()]}.get(provider)
    if not cmd:
        raise ValueError("nothing to sign in to")
    cmd = cmd()
    if not all(cmd):
        raise ValueError("that tool isn't installed on this PC")
    os.makedirs(WORK, exist_ok=True)
    subprocess.Popen(cmd, cwd=WORK, creationflags=CREATE_NEW_CONSOLE,
                     env=_login_env() if provider.startswith("claude") else None)
