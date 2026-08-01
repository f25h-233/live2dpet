"""Live2D Pet — Unified Log Monitor.

Watches log files from all backend processes and displays them in a single
color-coded console view. Press Ctrl+C to exit.

Usage:
    python scripts/log_monitor.py [--log-dir logs]
"""

import argparse
import os
import time
from pathlib import Path
from typing import Optional

# ── ANSI color codes for each process ──
COLORS = {
    "frontend": "\033[36m",  # cyan
    "llm":      "\033[33m",  # yellow
    "gsv":      "\033[35m",  # magenta
    "monitor":  "\033[32m",  # green
}
RESET = "\033[0m"
BOLD = "\033[1m"
DIM = "\033[2m"

# Short display labels — slicing the full name ("frontend" → "FRON",
# "monitor" → "MONI") produced cryptic prefixes.
SHORT_LABELS = {
    "frontend": "FRONT",
    "monitor":  "MON",
}


def _label(process: str) -> str:
    """Return a color-coded, padded label for the process."""
    c = COLORS.get(process, "\033[37m")
    label = SHORT_LABELS.get(process, process)
    return f"{c}[{label.upper():5}]{RESET}"


def _print_header(log_dir: Path, processes: list[str]) -> None:
    """Print the monitor startup banner."""
    print()
    print(f"{BOLD}{'=' * 60}{RESET}")
    print(f"{BOLD}  Live2D Pet — Log Monitor{RESET}")
    print(f"{BOLD}{'=' * 60}{RESET}")
    print(f"  Log directory: {log_dir.resolve()}")
    print(f"  Watching: {', '.join(p.upper() for p in processes)}")
    print(f"{DIM}  Press Ctrl+C to stop{RESET}")
    print(f"{BOLD}{'=' * 60}{RESET}")
    print()


def follow_logs(
    log_dir: str | Path = "logs",
    processes: Optional[list[str]] = None,
) -> None:
    """Watch log files and print new lines as they arrive.

    Args:
        log_dir: Directory containing .log files.
        processes: List of process names to watch.
            Defaults to ["frontend", "llm", "gsv", "monitor"].
    """
    log_dir = Path(log_dir)
    if processes is None:
        processes = ["frontend", "llm", "gsv", "monitor"]

    # Build file tracker — maps process name to {path, pos}
    files: dict[str, dict] = {}
    for name in processes:
        path = log_dir / f"{name}.log"
        # Capture current file size so we start from "now"
        pos = path.stat().st_size if path.exists() else 0
        files[name] = {"path": path, "pos": pos}

    _print_header(log_dir, processes)

    # Print any existing content as "history"
    for name in processes:
        path = files[name]["path"]
        if path.exists():
            # Show last 5 lines of existing content
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    content = f.read()
                if content.strip():
                    lines = [l for l in content.split("\n") if l.strip()]
                    if lines:
                        print(f"  {DIM}── {name.upper()} (last {min(5, len(lines))} lines) ──{RESET}")
                        for line in lines[-5:]:
                            print(f"    {_label(name)} {DIM}{line}{RESET}")
            except OSError:
                pass
    print()

    # ── Main monitoring loop ──
    try:
        while True:
            for name in processes:
                info = files[name]
                path = info["path"]

                if not path.exists():
                    continue

                try:
                    current_size = path.stat().st_size
                except OSError:
                    continue

                # Log rotation: if the file shrank, the old position is past
                # the new end — rewind to 0 and read the rotated file from
                # the top (previously this branch was dead code nested inside
                # the `current_size > pos` check, so rotated content was
                # permanently skipped).
                if current_size < info["pos"]:
                    info["pos"] = 0

                if current_size > info["pos"]:
                    try:
                        with open(path, "r", encoding="utf-8", errors="replace") as f:
                            f.seek(info["pos"])
                            new_data = f.read()
                            info["pos"] = f.tell()
                    except OSError:
                        continue

                    for line in new_data.strip().split("\n"):
                        if line.strip():
                            print(f"{_label(name)} {line}")

            time.sleep(0.25)  # 250ms poll interval

    except KeyboardInterrupt:
        print(f"\n{BOLD}Log monitor stopped.{RESET}")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Live2D Pet unified log monitor",
    )
    parser.add_argument(
        "--log-dir",
        default="logs",
        help="Directory containing log files (default: logs)",
    )
    parser.add_argument(
        "--processes",
        nargs="+",
        default=["frontend", "llm", "gsv", "monitor"],
        help="Process names to watch (default: frontend llm gsv monitor)",
    )
    args = parser.parse_args()

    # Resolve relative to project root (where this script lives)
    script_dir = Path(__file__).resolve().parent
    project_root = script_dir.parent
    log_dir = project_root / args.log_dir

    # Ensure log directory exists
    log_dir.mkdir(parents=True, exist_ok=True)

    follow_logs(log_dir=log_dir, processes=args.processes)


if __name__ == "__main__":
    main()
