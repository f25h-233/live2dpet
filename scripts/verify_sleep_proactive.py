"""End-to-end verification of the sleep-phase proactive guard.

Drives the running Live2D Pet frontend and asserts the business logic:
while the pet is ASLEEP, a foreground-app switch (app_switch edge) must NOT
produce a "Proactive ChatRequest sent"; after a click-wake it MUST.

Requires a temp config (idle 40s / prob 1.0 / sleep 60-120s /
screenshot_interval_s 5 / proactive_interval_s 3 / wake_speech_enabled off)
so the scenario completes in under a minute. idle must EXCEED
proactive_wake_grace_s (default 10s): a click-wake resets the idle clock,
so with idle <= grace the pet would re-sleep at the exact moment the grace
expires and the post-grace edge could never fire (sleep check runs every
1s, proactive every 3s).

Usage:  python scripts/verify_sleep_proactive.py
Exit:   0 = PASS, 1 = FAIL (each step prints PASS/FAIL)
"""

import ctypes
import sys
import time
import ctypes.wintypes
from pathlib import Path

sys.path.insert(0, ".")  # ensure project root importable when run as script

from shared.config import load_config

FRONTEND_LOG = Path(__file__).resolve().parent.parent / "logs" / "frontend.log"

u32 = ctypes.windll.user32
P_ENUM = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_void_p, ctypes.c_void_p)

VK_MENU, VK_TAB = 0x12, 0x09
MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP = 0x0002, 0x0004


# ── Win32 helpers ────────────────────────────────────────────

def find_pet():
    """Return (hwnd, (cx, cy)) of the visible Live2D Pet window, or None."""
    found = []

    def cb(h, _l):
        buf = ctypes.create_unicode_buffer(256)
        u32.GetWindowTextW(h, buf, 256)
        if buf.value == "Live2D Pet" and u32.IsWindowVisible(h):
            r = ctypes.wintypes.RECT()
            u32.GetWindowRect(h, ctypes.byref(r))
            if r.right - r.left > 50:
                found.append((h, (r.left + r.right) // 2, (r.top + r.bottom) // 2 - 20))
        return True

    u32.EnumWindows(P_ENUM(cb), 0)
    return found[0] if found else None


def click_pet(pet):
    hwnd, cx, cy = pet
    u32.SetCursorPos(cx, cy)
    time.sleep(0.15)
    u32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(0.08)
    u32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def minimize_foreground():
    """Minimize the current foreground window (NOT the pet).

    Alt-Tab is unreliable here: on Win11 it cycles the focused app's own
    tabs first (same window title -> no app_name change), and background
    apps cannot steal focus. Minimizing forces focus onto the next MRU
    window, which is guaranteed to have a different app_name.
    """
    h = u32.GetForegroundWindow()
    buf = ctypes.create_unicode_buffer(256)
    u32.GetWindowTextW(h, buf, 256)
    if buf.value == "Live2D Pet":
        return None  # never minimize the pet itself
    u32.ShowWindow(h, 6)  # SW_MINIMIZE
    time.sleep(0.5)
    return h


# ── Log tailing (append-only file) ───────────────────────────

class LogTail:
    def __init__(self, path):
        self.f = open(path, "r", encoding="utf-8", errors="replace")
        self.f.seek(0, 2)  # start at EOF — only new lines count
        self._pos = self.f.tell()

    def read_new(self):
        self.f.seek(self._pos)
        lines = self.f.readlines()
        self._pos = self.f.tell()
        return lines

    def close(self):
        self.f.close()


def has(lines, pattern):
    return any(pattern in line for line in lines)


def latest_state(lines):
    """'asleep' / 'awake' / 'unknown' from the most recent sleep marker."""
    for line in reversed(lines):
        if "Pet fell asleep" in line:
            return "asleep"
        if "Pet woke up" in line:
            return "awake"
    return "unknown"


def read_timing() -> tuple[float, float]:
    """Read the running app's wake-grace + proactive cadence from config.yaml.

    The old hardcoded 18s wait false-FAILs whenever proactive_interval_s
    differs from the default 3s — the grace expires, but the next proactive
    tick is far away.
    """
    try:
        cfg = load_config()
        return (
            cfg.monitor.proactive_wake_grace_s,
            cfg.monitor.proactive_interval_s,
        )
    except Exception as e:
        print(f"  (could not read config.yaml timing, using defaults: {e})")
        return 10.0, 3.0


# ── Scenario ─────────────────────────────────────────────────

def main(depth=0, grace_s=10.0, interval_s=3.0):
    if depth > 3:
        print("FAIL: scenario retried too many times (pet keeps waking mid-window)")
        return 1
    if depth == 0:
        grace_s, interval_s = read_timing()
        print(f"  timing: wake_grace={grace_s:.0f}s, proactive_interval={interval_s:.0f}s")
    if not FRONTEND_LOG.exists():
        print(f"FAIL: log file not found: {FRONTEND_LOG}\n"
              "Start the app (start_pet.bat) and let it run briefly before "
              "running this verification.")
        return 1
    log = LogTail(FRONTEND_LOG)
    pet = find_pet()
    if pet is None:
        print("FAIL: Live2D Pet window not found — is the app running?")
        return 1

    failures = []

    # 1. Wait until the pet is ASLEEP (cycle: sleep 60-120s, awake ~10s).
    #    Scan the log tail first — the pet may already be mid-sleep.
    size = FRONTEND_LOG.stat().st_size
    with open(FRONTEND_LOG, "r", encoding="utf-8", errors="replace") as f:
        f.seek(max(0, size - 20000))
        initial_tail = f.readlines()
    if latest_state(initial_tail) == "asleep":
        print("PASS: pet already asleep")
    else:
        deadline = time.time() + 150
        while time.time() < deadline:
            if latest_state(log.read_new()) == "asleep":
                print(f"PASS: pet fell asleep @ {time.strftime('%H:%M:%S')}")
                break
            time.sleep(0.5)
        else:
            print("FAIL: pet never fell asleep within 150s")
            log.close()
            return 1

    # 2. Change the foreground app — a pending app_switch edge for the
    #    proactive tick. Minimizing the foreground forces focus to another
    #    MRU window with a different app_name (alt-tab is unreliable: it
    #    cycles the focused app's own tabs, same title).
    def app_name(line):
        return line.split("ScreenContext: app=", 1)[1].split(",", 1)[0]

    minimized = None
    for attempt in range(1, 4):
        minimized = minimize_foreground()
        changed = None
        deadline = time.time() + 20
        seen = []
        while time.time() < deadline:
            for line in log.read_new():
                if "ScreenContext: app=" in line:
                    seen.append(app_name(line))
            if len(seen) >= 2 and seen[-1] != seen[-2]:
                changed = seen[-1][:60]
                break
            time.sleep(0.3)
        if changed:
            print(f"PASS: foreground switched (attempt {attempt}) -> app={changed}")
            break
        print(f"  minimize attempt {attempt}: no app_name change detected")
    else:
        print("FAIL: could not switch the foreground app (3 attempts)")
        log.close()
        return 1

    # 3. THE ASSERTION: while asleep, no proactive may be sent. Ticks run
    #    every interval_s — watch interval_s*4 for blocked ticks. If the pet
    #    naturally wakes mid-window the observation is inconclusive -> retry
    #    the scenario.
    retry = False
    deadline = time.time() + interval_s * 4
    while time.time() < deadline:
        new = log.read_new()
        if has(new, "Proactive ChatRequest sent"):
            failures.append("proactive sent WHILE ASLEEP")
            print(f"FAIL: proactive fired during sleep:\n{''.join(new)}")
            break
        if has(new, "Pet woke up"):
            print("  (pet woke mid-window — inconclusive, retrying scenario)")
            retry = True
            break
        time.sleep(0.3)
    if retry:
        log.close()
        print("RETRY: waiting for the next sleep episode...")
        return main(depth + 1, grace_s, interval_s)  # re-run with the same timing (pet must re-sleep)
    if not failures:
        print(f"PASS: no proactive sent during sleep ({interval_s * 4:.0f}s, several ticks blocked)")

    # 4. Click the pet -> startled wake (visual only; wake speech is off in
    #    the temp config, so no busy window).
    pet = find_pet() or pet
    click_pet(pet)
    deadline = time.time() + 10
    while time.time() < deadline:
        new = log.read_new()
        if has(new, "Pet woke up (startled=True)"):
            print(f"PASS: pet startled awake @ {time.strftime('%H:%M:%S')}")
            break
        time.sleep(0.3)
    else:
        failures.append("pet did not wake on click")
        print("FAIL: no 'Pet woke up (startled=True)' within 10s of the click")

    # 5. Contrast: now awake, the pending edge must NOT fire immediately —
    #    the wake-grace window (proactive_wake_grace_s) holds it so the pet
    #    is visibly awake before it speaks. Assert grace_s-2s of silence
    #    (well inside the grace window), then the fire.
    deadline = time.time() + max(2.0, grace_s - 2.0)
    while time.time() < deadline:
        new = log.read_new()
        if has(new, "Proactive ChatRequest sent"):
            failures.append("proactive fired inside the wake grace window")
            print(f"FAIL: proactive fired within {max(2.0, grace_s - 2.0):.0f}s of waking (grace broken):\n{''.join(new)}")
            break
        time.sleep(0.3)
    else:
        print(f"PASS: no proactive in the first {max(2.0, grace_s - 2.0):.0f}s after wake (grace window holds)")

    # 6. After the grace expires the pending edge must fire on the next tick.
    deadline = time.time() + grace_s + interval_s + 3.0
    while time.time() < deadline:
        new = log.read_new()
        if has(new, "Proactive ChatRequest sent"):
            print(f"PASS: proactive sent after wake+grace @ {time.strftime('%H:%M:%S')}")
            break
        time.sleep(0.3)
    else:
        failures.append("proactive did NOT fire after the wake grace")
        print(f"FAIL: no 'Proactive ChatRequest sent' within {grace_s + interval_s + 3.0:.0f}s after wake")

    log.close()
    if minimized:
        u32.ShowWindow(minimized, 9)  # SW_RESTORE the window we minimized
    if failures:
        print("\nRESULT: FAIL — " + "; ".join(failures))
        return 1
    print("\nRESULT: PASS — sleep-phase proactive guard verified end-to-end")
    return 0


if __name__ == "__main__":
    sys.exit(main())
