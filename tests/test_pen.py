import unittest

from remarkable_trackpad.pen import (ABS_PRESSURE, ABS_X, ABS_Y, BTN_TOOL_PEN, BTN_TOOL_RUBBER,
                                     BTN_TOUCH, Pen, place, rotate_unit)

EV_SYN, EV_KEY, EV_ABS = 0, 1, 3
RANGES = {ABS_X: 20966, ABS_Y: 15725, ABS_PRESSURE: 4095}
ULTRAWIDE = (0, 0, 3440, 1440)


class Recorder:
    def __init__(self):
        self.calls = []

    def __getattr__(self, name):
        return lambda *a, **k: self.calls.append((name, a, k))


class PlaceTest(unittest.TestCase):
    def test_fit_on_ultrawide_leaves_bands_at_the_sides(self):
        x, y, w, h = place(ULTRAWIDE, 4 / 3, "fit")
        self.assertEqual((x, y, w, h), (760, 0, 1920, 1440))

    def test_fill_covers_the_display(self):
        x, y, w, h = place(ULTRAWIDE, 4 / 3, "fill")
        self.assertEqual((x, w), (0, 3440))
        self.assertLess(y, 0)

    def test_stretch(self):
        self.assertEqual(place(ULTRAWIDE, 4 / 3, "stretch"), ULTRAWIDE)

    def test_orientations_are_rotations(self):
        corners = [(0, 0), (1, 0), (1, 1), (0, 1)]
        for o in ("left", "right", "top", "bottom"):
            mapped = [rotate_unit(o, u, v) for u, v in corners]
            self.assertEqual(sorted(mapped), sorted(corners), o)


class PenTest(unittest.TestCase):
    def setUp(self):
        self.out = Recorder()
        self.tips = []
        self.pen = Pen(self.out, RANGES, lambda: ULTRAWIDE, on_tip=self.tips.append)

    def report(self, keys=(), **abs_values):
        for code in (BTN_TOOL_PEN, BTN_TOOL_RUBBER, BTN_TOUCH):
            self.pen.event(EV_KEY, code, 1 if code in keys else 0)
        for name, v in abs_values.items():
            self.pen.event(EV_ABS, {"x": ABS_X, "y": ABS_Y, "p": ABS_PRESSURE}[name], v)
        self.pen.event(EV_SYN, 0, 0)

    def names(self):
        return [c[0] for c in self.out.calls]

    def test_hover_draw_lift_leave(self):
        self.report({BTN_TOOL_PEN}, x=20966 // 2, y=15725 // 2)
        self.report({BTN_TOOL_PEN, BTN_TOUCH}, p=2048)
        self.report({BTN_TOOL_PEN})
        self.report(set())
        self.assertEqual(self.names(), ["pen_proximity", "pen", "pen", "pen", "pen_proximity"])
        enter, hover, down, up, leave = self.out.calls
        self.assertEqual(enter[1], (True,))
        x, y, tip, pressure, tilt = hover[1]
        self.assertAlmostEqual(x, 760 + 960, delta=1)
        self.assertAlmostEqual(y, 720, delta=1)
        self.assertFalse(tip)
        self.assertEqual(pressure, 0.0)
        self.assertTrue(down[1][2])
        self.assertAlmostEqual(down[1][3], 0.5, places=2)
        self.assertFalse(up[1][2])
        self.assertEqual(leave[1], (False,))
        self.assertEqual(self.tips, [True, False])

    def test_eraser(self):
        self.report({BTN_TOOL_RUBBER}, x=100, y=100)
        self.assertEqual(self.out.calls[0][2], {"eraser": True})

    def test_leaving_while_touching_lifts_first(self):
        self.report({BTN_TOOL_PEN, BTN_TOUCH}, x=100, y=100, p=1000)
        self.pen.leave()
        self.assertEqual(self.names()[-2:], ["pen_lift", "pen_proximity"])
        self.assertEqual(self.tips, [True, False])


if __name__ == "__main__":
    unittest.main()
