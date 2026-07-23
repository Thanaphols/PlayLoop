"""Screenshot every UI state to .uishots/ so the UI can be reviewed by eye.

The automated checks only prove a widget exists and reports the right size —
they cannot see shadows, cramped spacing, clipped text or ugly proportions.
This closes that gap.

    py uishot.py                 capture every state
    py uishot.py compact macros  capture only the named states

Delete this file freely; nothing imports it.
"""
import os
import sys
import time

import mss
from PIL import Image

import main
import ui

OUT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".uishots")
SETTLE = 0.35   # real seconds — a grab taken too early catches a half-drawn window


def grab(win, name, margin=10):
    """Saves the on-screen pixels of `win` (plus a margin, so card shadows that
    spill past the frame are visible) to .uishots/<name>.png."""
    win.lift()
    win.attributes("-topmost", True)     # mss grabs the screen: anything on top would be captured instead
    win.update_idletasks()
    # Two settle passes: deferred callbacks (the page-swap loader hides itself on
    # a timer) only run inside update(), so one pass can grab a mid-transition
    # frame — the second pass lets whatever they scheduled finish and paint.
    for _ in range(2):
        win.update()
        time.sleep(SETTLE)
    win.update()

    x, y = win.winfo_rootx(), win.winfo_rooty()
    w, h = win.winfo_width(), win.winfo_height()
    region = {"left": x - margin, "top": y - margin,
              "width": w + margin * 2, "height": h + margin * 2}
    with mss.mss() as sct:
        shot = sct.grab(region)
    path = os.path.join(OUT_DIR, f"{name}.png")
    Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX").save(path)
    print(f"  {name:12s} {w}x{h} -> {path}")
    return path


def build_steps(app):
    """(name, setup) pairs. setup() puts the app in that state and returns the
    window to capture."""
    def page(page_name):
        def go():
            app.exit_compact()
            app.show_page(page_name)
            return app
        return go

    def compact():
        app.enter_compact()
        return app

    def loop_popup():
        app.enter_compact()
        app.open_loop_settings()
        return app.loop_win

    def console():
        app.exit_compact()
        app.show_console()
        return app.console_win

    steps = [("compact", compact)]
    steps += [(name.lower(), page(name)) for name in ui.PAGES]
    steps += [("loop_popup", loop_popup), ("console", console)]
    return steps


def main_entry():
    os.makedirs(OUT_DIR, exist_ok=True)
    wanted = {a.lower() for a in sys.argv[1:]}

    app = main.App()
    # This app installs a global keyboard hook. Left running it would swallow
    # the user's keystrokes machine-wide for as long as the capture takes.
    app.global_listener.stop()
    app.diag_worker.stop()

    steps = [s for s in build_steps(app) if not wanted or s[0] in wanted]
    unknown = wanted - {name for name, _ in build_steps(app)}
    if unknown:
        print(f"Unknown state(s): {', '.join(sorted(unknown))}")

    def run():
        print(f"Capturing {len(steps)} state(s) to {OUT_DIR}")
        for name, setup in steps:
            try:
                grab(setup(), name)
            except Exception as e:
                print(f"  {name:12s} FAILED: {e}")
        app.destroy()

    app.after(700, run)     # let the window finish coming up before the first grab
    app.mainloop()
    print("Done.")


if __name__ == "__main__":
    main_entry()
