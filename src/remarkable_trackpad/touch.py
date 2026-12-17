"""Turn multi-touch frames into what a Mac trackpad does.

The recognizer here is pure logic: it receives finger positions frame by frame and
calls methods on an output object (see ``mac.Mac``). That keeps it testable without
a tablet or a Mac.

Distances are in touch-panel units. On a reMarkable 2 that is about 9 units per
millimetre, so 18 units is roughly 2 mm.
"""

import math
import time
from dataclasses import dataclass

EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
SYN_REPORT = 0
ABS_MT_SLOT = 47
ABS_MT_POSITION_X, ABS_MT_POSITION_Y, ABS_MT_TRACKING_ID = 53, 54, 57

TAP_MAX_SECONDS = 0.22
TAP_MAX_TRAVEL = 18          # ~2 mm
DRAG_TAP_SECONDS = 0.25      # tap-to-drag: the second touch must start this soon after a tap
DRAG_TAP_RADIUS = 90         # ...and this close to it (~10 mm)
PEN_GRACE_SECONDS = 0.5      # palm rejection: ignore touches this long after the pen tip lifts
SETTLE_SECONDS = 0.08        # ignore the position jumps while a second finger lands...
LANDING_JITTER = 60          # ...unless the fingers move further than landing ever jumps (~6 mm)
DECIDE_TRAVEL = 18           # 2-finger motion before choosing scroll / pinch / rotate
SCROLL_BIAS = 1.5            # scroll: fingers slide together more than they spread
ROTATE_MIN = 35              # rotate: at least this much twist (~4 mm of arc)...
ROTATE_BIAS = 1.6            # ...and more twist than slide or spread
TWO_TAP_MAX_SECONDS = 0.4    # two fingers rarely land and lift at the same moment
TWO_TAP_MAX_WANDER = 120     # how far any one finger may move during a two-finger tap
SWIPE_DECIDE = 35            # 3-finger travel before choosing a direction (~4 mm)
FOUR_TAP_MAX_SECONDS = 0.5
FOUR_TAP_MAX_WANDER = 60     # how far any one finger may move during a four-finger tap

SCROLL_BEGAN, SCROLL_CHANGED, SCROLL_ENDED = 1, 2, 4
GESTURE_BEGAN, GESTURE_CHANGED, GESTURE_ENDED, GESTURE_CANCELLED = 1, 2, 4, 8


@dataclass
class TouchSettings:
    speed: float = 1.6       # cursor pixels per touch unit, before acceleration
    accel: float = 0.8       # how much faster fast movements go
    scroll: float = 1.6      # scroll pixels per touch unit
    zoom: float = 1.0        # pinch-to-zoom sensitivity
    tap_drag: bool = False   # tap, then touch again and move, to drag


class MultiTouch:
    """Follows the Linux multi-touch protocol (type B) and reports the fingers down.

    ``transform(x, y)`` turns raw panel coordinates into desktop-oriented ones
    (x to the right, y down), so everything after this works in screen directions.
    """

    def __init__(self, transform):
        self.transform = transform
        self.slots = {}   # slot -> [tracking id, x, y]
        self.slot = 0

    def event(self, etype, code, value):
        """Feed one input event. Returns [(id, x, y), ...] at the end of each frame."""
        if etype == EV_ABS:
            if code == ABS_MT_SLOT:
                self.slot = value
                return None
            s = self.slots.setdefault(self.slot, [-1, 0, 0])
            if code == ABS_MT_TRACKING_ID:
                s[0] = value
            elif code == ABS_MT_POSITION_X:
                s[1] = value
            elif code == ABS_MT_POSITION_Y:
                s[2] = value
        elif etype == EV_SYN and code == SYN_REPORT:
            # sorted by slot so finger order stays stable, which rotation relies on
            return [(s[0], *self.transform(s[1], s[2]))
                    for _, s in sorted(self.slots.items()) if s[0] >= 0]
        return None


def _angle(pts):
    (x0, y0), (x1, y1) = pts[0], pts[1]
    return math.degrees(math.atan2(y1 - y0, x1 - x0))


def _angle_diff(a, b):
    return (a - b + 180) % 360 - 180


class Trackpad:
    """Recognizes trackpad gestures.

    One finger moves the pointer, a tap clicks, two fingers scroll, pinch and rotate,
    a two-finger tap right-clicks, and three-finger swipes open Mission Control,
    App Exposé or switch Spaces. A four-finger tap calls ``on_four_finger_tap``.
    """

    def __init__(self, out, settings=None, clock=time.monotonic, log=None,
                 on_four_finger_tap=None):
        self.out = out
        self.settings = settings or TouchSettings()
        self.clock = clock
        self.log = log or (lambda *a: None)
        self.on_four_finger_tap = on_four_finger_tap
        self.enabled = True      # when False, touches do nothing but four-finger taps still count
        self.pen_tip = False
        self.pen_tip_up = -1e9
        self.session = None      # the touch in progress, from first finger down to last finger up
        self.last_tap = None     # (time, x, y) of the last one-finger tap

    # -- pen, for palm rejection
    def pen_touching(self, down):
        self.pen_tip = down
        if not down:
            self.pen_tip_up = self.clock()
        elif self.session and not self.session["ignored"]:
            self._cancel("pen touched down")

    def _pen_blocks(self, now):
        return self.pen_tip or now - self.pen_tip_up < PEN_GRACE_SECONDS

    # -- frames
    def frame(self, fingers):
        """Handle one frame: ``fingers`` is [(id, x, y), ...] in desktop orientation."""
        pts = [(x, y) for _, x, y in fingers]
        now = self.clock()
        n = len(pts)

        if n == 0:
            if self.session:
                self._end(now)
            return

        cx = sum(p[0] for p in pts) / n
        cy = sum(p[1] for p in pts) / n
        spread = (sum(math.hypot(p[0] - cx, p[1] - cy) for p in pts) / n) if n > 1 else 0.0
        ang = _angle(pts) if n == 2 else 0.0

        s = self.session
        if s is None:
            self.out.stop_momentum()
            lt = self.last_tap
            drag = (self.settings.tap_drag and n == 1 and lt is not None
                    and now - lt[0] < DRAG_TAP_SECONDS
                    and math.hypot(cx - lt[1], cy - lt[2]) < DRAG_TAP_RADIUS)
            self.session = {
                "start": now, "max": n, "n": n, "cx": cx, "cy": cy, "ox": cx, "oy": cy,
                "sx": cx, "sy": cy, "travel": 0.0, "mode": None, "spread0": spread,
                "spread": spread, "ang0": ang, "ang": ang,
                "ignored": not self.enabled or self._pen_blocks(now),
                "vx": 0.0, "vy": 0.0, "t": now, "drag": drag, "n2_since": now,
                "n2_frames": 0, "wander": 0.0, "scroll_sign": 1,
                "land": {i: (x, y) for i, x, y in fingers},
            }
            if n == 2:
                self.session["land2"] = (cx, cy, spread, ang)
            return

        s["max"] = max(s["max"], n)
        for i, x, y in fingers:
            lx, ly = s["land"].setdefault(i, (x, y))   # where each finger first touched down
            s["wander"] = max(s["wander"], math.hypot(x - lx, y - ly))
        if s["ignored"]:
            return

        if n < s["n"] and s["mode"] in ("pinch", "rotate", "scroll"):
            # a finger lifted: end the gesture now rather than when the last one lifts
            self._finish(s)
            s["mode"] = "done"
        if n != s["n"]:
            # finger count changed: re-anchor so nothing jumps
            s["n"], s["cx"], s["cy"], s["ox"], s["oy"] = n, cx, cy, cx, cy
            s["spread0"] = s["spread"] = spread
            s["ang0"] = s["ang"] = ang
            if s["mode"] == "point" and n > 1:
                s["mode"] = None   # 1 -> 2 fingers: allow scroll or pinch to start
            if n == 2:
                s["n2_since"] = now
                s["land2"] = (cx, cy, spread, ang)
            return

        dx, dy = cx - s["cx"], cy - s["cy"]
        s["cx"], s["cy"] = cx, cy
        s["travel"] += math.hypot(dx, dy)
        dt = max(now - s["t"], 1e-3)
        s["t"] = now
        mode = s["mode"]

        # One finger points, unless this touch was a real multi-finger gesture
        # (then the last finger lifting shouldn't nudge the cursor).
        if n == 1 and s["max"] < 3 and s["n2_frames"] < 3 and mode in (None, "point", "drag"):
            if mode is None:
                if s["travel"] < 3:
                    return  # jitter at touch-down
                mode = s["mode"] = "drag" if s["drag"] else "point"
                if mode == "drag":
                    self.out.press()
            speed = math.hypot(dx, dy) / dt / 1000  # touch units per ms
            gain = self.settings.speed * (1 + self.settings.accel * speed)
            self.out.move(dx * gain, dy * gain)

        if n == 2:
            s["n2_frames"] += 1
            s["c2"] = (cx, cy)   # last two-finger midpoint, for the tap check
        if n == 2 and mode in (None, "scroll", "pinch", "rotate"):
            self._two_fingers(s, now, mode, dx, dy, dt, spread, ang, cx, cy)
        elif n == 3 and mode is None:
            self._three_fingers(s, fingers)

    def _two_fingers(self, s, now, mode, dx, dy, dt, spread, ang, cx, cy):
        if mode is None and now - s["n2_since"] < SETTLE_SECONDS:
            lx, ly, lspread, lang = s.get("land2", (cx, cy, spread, ang))
            if max(math.hypot(cx - lx, cy - ly), abs(spread - lspread)) < LANDING_JITTER:
                # fingers still landing: their reported positions jump, so measure from later
                s["ox"], s["oy"], s["spread0"], s["ang0"] = cx, cy, spread, ang
                s["t_anchor"] = now
                return
            # a fast flick or pinch, far beyond landing jitter: decide now, from landing
            s["ox"], s["oy"], s["spread0"], s["ang0"] = lx, ly, lspread, lang
            s["t_anchor"] = s["n2_since"]

        if mode is None:
            moved = math.hypot(cx - s["ox"], cy - s["oy"])
            dspread = abs(spread - s["spread0"])
            # how far each finger has gone by turning around the other
            arc = max(spread, s["spread0"]) * math.radians(abs(_angle_diff(ang, s["ang0"])))
            if max(moved, dspread, arc) < DECIDE_TRAVEL:
                return
            if arc > ROTATE_BIAS * max(dspread, moved):
                if arc < ROTATE_MIN:
                    return  # looks like a twist so far: wait for more before committing
                mode = s["mode"] = "rotate"
                self.out.rotate(GESTURE_BEGAN)
            elif moved > SCROLL_BIAS * dspread:
                mode = s["mode"] = "scroll"
                s["scroll_sign"] = 1 if self.out.natural_scrolling() else -1
                self.out.scroll(0, 0, phase=SCROLL_BEGAN)
            else:
                # includes one finger held still while the other moves away or closer
                mode = s["mode"] = "pinch"
                self.out.magnify(GESTURE_BEGAN)
            self.log(f"2 fingers -> {mode} (slide={moved:.0f} spread={dspread:.0f} twist={arc:.0f})")
            # Apply the motion made while deciding, so none of the gesture is lost. That
            # includes the settling time, if the fingers were already going the same way
            # then (rather than just jittering as they landed).
            lx, ly, lspread, lang = s.get("land2", (s["ox"], s["oy"], s["spread0"], s["ang0"]))
            t0 = s.get("t_anchor", s["n2_since"])
            if (s["ox"] - lx) * (cx - s["ox"]) + (s["oy"] - ly) * (cy - s["oy"]) > 0:
                s["ox"], s["oy"], t0 = lx, ly, s["n2_since"]
            if (s["spread0"] - lspread) * (spread - s["spread0"]) > 0:
                s["spread0"] = lspread
            if _angle_diff(s["ang0"], lang) * _angle_diff(ang, s["ang0"]) > 0:
                s["ang0"] = lang
            dx, dy = cx - s["ox"], cy - s["oy"]
            s["spread"], s["ang"] = s["spread0"], s["ang0"]
            dt = max(now - t0, dt)

        if mode == "scroll":
            k = self.settings.scroll * s["scroll_sign"]
            sx, sy = dx * k, dy * k
            self.out.scroll(sx, sy, phase=SCROLL_CHANGED)
            a = 0.35  # smoothed velocity in pixels per 1/90 s, for momentum
            s["vx"] = (1 - a) * s["vx"] + a * sx / dt / 90
            s["vy"] = (1 - a) * s["vy"] + a * sy / dt / 90
        elif mode == "pinch" and s["spread"] > 0:
            self.out.magnify(GESTURE_CHANGED, (spread / s["spread"] - 1) * self.settings.zoom)
            s["spread"] = spread
        elif mode == "rotate":
            # screen y points down, so a clockwise twist increases the angle;
            # macOS counts counter-clockwise as positive
            self.out.rotate(GESTURE_CHANGED, -_angle_diff(ang, s["ang"]))
            s["ang"] = ang

    def _three_fingers(self, s, fingers):
        # Average each finger's travel since it touched down, so fingers landing one
        # after another don't lose the movement made before the last one arrived.
        mx = sum(x - s["land"][i][0] for i, x, y in fingers) / len(fingers)
        my = sum(y - s["land"][i][1] for i, x, y in fingers) / len(fingers)
        if math.hypot(mx, my) < SWIPE_DECIDE:
            return
        s["mode"] = "swipe"
        if abs(mx) > abs(my):
            # swiping left reveals the Space to the right, as on a trackpad
            action = "space_right" if mx < 0 else "space_left"
        else:
            action = "mission_control" if my < 0 else "app_expose"
        self.out.shortcut(action)
        self.log(f"3 fingers -> {action}")

    def _cancel(self, why):
        self.log(f"touch ignored: {why}")
        self._finish(self.session, cancelled=True)
        self.session["ignored"] = True

    def _finish(self, s, cancelled=False):
        mode = s["mode"]
        if mode == "drag":
            self.out.release()
        elif mode == "scroll":
            self.out.scroll(0, 0, phase=SCROLL_ENDED)
            if not cancelled and math.hypot(s["vx"], s["vy"]) > 2:
                self.out.momentum(s["vx"], s["vy"])
        elif mode == "pinch":
            self.out.magnify(GESTURE_CANCELLED if cancelled else GESTURE_ENDED)
        elif mode == "rotate":
            self.out.rotate(GESTURE_CANCELLED if cancelled else GESTURE_ENDED)
        s["mode"] = None

    def _end(self, now):
        s = self.session
        self.session = None
        dur = now - s["start"]
        self.log(f"touch: fingers={s['max']} {dur:.2f}s travel={s['travel']:.0f} "
                 f"mode={s['mode']}{' ignored' if s['ignored'] else ''}")

        if (s["max"] == 4 and dur < FOUR_TAP_MAX_SECONDS and s["wander"] < FOUR_TAP_MAX_WANDER
                and not self._pen_blocks(now) and self.on_four_finger_tap):
            self.on_four_finger_tap()
            return
        if s["ignored"]:
            return

        mode = s["mode"]
        self._finish(s)
        fingers = s["max"]
        if fingers == 2 and s["n2_frames"] < 3:
            fingers = 1   # the second finger only grazed the screen
        if fingers == 1:
            is_tap = dur < TAP_MAX_SECONDS and s["travel"] < TAP_MAX_TRAVEL
        else:
            # A two-finger touch that never became a gesture is a tap, unless the
            # fingers moved further than landing jitter (a very fast scroll flick).
            lx, ly = s.get("land2", (0, 0, 0, 0))[:2]
            ex, ey = s.get("c2", (lx, ly))
            is_tap = (dur < TWO_TAP_MAX_SECONDS and math.hypot(ex - lx, ey - ly) < LANDING_JITTER
                      and s["wander"] < TWO_TAP_MAX_WANDER)

        if is_tap and mode in (None, "drag"):
            if fingers == 1:
                self.out.click()
                self.last_tap = (now, s["cx"], s["cy"])
                return
            if fingers == 2:
                self.out.click(right=True)
        self.last_tap = None
