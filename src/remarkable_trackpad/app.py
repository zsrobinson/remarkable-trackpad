"""The main loop: wait for the tablet, take over its pen and touchscreen, repeat."""

import json
import os
import sys
import time

from . import mac as macos
from .pen import Pen
from .tablet import Connection, Stream, TabletError, find_devices
from .touch import MultiTouch, Trackpad

ABS_MT_POSITION_X, ABS_MT_POSITION_Y = 53, 54


def log(*args):
    now = time.time()
    stamp = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)) + f".{int(now % 1 * 1000):03d}"
    print(stamp, *args, flush=True)


def touch_transform(orientation, max_x, max_y):
    """Raw touch coordinates to desktop orientation, matching the pen's orientation.

    On the reMarkable 2 the touch panel's axes are swapped relative to the pen's, so
    "left" maps touch y to the right and touch x down.
    """
    return {
        "left": lambda x, y: (y, x),
        "right": lambda x, y: (max_y - y, max_x - x),
        "top": lambda x, y: (max_x - x, y),
        "bottom": lambda x, y: (x, max_y - y),
    }[orientation]


class Tracer:
    """Wraps the output and writes every touch frame and output call to a JSON-lines file."""

    def __init__(self, out, path):
        self.out = out
        self.file = open(path, "a", buffering=1)

    def write(self, kind, **data):
        data["t"] = round(time.time(), 4)
        data["k"] = kind
        self.file.write(json.dumps(data) + "\n")

    def __getattr__(self, name):
        attr = getattr(self.out, name)
        if not callable(attr) or name in ("natural_scrolling", "position"):
            return attr

        def call(*args, **kwargs):
            self.write("out", fn=name, args=[round(a, 3) if isinstance(a, float) else a
                                             for a in args if isinstance(a, (int, float, str))])
            return attr(*args, **kwargs)
        return call


class App:
    def __init__(self, opts):
        self.opts = opts
        self.conn = Connection(opts.address, key=opts.ssh_key)
        self.mac = macos.Mac()
        self.out = Tracer(self.mac, opts.trace) if opts.trace else self.mac
        self.grab = opts.grab
        self.toggled = False
        self.stream = None

    def debug(self, *args):
        if self.opts.verbose:
            log(*args)

    def run(self):
        if not macos.accessibility_trusted(prompt=True):
            log(f"{os.path.realpath(sys.executable)} isn't allowed to control the computer yet, so macOS will "
                "ignore its input. Turn it on in System Settings > Privacy & Security > "
                "Accessibility, then this picks it up within a few seconds.")
            while not macos.accessibility_trusted_now():
                time.sleep(3)
            log("Accessibility permission granted")

        waiting = False
        while True:
            if not self.conn.reachable():
                if not waiting:
                    log(f"waiting for the tablet at {self.opts.address}")
                    waiting = True
                time.sleep(2)
                continue
            waiting = False
            try:
                self.session()
            except TabletError as e:
                log(f"tablet: {e}")
                time.sleep(10)
            finally:
                self.mac.reset()
            time.sleep(2)

    def session(self):
        """One connection to the tablet, from plugging in to unplugging."""
        devices = find_devices(self.conn)
        log(f"connected to {devices.model or 'the tablet'}: pen {devices.pen.path} "
            f"({devices.pen.name}), touch {devices.touch.path} ({devices.touch.name})")
        first = True
        while True:
            self.toggled = False
            self.stream = stream = Stream(self.conn, devices, grab=self.grab)
            touch, pad, pen = self.build(stream)
            if first and self.opts.notify:
                macos.notify("Pen and touch now control this Mac. "
                             "Tap with four fingers to switch back to the tablet."
                             if self.grab else "Pen and touch now control this Mac.")
            first = False
            try:
                for source, etype, code, value in stream:
                    if source == "p":
                        pen.event(etype, code, value)
                    else:
                        fingers = touch.event(etype, code, value)
                        if fingers is not None:
                            if self.opts.trace:
                                self.out.write("touch", pts=[(round(x), round(y)) for _, x, y in fingers])
                            pad.frame(fingers)
                    if self.toggled:
                        break
            finally:
                pen.leave()
                stream.close()
                self.mac.reset()
            for message in stream.messages[-5:]:
                log(f"tablet says: {message}")
            if not self.toggled:
                log("tablet disconnected")
                return

    def build(self, stream):
        o = self.opts
        trackpad = Trackpad(self.out, o.touch, log=self.debug, on_four_finger_tap=self.toggle)
        trackpad.enabled = self.grab or not o.grab   # with --no-grab, always active
        pen = Pen(self.out, stream.ranges["p"], macos.Display(o.display),
                  orientation=o.orientation, mode=o.mode, on_tip=trackpad.pen_touching)
        pen.enabled = trackpad.enabled
        # touch ranges arrive in the stream's header, before any events, so read them lazily
        touch = MultiTouch(lambda x, y: touch_transform(
            o.orientation, stream.ranges["t"].get(ABS_MT_POSITION_X, 1403),
            stream.ranges["t"].get(ABS_MT_POSITION_Y, 1871))(x, y))
        return touch, trackpad, pen

    def toggle(self):
        """Four-finger tap: hand the pen and touchscreen back to the tablet, or take them again."""
        if not self.opts.grab:
            return
        self.grab = not self.grab
        self.toggled = True
        log("controlling the Mac" if self.grab else "handed back to the tablet")
        if self.opts.notify:
            macos.notify("Pen and touch control this Mac again." if self.grab else
                         "Pen and touch are back on the tablet. Tap with four fingers to "
                         "control the Mac again.")
