"""Transia diagnostics (optional; for the final testing round on Windows).

    python tools/diag.py                       # environment, windows, monitors, OCR provider benchmark
    python tools/diag.py --window "My Game"    # also capture that window and OCR one frame
"""
from __future__ import annotations

import argparse
import platform
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from transia.capture.base import enable_dpi_awareness  # noqa: E402


def line(k, v=""):
    print(f"{k:<26} {v}")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--window", default="")
    a = ap.parse_args()
    enable_dpi_awareness()
    line("Python / OS", f"{sys.version.split()[0]} / {platform.platform()}")
    from transia.ocr.rapid import available_providers
    from transia.ocr.select import select_engine
    line("ONNX providers", available_providers())
    sel = select_engine("auto")
    line("OCR selected", f"{sel.provider}  [{sel.summary()}]")
    from transia.capture.backends import CaptureManager
    mgr = CaptureManager("auto" if a.window else "screen", a.window)
    try:
        try:
            mons = mgr.monitors()
        except Exception as exc:
            line("monitors", f"ERROR {exc!r}")
            return 1
        for m in mons:
            line(f"monitor {m.index}", f"{m.width}x{m.height} at ({m.left},{m.top})")
        rect = mgr.client_rect() or (mons[0].left, mons[0].top, mons[0].width // 2, mons[0].height // 4)
        line("capture rect", rect)
        frame = None
        for _ in range(40):                                     # sessions need a moment to deliver the first frame
            try:
                frame = mgr.grab(rect)
            except Exception as exc:
                line("grab error", repr(exc))
            if frame is not None:
                break
            time.sleep(0.1)
        line("capture backend", mgr.active)
        if frame is None:
            line("RESULT", "no frame")
        else:
            line("RESULT", f"frame {frame.shape[1]}x{frame.shape[0]}")
            if sel.engine:
                r = sel.engine.read(frame)
                line("OCR", f"{r.elapsed_ms:.0f} ms  {r.text[:200]!r}")
        for n in mgr.notes:
            line("note", n)
    finally:
        mgr.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
