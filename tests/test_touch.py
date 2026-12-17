import math
import unittest

from remarkable_trackpad.touch import Trackpad

FRAME = 1 / 85   # the reMarkable 2 reports touches at about 85 Hz


class Recorder:
    def __init__(self, natural=True):
        self.calls = []
        self.natural = natural

    def natural_scrolling(self):
        return self.natural

    def __getattr__(self, name):
        return lambda *a, **k: self.calls.append((name, a, k))

    def names(self):
        return [c[0] for c in self.calls if c[0] != "stop_momentum"]


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


class Touches:
    """Plays finger paths into a Trackpad, one frame at a time."""

    def __init__(self, natural=True):
        self.out = Recorder(natural)
        self.clock = Clock()
        self.taps = 0
        self.pad = Trackpad(self.out, clock=self.clock, on_four_finger_tap=self.count_tap)

    def count_tap(self):
        self.taps += 1

    def frame(self, *points):
        self.pad.frame([(i, x, y) for i, (x, y) in enumerate(points)])
        self.clock.t += FRAME

    def path(self, starts, delta, frames):
        """Fingers starting at `starts`, each moving by delta=(dx, dy) in total."""
        for f in range(frames + 1):
            k = f / frames
            self.frame(*[(x + delta[0] * k, y + delta[1] * k) for x, y in starts])

    def lift(self):
        self.frame()


class TapTest(unittest.TestCase):
    def test_one_finger_tap_clicks(self):
        t = Touches()
        t.path([(500, 500)], (2, 1), 6)
        t.lift()
        self.assertEqual(t.out.names(), ["click"])
        self.assertEqual(t.out.calls[-1][2], {})

    def test_two_finger_tap_right_clicks(self):
        t = Touches()
        t.frame((500, 500))
        t.path([(500, 500), (620, 520)], (4, -3), 10)   # including some landing jitter
        t.lift()
        self.assertEqual(t.out.names(), ["click"])
        self.assertEqual(t.out.calls[-1][2], {"right": True})

    def test_two_fingers_landing_together_right_click(self):
        t = Touches()
        t.path([(500, 500), (620, 520)], (3, 2), 10)
        t.lift()
        self.assertEqual(t.out.calls[-1], ("click", (), {"right": True}))

    def test_fast_two_finger_flick_scrolls_instead_of_right_clicking(self):
        t = Touches()
        t.path([(500, 500), (620, 500)], (0, 250), 8)   # 250 units in ~0.1 s
        t.lift()
        names = t.out.names()
        self.assertIn("scroll", names)
        self.assertNotIn("click", names)

    def test_four_finger_tap(self):
        t = Touches()
        t.path([(400, 400), (500, 380), (600, 400), (700, 450)], (5, 5), 10)
        t.lift()
        self.assertEqual(t.taps, 1)
        self.assertEqual(t.out.names(), [])


class PointerTest(unittest.TestCase):
    def test_one_finger_moves_the_pointer(self):
        t = Touches()
        t.path([(500, 500)], (200, 0), 30)
        t.lift()
        moves = [c[1] for c in t.out.calls if c[0] == "move"]
        self.assertTrue(moves)
        self.assertGreater(sum(dx for dx, dy in moves), 200)
        self.assertNotIn("click", t.out.names())


class TwoFingerTest(unittest.TestCase):
    def scroll_total(self, natural):
        t = Touches(natural)
        t.path([(500, 500), (620, 500)], (0, 300), 40)
        t.lift()
        names = t.out.names()
        self.assertEqual(names[0], "scroll")
        return sum(c[1][1] for c in t.out.calls if c[0] == "scroll")

    def test_scroll_follows_natural_scrolling_setting(self):
        self.assertGreater(self.scroll_total(natural=True), 300)
        self.assertLess(self.scroll_total(natural=False), -300)

    def test_scroll_keeps_the_motion_made_while_deciding(self):
        # 300 units of finger travel at scroll speed 1.6 should scroll about 480 pixels
        self.assertAlmostEqual(self.scroll_total(natural=True), 480, delta=40)

    def test_pinch_zooms(self):
        t = Touches()
        t.path([(500, 500), (600, 500)], (0, 0), 3)
        for f in range(1, 31):   # spread apart: second finger moves right
            t.frame((500 - f * 4, 500), (600 + f * 4, 500))
        t.lift()
        mags = [c for c in t.out.calls if c[0] == "magnify"]
        self.assertEqual(mags[0][1], (1,))     # began
        self.assertEqual(mags[-1][1], (4,))    # ended
        total = math.prod(1 + c[1][1] for c in mags if len(c[1]) == 2)
        self.assertAlmostEqual(total, 340 / 100, delta=0.2)

    def test_twist_rotates(self):
        t = Touches()
        t.path([(500, 500), (700, 500)], (0, 0), 3)
        for f in range(1, 31):   # turn clockwise on screen around the midpoint
            a = math.radians(f * 2)
            t.frame((600 - 100 * math.cos(a), 500 - 100 * math.sin(a)),
                    (600 + 100 * math.cos(a), 500 + 100 * math.sin(a)))
        t.lift()
        rotations = [c[1][1] for c in t.out.calls if c[0] == "rotate" and len(c[1]) == 2]
        self.assertTrue(rotations)
        self.assertLess(sum(rotations), -40)   # clockwise is negative to macOS

    def test_pen_on_screen_blocks_touch(self):
        t = Touches()
        t.pad.pen_touching(True)
        t.path([(500, 500)], (2, 1), 6)
        t.lift()
        self.assertEqual(t.out.names(), [])


class ThreeFingerTest(unittest.TestCase):
    def swipe(self, delta):
        t = Touches()
        t.path([(400, 600), (500, 580), (600, 600)], delta, 20)
        t.lift()
        return [c[1][0] for c in t.out.calls if c[0] == "shortcut"]

    def test_swipes(self):
        self.assertEqual(self.swipe((0, -200)), ["mission_control"])
        self.assertEqual(self.swipe((0, 200)), ["app_expose"])
        self.assertEqual(self.swipe((-200, 0)), ["space_right"])
        self.assertEqual(self.swipe((200, 0)), ["space_left"])

    def test_fingers_landing_one_by_one_keep_their_motion(self):
        t = Touches()
        # two fingers already moving up when the third lands
        for f in range(10):
            t.frame((400, 600 - f * 4), (500, 580 - f * 4))
        for f in range(10, 16):
            t.frame((400, 600 - f * 4), (500, 580 - f * 4), (600, 560 - (f - 10) * 4))
        t.lift()
        self.assertIn("shortcut", t.out.names())


if __name__ == "__main__":
    unittest.main()
