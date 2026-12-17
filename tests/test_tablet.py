import unittest

from remarkable_trackpad.tablet import EvtestParser, parse_devices

# /proc/bus/input/devices on a reMarkable 2
RM2_DEVICES = """\
I: Bus=0019 Vendor=0000 Product=0000 Version=0000
N: Name="30370000.snvs:snvs-powerkey"
H: Handlers=kbd event0
B: PROP=0
B: EV=3
B: KEY=100000 0 0 0

I: Bus=0018 Vendor=2d1f Product=0095 Version=1231
N: Name="Wacom I2C Digitizer"
H: Handlers=event1
B: PROP=0
B: EV=b
B: KEY=1c03 0 0 0 0 0 0 0 0 0 0
B: ABS=f000003

I: Bus=0000 Vendor=0000 Product=0000 Version=0000
N: Name="pt_mt"
H: Handlers=event2
B: PROP=2
B: EV=f
B: KEY=7 f8000000 0
B: REL=0
B: ABS=6f38000 2000000
"""

HEADER = """\
t Input device name: "pt_mt"
t   Event type 3 (EV_ABS)
t     Event code 53 (ABS_MT_POSITION_X)
t       Value      0
t       Min        0
t       Max     1403
t     Event code 54 (ABS_MT_POSITION_Y)
t       Value      0
t       Min        0
t       Max     1871
p     Event code 24 (ABS_PRESSURE)
p       Value      0
p       Min        0
p       Max     4095
t Testing ... (interrupt to exit)"""


class DevicesTest(unittest.TestCase):
    def test_finds_rm2_pen_and_touch(self):
        pen, touch = parse_devices(RM2_DEVICES, "armv7l")
        self.assertEqual((pen.path, pen.name, pen.vendor), ("/dev/input/event1", "Wacom I2C Digitizer", 0x2D1F))
        self.assertEqual((touch.path, touch.name), ("/dev/input/event2", "pt_mt"))


class ParserTest(unittest.TestCase):
    def test_header_ranges(self):
        p = EvtestParser()
        for line in HEADER.splitlines():
            self.assertIsNone(p.feed(line))
        self.assertEqual(p.ranges["t"], {53: 1403, 54: 1871})
        self.assertEqual(p.ranges["p"], {24: 4095})

    def test_events(self):
        p = EvtestParser()
        self.assertEqual(
            p.feed("t Event: time 1797495727.123456, type 3 (EV_ABS), code 53 (ABS_MT_POSITION_X), value 700"),
            ("t", 3, 53, 700))
        self.assertEqual(p.feed("p Event: time 1797495727.123456, type 3 (EV_ABS), code 26 (ABS_TILT_X), value -2200"),
                         ("p", 3, 26, -2200))
        self.assertEqual(p.feed("p Event: time 1797495727.123456, -------------- SYN_REPORT ------------"),
                         ("p", 0, 0, 0))

    def test_other_lines_become_messages(self):
        p = EvtestParser()
        self.assertIsNone(p.feed("ssh: connect to host 10.11.99.1 port 22: Host is down"))
        self.assertIn("ssh: connect to host 10.11.99.1 port 22: Host is down", p.messages)


if __name__ == "__main__":
    unittest.main()
