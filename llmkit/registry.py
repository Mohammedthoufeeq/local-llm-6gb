"""Model registry.

settings.json  your choices + a random API key made on first run (git-ignored)
registry.json  facts read from each .gguf, plus measured speed / quality (git-ignored)

Drop a .gguf into the models folder and it is picked up on the next command: architecture,
dense or MoE, layer count, native context and KV-cache size all come from the file header.
"""
import json
import os
import secrets
import time

from . import gguf

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SETTINGS_PATH = os.path.join(ROOT, "settings.json")
REG_PATH = os.path.join(ROOT, "registry.json")

DEFAULT_SETTINGS = {
    "default_model": "",       # empty = smallest model that fits fully on the GPU
    "default_mode": "chat",
    "vram_reserve_mb": 350,    # left free for the desktop
    "api_key": "",             # generated on first run
    "public_port": 8080,       # what clients use -> context guard
    "model_port": 8079,        # llama-server itself (internal)
    "chat_port": 8970,         # browser chat
    "models_dir": "models",    # relative to the repo, or an absolute path
    "llama_dir": "llama.cpp",  # folder that contains llama-server
    # "wikipedia" needs no key. For the whole web: "searxng" + url, or "brave" + key.
    "search": {"provider": "wikipedia", "url": "", "key": ""},
}


def _read(path):
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except FileNotFoundError:
        return {}
    except ValueError as ex:
        # Do not silently overwrite a file the user edited by hand.
        raise SystemExit(f"{os.path.basename(path)} is not valid JSON ({ex}). Fix it or delete it.") from ex


def _write(path, data):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def resolve_dir(p):
    return p if os.path.isabs(p) else os.path.join(ROOT, p)


def models_dir(reg):
    return resolve_dir(reg["settings"]["models_dir"])


def save(reg):
    _write(SETTINGS_PATH, reg["settings"])
    _write(REG_PATH, reg["models"])


def _pretty(meta):
    name = meta["name"]
    for junk in ("Huihui ", " Abliterated", " It ", " Instruct", " BF16"):
        name = name.replace(junk, " ")
    return " ".join(name.split())[:32]


def load():
    stored = _read(SETTINGS_PATH)
    settings = {**DEFAULT_SETTINGS, **stored}
    if not settings["api_key"]:
        settings["api_key"] = secrets.token_urlsafe(24)
    models = _read(REG_PATH)
    reg = {"settings": settings, "models": models}
    folder = models_dir(reg)
    changed = settings != stored
    present = set()
    for fn in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        low = fn.lower()
        if not low.endswith(".gguf") or "mmproj" in low:
            continue
        if "-of-" in fn and "-00001-of-" not in fn:  # multi-part: register part 1 only
            continue
        present.add(fn)
        path = os.path.join(folder, fn)
        mtime = int(os.stat(path).st_mtime)
        e = models.get(fn)
        if e and e.get("_mtime") == mtime:
            continue
        changed = True
        try:
            meta = gguf.summarize(path)
        except Exception as ex:  # noqa: BLE001 - half-downloaded or corrupt file
            models[fn] = {"broken": str(ex) or type(ex).__name__, "_mtime": mtime}
            continue
        e = {k: v for k, v in (e or {}).items() if k != "broken"}
        e.update(meta=meta, _mtime=mtime)
        e.setdefault("label", _pretty(meta))
        models[fn] = e
    for fn in [f for f in models if f not in present]:
        del models[fn]
        changed = True
    if changed:
        save(reg)
    return reg


def usable(reg):
    """[(filename, entry)] of readable models, smallest first."""
    rows = [(fn, e) for fn, e in reg["models"].items() if "meta" in e and not e.get("broken")]
    return sorted(rows, key=lambda x: x[1]["meta"]["size_gb"])


def find(reg, query=None):
    """Exact file name, or any part of the file name / label ('3b', 'qwen'). None if no match."""
    rows = usable(reg)
    if not query:
        d = reg["settings"]["default_model"]
        if any(fn == d for fn, _ in rows):
            return d
        return rows[0][0] if rows else None
    q = query.lower()
    if q in ("smallest", "fastest"):
        return rows[0][0] if rows else None
    if q in ("largest", "smartest"):
        return rows[-1][0] if rows else None
    for fn, _ in rows:
        if fn.lower() == q:
            return fn
    hits = [fn for fn, e in rows if q in fn.lower() or q in e.get("label", "").lower()]
    return hits[0] if hits else None


def today():
    return time.strftime("%Y-%m-%d")
