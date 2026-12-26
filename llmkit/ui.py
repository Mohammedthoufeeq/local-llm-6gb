"""Tiny terminal UI: colors, arrow-key menus, spinner, tables. Stdlib only (Windows + ANSI)."""
import os
import shutil
import sys
import threading
import time

if os.name == "nt":
    os.system("")  # enables ANSI escape codes in the Windows console
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:  # noqa: BLE001
    pass

try:
    import msvcrt  # Windows
except ImportError:  # pragma: no cover
    msvcrt = None

C = {
    "reset": "\033[0m", "bold": "\033[1m", "inv": "\033[7m",
    "red": "\033[91m", "green": "\033[92m", "yellow": "\033[93m",
    "cyan": "\033[96m", "gray": "\033[90m",
}


def c(text, *styles):
    return "".join(C[s] for s in styles) + str(text) + C["reset"]


def ok(msg):
    print(c("  ✔ ", "green") + msg)


def warn(msg):
    print(c("  ! ", "yellow") + msg)


def err(msg):
    print(c("  ✖ ", "red") + msg)


def info(msg):
    print(c("  › ", "cyan") + msg)


def hint(msg):
    print(c("    " + msg, "gray"))


def title(text):
    w = min(shutil.get_terminal_size((80, 20)).columns, 78)
    print()
    print(c("  " + text, "bold", "cyan"))
    print(c("  " + "─" * (w - 2), "gray"))


def clear():
    os.system("cls" if os.name == "nt" else "clear")


def table(rows, headers):
    widths = [len(h) for h in headers]
    for r in rows:
        for i, cell in enumerate(r):
            widths[i] = max(widths[i], len(str(cell)))
    print("  " + "  ".join(c(h.ljust(widths[i]), "bold") for i, h in enumerate(headers)))
    for r in rows:
        print("  " + "  ".join(str(cell).ljust(widths[i]) for i, cell in enumerate(r)))


def _key():
    """Return 'up','down','enter','esc' or a character."""
    ch = msvcrt.getwch()
    if ch in ("\x00", "\xe0"):
        k = msvcrt.getwch()
        return {"H": "up", "P": "down"}.get(k, "")
    if ch == "\r":
        return "enter"
    if ch == "\x1b":
        return "esc"
    if ch == "\x03":
        raise KeyboardInterrupt
    return ch


def menu(items, prompt=""):
    """Arrow-key menu. items: list of (key, label, hint). Returns key or None (Esc).
    Hotkeys: the first char of each key also selects it directly."""
    if msvcrt is None or not sys.stdin.isatty():
        for i, (_, label, h) in enumerate(items, 1):
            print(f"  {i}) {label}  {h or ''}")
        a = input(f"  {prompt or 'choice'}: ").strip()
        return items[int(a) - 1][0] if a.isdigit() and 0 < int(a) <= len(items) else None
    idx = 0
    if prompt:
        print(c("  " + prompt, "bold"))
    print(c("  ↑/↓ move · Enter select · hotkey · Esc back", "gray"))
    first = True
    while True:
        if not first:
            sys.stdout.write(f"\033[{len(items)}F")
        first = False
        for i, (key, label, h) in enumerate(items):
            hk = c(f"[{key[:1].upper()}]", "gray")
            if i == idx:
                line = c(f" ▶ {label} ", "inv", "cyan") + " " + c(h or "", "cyan")
            else:
                line = f"   {label} " + " " + c(h or "", "gray")
            sys.stdout.write("\033[2K  " + hk + line + "\n")
        sys.stdout.flush()
        k = _key()
        if k == "up":
            idx = (idx - 1) % len(items)
        elif k == "down":
            idx = (idx + 1) % len(items)
        elif k == "enter":
            return items[idx][0]
        elif k == "esc":
            return None
        elif k:
            for i, (key, _, _) in enumerate(items):
                if key[:1].lower() == k.lower():
                    return items[i][0]


def ask(prompt):
    try:
        return input(c(f"  {prompt}: ", "bold")).strip()
    except EOFError:
        return ""


def pause():
    print(c("\n  press any key…", "gray"), end="", flush=True)
    if msvcrt and sys.stdin.isatty():
        msvcrt.getwch()
    else:
        input()
    print()


class Spinner:
    """with Spinner('loading'): ...  - or s.update('text')."""
    FR = "⠋⠙⠹⠸⠼⠴⠦⠧⠇⠏"

    def __init__(self, text):
        self.text = text
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)
        self.t0 = time.time()

    def update(self, text):
        self.text = text

    def _run(self):
        i = 0
        while not self._stop.is_set():
            el = int(time.time() - self.t0)
            sys.stdout.write(f"\r\033[2K  {c(self.FR[i % 10], 'cyan')} {self.text} {c(f'{el}s', 'gray')}")
            sys.stdout.flush()
            i += 1
            time.sleep(0.1)

    def __enter__(self):
        if sys.stdout.isatty():
            self._t.start()
        else:
            print(f"  … {self.text}", flush=True)
        return self

    def __exit__(self, *a):
        self._stop.set()
        if self._t.is_alive():
            self._t.join()
            sys.stdout.write("\r\033[2K")
            sys.stdout.flush()
