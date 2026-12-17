"""The pen, as a graphics-tablet pen: absolute position, pressure, tilt and eraser."""

from .touch import EV_ABS, EV_KEY, EV_SYN, SYN_REPORT

ABS_X, ABS_Y, ABS_PRESSURE, ABS_DISTANCE, ABS_TILT_X, ABS_TILT_Y = 0, 1, 24, 25, 26, 27
BTN_TOOL_PEN, BTN_TOOL_RUBBER, BTN_TOUCH, BTN_STYLUS, BTN_STYLUS2 = 320, 321, 330, 331, 332

ORIENTATIONS = ("left", "right", "top", "bottom")
MODES = ("fit", "fill", "stretch")


def rotate_unit(orientation, u, v):
    """Turn a point in the tablet's own frame (0..1 on each axis) into screen orientation.

    The names follow remarkable_mouse's ``--orientation``: "left" uses the panel's axes
    as they are, and the others turn the tablet a quarter or half turn from there.
    """
    if orientation == "left":
        return u, v
    if orientation == "right":
        return 1 - u, 1 - v
    if orientation == "top":
        return 1 - v, u
    if orientation == "bottom":
        return v, 1 - u
    raise ValueError(orientation)


def rotate_vector(orientation, x, y):
    """Turn a direction (like tilt) the same way ``rotate_unit`` turns a point."""
    return {"left": (x, y), "right": (-x, -y), "top": (-y, x), "bottom": (y, -x)}[orientation]


def place(region, aspect, mode):
    """Where the tablet lands on a display.

    ``region`` is the display as (x, y, width, height); ``aspect`` is the tablet's
    width / height in screen orientation. Returns (x, y, width, height):
    fit keeps the whole tablet visible (leaving empty bands), fill covers the display
    (cutting off part of the tablet), stretch ignores the shape.
    """
    x, y, w, h = region
    if mode == "stretch":
        return x, y, w, h
    by_width = (w, w / aspect)
    by_height = (h * aspect, h)
    if mode == "fit":
        tw, th = by_width if by_width[1] <= h else by_height
    elif mode == "fill":
        tw, th = by_width if by_width[1] >= h else by_height
    else:
        raise ValueError(mode)
    return x + (w - tw) / 2, y + (h - th) / 2, tw, th


class Pen:
    """Collects pen events into reports and sends them to the output as tablet events.

    ``ranges`` maps ABS codes to their maximum values, as the device reports them.
    ``display`` is a function returning the target display as (x, y, width, height).
    """

    def __init__(self, out, ranges, display, orientation="left", mode="fit", on_tip=None):
        self.out = out
        self.ranges = ranges
        self.display = display
        self.orientation = orientation
        self.mode = mode
        self.on_tip = on_tip or (lambda down: None)
        self.enabled = True
        self.state = {ABS_X: 0, ABS_Y: 0, ABS_PRESSURE: 0, ABS_TILT_X: 0, ABS_TILT_Y: 0}
        self.keys = set()
        self.tool = None    # None, "pen" or "eraser": what is in range now
        self.tip = False
        self.button = False

    def event(self, etype, code, value):
        if etype == EV_ABS:
            self.state[code] = value
        elif etype == EV_KEY:
            (self.keys.add if value else self.keys.discard)(code)
        elif etype == EV_SYN and code == SYN_REPORT:
            self.report()

    def _max(self, code, default):
        return self.ranges.get(code) or default

    def screen_point(self, x, y):
        mx, my = self._max(ABS_X, 20966), self._max(ABS_Y, 15725)
        u, v = rotate_unit(self.orientation, x / mx, y / my)
        aspect = mx / my if self.orientation in ("left", "right") else my / mx
        rx, ry, rw, rh = place(self.display(), aspect, self.mode)
        return rx + u * rw, ry + v * rh

    def report(self):
        if not self.enabled:
            return
        tool = ("eraser" if BTN_TOOL_RUBBER in self.keys
                else "pen" if BTN_TOOL_PEN in self.keys else None)
        tip = tool is not None and BTN_TOUCH in self.keys

        if tool != self.tool:
            if self.tool:
                self.leave()
            if tool:
                self.out.pen_proximity(True, eraser=tool == "eraser")
            self.tool = tool
        if not tool:
            return

        x, y = self.screen_point(self.state[ABS_X], self.state[ABS_Y])
        pressure = self.state[ABS_PRESSURE] / self._max(ABS_PRESSURE, 4095) if tip else 0.0
        tmax = self._max(ABS_TILT_X, 9000)
        tilt = rotate_vector(self.orientation, self.state[ABS_TILT_X] / tmax,
                             self.state[ABS_TILT_Y] / self._max(ABS_TILT_Y, tmax))
        self.out.pen(x, y, tip, max(0.0, min(1.0, pressure)), tilt,
                     raw=(self.state[ABS_X], self.state[ABS_Y]))
        if tip != self.tip:
            self.tip = tip
            self.on_tip(tip)

        # a side button, on pens that have one, right-clicks
        button = BTN_STYLUS in self.keys
        if button and not self.button:
            self.out.click(right=True)
        self.button = button

    def leave(self):
        """The pen left range (or we're stopping): lift the tip and say goodbye."""
        if self.tool is None:
            return
        if self.tip:
            self.tip = False
            self.out.pen_lift()
            self.on_tip(False)
        self.out.pen_proximity(False, eraser=self.tool == "eraser")
        self.tool = None
