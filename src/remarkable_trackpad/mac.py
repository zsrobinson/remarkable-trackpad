"""Everything that talks to macOS: pointer, scrolling, gestures, keys and tablet events."""

import math
import subprocess
import threading
import time

import AppKit
import Quartz as Q

from . import gestures

KEY_LEFT, KEY_RIGHT, KEY_DOWN, KEY_UP = 123, 124, 125, 126
# Arrow keys only trigger the Mission Control shortcuts with the flags a real
# keyboard's arrow keys carry.
ARROW_FLAGS = Q.kCGEventFlagMaskSecondaryFn | Q.kCGEventFlagMaskNumericPad
SHORTCUTS = {   # the default Mission Control keyboard shortcuts
    "mission_control": KEY_UP,
    "app_expose": KEY_DOWN,
    "space_left": KEY_LEFT,
    "space_right": KEY_RIGHT,
}

MOMENTUM_BEGIN, MOMENTUM_CONTINUE, MOMENTUM_END = 1, 2, 3

# tablet proximity values (IOKit's NX_TABLET_* constants)
POINTER_PEN, POINTER_ERASER = 1, 3
CAPABILITIES = 0x0001 | 0x0002 | 0x0004 | 0x0040 | 0x0080 | 0x0100 | 0x0400
#              device id, abs x,  abs y,  buttons, tilt x, tilt y, pressure
TABLET_DEVICE_ID = 0x5D


def accessibility_trusted(prompt=False):
    """Whether macOS lets this process post input events (Privacy > Accessibility)."""
    try:
        from ApplicationServices import AXIsProcessTrustedWithOptions, kAXTrustedCheckOptionPrompt
    except ImportError:
        return True
    return bool(AXIsProcessTrustedWithOptions({kAXTrustedCheckOptionPrompt: prompt}))


def accessibility_trusted_now():
    """Ask again in a fresh process: a running process keeps its first answer, so it
    wouldn't notice the permission being turned on."""
    import sys
    code = "from remarkable_trackpad.mac import accessibility_trusted as t; raise SystemExit(0 if t() else 1)"
    return subprocess.run([sys.executable, "-c", code]).returncode == 0


def notify(message, title="reMarkable trackpad"):
    script = f"display notification {_quote(message)} with title {_quote(title)}"
    subprocess.Popen(["osascript", "-e", script], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _quote(s):
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"') + '"'


def displays():
    """Active displays as (x, y, width, height), main display first."""
    _, ids, n = Q.CGGetActiveDisplayList(16, None, None)
    out = []
    for d in ids[:n]:
        r = Q.CGDisplayBounds(d)
        out.append((r.origin.x, r.origin.y, r.size.width, r.size.height))
    return out


class Display:
    """The display the pen maps to, re-read now and then in case displays change."""

    def __init__(self, index=0):
        self.index = index
        self.bounds = None
        self.read_at = 0.0

    def __call__(self):
        now = time.monotonic()
        if self.bounds is None or now - self.read_at > 2:
            ds = displays()
            self.bounds = ds[self.index] if self.index < len(ds) else ds[0]
            self.read_at = now
        return self.bounds


KEY_CONTROL = 59


def control_chord(code, extra_flags=0):
    """Press Control, tap a key, release Control, the way a keyboard does.

    Releasing Control with its own key-up matters: otherwise macOS keeps the
    modifiers on every event that follows, and each click becomes a Control-click,
    which is a right-click.
    """
    ctrl = Q.kCGEventFlagMaskControl
    for key, down, flags in ((KEY_CONTROL, True, ctrl), (code, True, ctrl | extra_flags),
                             (code, False, ctrl | extra_flags), (KEY_CONTROL, False, 0)):
        ev = Q.CGEventCreateKeyboardEvent(None, key, down)
        Q.CGEventSetFlags(ev, flags)
        _post(ev)


def _post(ev):
    Q.CGEventPost(Q.kCGHIDEventTap, ev)


class Momentum:
    """Keeps scrolling after the fingers lift, slowing down like a trackpad."""

    def __init__(self, mac):
        self.mac = mac
        self.lock = threading.Lock()
        self.gen = 0

    def start(self, vx, vy):
        with self.lock:
            self.gen += 1
            gen = self.gen
        threading.Thread(target=self._run, args=(gen, vx, vy), daemon=True).start()

    def stop(self):
        with self.lock:
            self.gen += 1

    def _run(self, gen, vx, vy):
        first = True
        while math.hypot(vx, vy) > 0.4:
            with self.lock:
                if gen != self.gen:
                    return
            self.mac.scroll(vx, vy, momentum=MOMENTUM_BEGIN if first else MOMENTUM_CONTINUE)
            first = False
            vx *= 0.94
            vy *= 0.94
            time.sleep(1 / 90)
        self.mac.scroll(0, 0, momentum=MOMENTUM_END)


class Mac:
    def __init__(self):
        self.button_down = False      # left button held by a touch drag
        self.clicks = (0.0, None, 0)  # last click: time, position, count
        self.pen_down = False
        self.pen_pos = None
        self.pen_clicks = (0.0, None, 0)
        self._momentum = Momentum(self)

    # -- settings
    @staticmethod
    def natural_scrolling():
        Q.CFPreferencesAppSynchronize(Q.kCFPreferencesAnyApplication)
        value = Q.CFPreferencesCopyAppValue("com.apple.swipescrolldirection",
                                            Q.kCFPreferencesAnyApplication)
        return True if value is None else bool(value)

    @staticmethod
    def double_click_interval():
        return AppKit.NSEvent.doubleClickInterval()

    def _count(self, last, pos):
        """Click count for a click at pos (2 for a double click and so on)."""
        t, p, n = last
        now = time.monotonic()
        if (now - t < self.double_click_interval() and p is not None
                and abs(pos[0] - p[0]) < 6 and abs(pos[1] - p[1]) < 6):
            return now, pos, n + 1
        return now, pos, 1

    # -- pointer
    @staticmethod
    def position():
        p = Q.CGEventGetLocation(Q.CGEventCreate(None))
        return p.x, p.y

    @staticmethod
    def _clamp(x, y):
        best = None
        for dx, dy, w, h in displays():
            cx = min(max(x, dx), dx + w - 1)
            cy = min(max(y, dy), dy + h - 1)
            dist = (cx - x) ** 2 + (cy - y) ** 2
            if best is None or dist < best[0]:
                best = (dist, cx, cy)
        return best[1], best[2]

    def move(self, dx, dy):
        x, y = self.position()
        x, y = self._clamp(x + dx, y + dy)
        kind = Q.kCGEventLeftMouseDragged if self.button_down else Q.kCGEventMouseMoved
        ev = Q.CGEventCreateMouseEvent(None, kind, (x, y), Q.kCGMouseButtonLeft)
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventDeltaX, int(dx))
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventDeltaY, int(dy))
        _post(ev)

    def _button(self, down, right=False, count=1):
        if right:
            kind = Q.kCGEventRightMouseDown if down else Q.kCGEventRightMouseUp
            button = Q.kCGMouseButtonRight
        else:
            kind = Q.kCGEventLeftMouseDown if down else Q.kCGEventLeftMouseUp
            button = Q.kCGMouseButtonLeft
        ev = Q.CGEventCreateMouseEvent(None, kind, self.position(), button)
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventClickState, count)
        _post(ev)

    def click(self, right=False):
        if right:
            count = 1
        else:
            self.clicks = self._count(self.clicks, self.position())
            count = self.clicks[2]
        self._button(True, right, count)
        self._button(False, right, count)

    def press(self):
        self.button_down = True
        self._button(True)

    def release(self):
        if self.button_down:
            self.button_down = False
            self._button(False)

    # -- scrolling and gestures
    @staticmethod
    def scroll(dx, dy, phase=0, momentum=0):
        ev = Q.CGEventCreateScrollWheelEvent(None, Q.kCGScrollEventUnitPixel, 2,
                                             int(round(dy)), int(round(dx)))
        Q.CGEventSetIntegerValueField(ev, Q.kCGScrollWheelEventIsContinuous, 1)
        if phase:
            Q.CGEventSetIntegerValueField(ev, Q.kCGScrollWheelEventScrollPhase, phase)
        if momentum:
            Q.CGEventSetIntegerValueField(ev, Q.kCGScrollWheelEventMomentumPhase, momentum)
        _post(ev)

    def momentum(self, vx, vy):
        self._momentum.start(vx, vy)

    def stop_momentum(self):
        self._momentum.stop()

    @staticmethod
    def magnify(phase, amount=0.0):
        gestures.magnify(phase, amount)

    @staticmethod
    def rotate(phase, degrees=0.0):
        gestures.rotate(phase, degrees)

    @staticmethod
    def shortcut(name):
        """Press one of the Mission Control keyboard shortcuts (Control + arrow)."""
        control_chord(SHORTCUTS[name], ARROW_FLAGS)

    # -- pen
    def pen_proximity(self, enter, eraser=False):
        ev = Q.CGEventCreate(None)
        Q.CGEventSetType(ev, Q.kCGEventTabletProximity)
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventSubtype, Q.kCGEventMouseSubtypeTabletProximity)
        for field, value in (
                (Q.kCGTabletProximityEventDeviceID, TABLET_DEVICE_ID),
                (Q.kCGTabletProximityEventSystemTabletID, 1),
                (Q.kCGTabletProximityEventTabletID, 1),
                (Q.kCGTabletProximityEventPointerID, 1),
                (Q.kCGTabletProximityEventVendorPointerSerialNumber, 1),
                (Q.kCGTabletProximityEventCapabilityMask, CAPABILITIES),
                (Q.kCGTabletProximityEventPointerType, POINTER_ERASER if eraser else POINTER_PEN),
                (Q.kCGTabletProximityEventEnterProximity, 1 if enter else 0)):
            Q.CGEventSetIntegerValueField(ev, field, value)
        _post(ev)

    def pen(self, x, y, tip, pressure, tilt, raw=(0, 0)):
        """Pen at screen position (x, y); tip is whether it touches the tablet."""
        if tip and not self.pen_down:
            kind = Q.kCGEventLeftMouseDown
            self.pen_clicks = self._count(self.pen_clicks, (x, y))
        elif tip:
            kind = Q.kCGEventLeftMouseDragged
        elif self.pen_down:
            kind = Q.kCGEventLeftMouseUp
        else:
            kind = Q.kCGEventMouseMoved
        self.pen_down = tip
        self._pen_event(kind, x, y, pressure, tilt, raw, tip)

    def pen_lift(self):
        if self.pen_down and self.pen_pos:
            self.pen_down = False
            self._pen_event(Q.kCGEventLeftMouseUp, *self.pen_pos, 0.0, (0.0, 0.0), (0, 0), False)

    def _pen_event(self, kind, x, y, pressure, tilt, raw, tip):
        ev = Q.CGEventCreateMouseEvent(None, kind, (x, y), Q.kCGMouseButtonLeft)
        if self.pen_pos:
            Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventDeltaX, int(x - self.pen_pos[0]))
            Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventDeltaY, int(y - self.pen_pos[1]))
        self.pen_pos = (x, y)
        if kind in (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp):
            Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventClickState, self.pen_clicks[2])
        Q.CGEventSetIntegerValueField(ev, Q.kCGMouseEventSubtype, Q.kCGEventMouseSubtypeTabletPoint)
        Q.CGEventSetIntegerValueField(ev, Q.kCGTabletEventDeviceID, TABLET_DEVICE_ID)
        Q.CGEventSetIntegerValueField(ev, Q.kCGTabletEventPointX, int(raw[0]))
        Q.CGEventSetIntegerValueField(ev, Q.kCGTabletEventPointY, int(raw[1]))
        Q.CGEventSetIntegerValueField(ev, Q.kCGTabletEventPointButtons, 1 if tip else 0)
        Q.CGEventSetDoubleValueField(ev, Q.kCGMouseEventPressure, pressure)
        Q.CGEventSetDoubleValueField(ev, Q.kCGTabletEventPointPressure, pressure)
        Q.CGEventSetDoubleValueField(ev, Q.kCGTabletEventTiltX, tilt[0])
        Q.CGEventSetDoubleValueField(ev, Q.kCGTabletEventTiltY, tilt[1])
        _post(ev)

    def reset(self):
        """Let go of anything held down, e.g. when the tablet disconnects."""
        self.stop_momentum()
        self.release()
        self.pen_lift()
