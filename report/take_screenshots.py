#!/usr/bin/env python3
"""Take the appendix screenshots (report/SCREENSHOTS.md) from real terminal windows.

Windows only (Windows Terminal, WSL, Pillow, pywin32). For each item it opens a Windows
Terminal window running bash in WSL, in the repository, prints the prompt and the
command, runs the command against the cluster, waits for it to finish and captures the
window. Nothing is drawn or edited: the image is the terminal as it was.

Long read-only outputs are shown in labelled parts ("D1 (2 of 4)"): the command is run once
to measure its output, then each part runs it again piped into `sed -n 'a,bp'`, with the
line ranges chosen so that every part fits in the window. Nothing is cropped.

    python report/take_screenshots.py              # every item, in order
    python report/take_screenshots.py D1 F3-undo   # only these labels

The F2-configmap, F3-status and F3-undo items change the cluster and put it back: the gate
ConfigMap is loosened and then restored, and release-v3 is rolled out and then undone.
"""

from __future__ import annotations

import ctypes
import math
import subprocess
import sys
import tempfile
import time
from ctypes import wintypes
from pathlib import Path

import win32con
import win32gui
import win32ui
from PIL import Image, ImageGrab

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "report" / "screenshots"
COLS, ROWS = 200, 52          # terminal size in cells; fits a 1920x1080 screen at 100 %
PROMPT_ROWS_SPARE = 2         # the closing prompt and a blank line

D1_TRACE = "2a139c2aab7244fc9b147e39f4eecd18"
BAD = "/results/20261128T163935Z-candidate.json"      # release-bad's suite result (C2)
V2 = "/results/20261128T164517Z-candidate.json"       # release-v2's retest result (C2)
ASK_AND_TRACE = (
    "tid=$(NO_CACHE=1 bash scripts/ask.sh 'What is the deadline to withdraw from a course?' "
    "| python3 -c 'import json,sys; r=json.load(sys.stdin); print(r[\"trace_id\"])'); sleep 2; "
    "kubectl exec -n ragops deploy/toolbox -- sh -c \"grep -h $tid /traces/*.jsonl\" | python3 -c "
    "'import json,sys; t=json.loads(sys.stdin.read()); "
    "[print(f\"{k:>16}: {t[k]}\") for k in (\"trace_id\",\"ts\",\"release\",\"collection\","
    "\"embed_model\",\"embed_version\",\"index_generation\",\"cache\",\"pod\")]'"
)

# (label, command, split): split=True measures the output and shows it in parts; a list
# of suffixes gives the parts explicitly.
SHOTS: list[tuple[str, str, bool | list[str]]] = [
    ("A1", "kubectl exec -n ragops deploy/toolbox -- cat "
           "/lake/reports/verification-20261128T155350Z.md", True),
    ("A2", "kubectl get job ingest-batch-a-204216 -n ragops && kubectl logs "
           "job/ingest-batch-a-204216 -n ragops -c ingest | grep -v '^{' | "
           "sed -n '/^# Ingest report/,/^# Verification/p'", False),
    ("B", "kubectl exec -n ragops deploy/toolbox -- sed -n '1,/^## Per question/p' "
          "/results/20261128T154442Z-live.md", True),
    ("C-fail", f"bash scripts/run_job.sh k8s/jobs/gate-job.yaml CANDIDATE={BAD}", False),
    ("C-pass", f"bash scripts/run_job.sh k8s/jobs/gate-job.yaml CANDIDATE={V2}", False),
    ("D1", "kubectl exec -n ragops deploy/toolbox -- sh -c "
           f"\"grep -h {D1_TRACE} /traces/*.jsonl\" | python3 -m json.tool", True),
    # The whole output (380 lines, the context twice) is traces/d2-trace-show.txt; the
    # screenshots show its start (trace header, candidates, order) and its end (the
    # rebuilt prompt's last message, the response and the MATCH line).
    ("D2", f"kubectl exec -n ragops deploy/toolbox -- python -m tools.trace show {D1_TRACE}",
     [" | head -n 46", " | tail -n 46"]),
    ("E-before", "bash scripts/run_job.sh k8s/jobs/coverage-job.yaml "
                 "COVERAGE_ARGS='--golden /results/golden-before-e4.jsonl' "
                 "| sed -n '1,22p;/^COVERAGE/,$p'", False),
    ("E-after", "bash scripts/run_job.sh k8s/jobs/coverage-job.yaml "
                "| sed -n '1,22p;/^COVERAGE/,$p'", False),
    ("F1", "kubectl get all,pvc,configmap,cronjob,job -n ragops", True),
    ("F2-ingest", "kubectl get job ingest-batch-b-205348 -n ragops && kubectl logs "
                  "job/ingest-batch-b-205348 -n ragops -c ingest | grep -v '^{' | "
                  "sed -n '/^# Ingest report/,/^# Verification/p'", False),
    ("F2-eval", "kubectl get job eval -n ragops && kubectl logs job/eval -n ragops "
                "| sed -n '1,/^## Per question/p'", True),
    ("F2-configmap", "kubectl apply -f k8s/demo/gate-thresholds-loose.yaml && "
                     "kubectl get configmap gate-thresholds -n ragops "
                     "-o jsonpath='{.data.gate\\.yaml}' && "
                     f"bash scripts/run_job.sh k8s/jobs/gate-job.yaml CANDIDATE={BAD}; "
                     "kubectl apply -f k8s/04-gate-thresholds.yaml && "
                     f"bash scripts/run_job.sh k8s/jobs/gate-job.yaml CANDIDATE={BAD}", False),
    ("F3-status", "source scripts/runs/lib.sh && kubectl rollout history deployment/api "
                  "-n ragops | tail -4 && use_release api release-v3 "
                  "'release-v3: new embedder, pushed without the gate (screenshot rerun)' && "
                  "kubectl rollout status deployment/api -n ragops --timeout=600s", False),
    ("F3-undo", "kubectl rollout undo deployment/api -n ragops && kubectl rollout status "
                f"deployment/api -n ragops --timeout=600s && {ASK_AND_TRACE}", False),
]

WT_CLASS = "CASCADIA_HOSTING_WINDOW_CLASS"


def wsl_path(path: Path) -> str:
    drive, rest = path.drive.rstrip(":").lower(), path.as_posix().split(":", 1)[1]
    return f"/mnt/{drive}{rest}"


REPO_WSL = wsl_path(REPO)


def run_wsl(command: str) -> str:
    script = f'export PATH="$HOME/.local/bin:$PATH"; cd "{REPO_WSL}" && {command}'
    done = subprocess.run(["wsl.exe", "-e", "bash", "-c", script], capture_output=True,
                          timeout=900)
    return done.stdout.decode("utf-8", "replace")


def rows_of(line: str) -> int:
    return max(1, math.ceil(len(line.expandtabs(8)) / COLS))


def parts_for(command: str) -> list[str]:
    """Split one long output into `sed -n 'a,bp'` ranges that each fit in the window."""
    lines = run_wsl(command).splitlines()
    ranges: list[tuple[int, int]] = []
    start, used = 1, 0
    for n, line in enumerate(lines, start=1):
        sed = f" | sed -n '{start},{n}p'"
        budget = ROWS - rows_of(prompt_text(command + sed)) - PROMPT_ROWS_SPARE
        need = rows_of(line)
        if used and used + need > budget:
            ranges.append((start, n - 1))
            start, used = n, 0
        used += need
    ranges.append((start, max(start, len(lines))))
    if len(ranges) == 1:
        return [command]
    return [f"{command} | sed -n '{a},{b}p'" for a, b in ranges]


PROMPT = ""   # "user@host:/mnt/...$ ", read from WSL in main()


def prompt_text(command: str) -> str:
    return f"{PROMPT}{command}"


def _wt_windows() -> set[int]:
    found: set[int] = set()

    def collect(hwnd: int, _: object) -> bool:
        if win32gui.GetClassName(hwnd) == WT_CLASS and win32gui.IsWindowVisible(hwnd):
            found.add(hwnd)
        return True

    win32gui.EnumWindows(collect, None)
    return found


def _frame(hwnd: int) -> tuple[int, int, int, int]:
    rect = wintypes.RECT()
    ctypes.windll.dwmapi.DwmGetWindowAttribute(wintypes.HWND(hwnd), 9, ctypes.byref(rect),
                                              ctypes.sizeof(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def _window_pixels(hwnd: int) -> Image.Image:
    """The window as it draws itself (PrintWindow, full content), not the screen under it:
    overlays from other programs (FPS counters, notifications) stay out of the image."""
    left, top, right, bottom = win32gui.GetWindowRect(hwnd)
    width, height = right - left, bottom - top
    window_dc = win32gui.GetWindowDC(hwnd)
    source = win32ui.CreateDCFromHandle(window_dc)
    target = source.CreateCompatibleDC()
    bitmap = win32ui.CreateBitmap()
    bitmap.CreateCompatibleBitmap(source, width, height)
    target.SelectObject(bitmap)
    ok = ctypes.windll.user32.PrintWindow(hwnd, target.GetSafeHdc(), 2)   # PW_RENDERFULLCONTENT
    image = Image.frombuffer("RGB", (width, height), bitmap.GetBitmapBits(True), "raw",
                             "BGRX", 0, 1)
    win32gui.DeleteObject(bitmap.GetHandle())
    target.DeleteDC()
    source.DeleteDC()
    win32gui.ReleaseDC(hwnd, window_dc)
    if not ok:
        return ImageGrab.grab(bbox=_frame(hwnd), all_screens=True)
    fl, ft, fr, fb = _frame(hwnd)            # drop the invisible resize borders
    return image.crop((fl - left, ft - top, fr - left, fb - top))


def capture(name: str, command: str, work: Path) -> Path:
    done, close = work / f"{name}.done", work / f"{name}.close"
    for f in (done, close):
        f.unlink(missing_ok=True)
    script = work / f"{name}.sh"
    script.write_text(
        f'export PATH="$HOME/.local/bin:$PATH"\ncd "{REPO_WSL}"\n'
        "CMD=$(cat <<'__RAHBAR_CMD__'\n" + command + "\n__RAHBAR_CMD__\n)\n"
        "prompt() { printf '\\033[01;32m%s@%s\\033[00m:\\033[01;34m%s\\033[00m$ ' "
        '"$(whoami)" "$(hostname)" "$(pwd)"; }\n'
        'clear; prompt; printf "%s\\n" "$CMD"\n'
        '( eval "$CMD" )\n'
        f'prompt; touch "{wsl_path(done)}"\n'
        f'while [ ! -f "{wsl_path(close)}" ]; do sleep 0.5; done\n',
        encoding="utf-8", newline="\n")
    before = _wt_windows()
    subprocess.Popen(["wt.exe", "-w", "new", "--size", f"{COLS},{ROWS}", "--pos", "0,0",
                      "--title", f"RAHBAR {name}", "--suppressApplicationTitle",
                      "wsl.exe", "-e", "bash", wsl_path(script)])
    deadline = time.time() + 1200
    hwnd = 0
    while time.time() < deadline:
        new = _wt_windows() - before
        if new:
            hwnd = new.pop()
        if done.exists() and hwnd:
            break
        time.sleep(0.5)
    else:
        raise SystemExit(f"{name}: the command did not finish in time")
    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
    win32gui.SetWindowPos(hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0,
                          win32con.SWP_NOMOVE | win32con.SWP_NOSIZE)
    try:
        win32gui.SetForegroundWindow(hwnd)
    except Exception:
        pass
    time.sleep(2.0)
    image = _window_pixels(hwnd)
    path = OUT / f"{name}.png"
    image.save(path)
    close.touch()
    time.sleep(2.0)
    if win32gui.IsWindow(hwnd):
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    return path


def prepare() -> None:
    """The golden set as it was before E4, for the E-before coverage rerun."""
    old = subprocess.run(["git", "show", "46ed641~1:eval/golden.jsonl"], cwd=REPO,
                         capture_output=True, check=True).stdout
    tmp = Path(tempfile.gettempdir()) / "golden-before-e4.jsonl"
    tmp.write_bytes(old)
    run_wsl(f'kubectl exec -i -n ragops deploy/toolbox -- sh -c '
            f'"cat > /results/golden-before-e4.jsonl" < "{wsl_path(tmp)}"')


def main(argv: list[str]) -> int:
    global PROMPT
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
    PROMPT = run_wsl('printf "%s@%s:%s$ " "$(whoami)" "$(hostname)" "$(pwd)"')
    OUT.mkdir(parents=True, exist_ok=True)
    work = Path(tempfile.mkdtemp(prefix="rahbar-shots-"))
    wanted = set(argv)
    if not wanted or "E-before" in wanted:
        prepare()
    for label, command, split in SHOTS:
        if wanted and label not in wanted:
            continue
        if isinstance(split, list):
            commands = [command + suffix for suffix in split]
        else:
            commands = parts_for(command) if split else [command]
        for old in OUT.glob(f"{label}.png"):
            old.unlink()
        for old in OUT.glob(f"{label} (*).png"):
            old.unlink()
        for i, cmd in enumerate(commands, start=1):
            name = label if len(commands) == 1 else f"{label} ({i} of {len(commands)})"
            path = capture(name, cmd, work)
            print(f"{name}: {path.relative_to(REPO)}", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
