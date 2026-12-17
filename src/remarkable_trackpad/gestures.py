"""Native pinch-to-zoom and rotate gestures, as a Mac trackpad sends them.

These use WindowServer's private gesture event type and field numbers; none of this
is public API. The numbers come from reverse-engineering shared by Mac Mouse Fix and
others, and work on macOS 26 and 27.

Phases: 1 began, 2 changed, 4 ended, 8 cancelled.
magnify amount: relative change per event, e.g. +0.02 means 2% bigger.
rotate degrees: relative change per event, counter-clockwise positive.
"""

import Quartz as Q

TYPE_GESTURE = 29     # kCGSEventGesture
F_EVENT_TYPE = 55
F_HID_TYPE = 110
F_ZOOM = 113
F_ROTATION = 114
F_PHASE = 132
HID_ROTATION, HID_ZOOM = 5, 8


def _gesture(hid_type, phase, field, value):
    ev = Q.CGEventCreate(None)
    Q.CGEventSetType(ev, TYPE_GESTURE)
    Q.CGEventSetIntegerValueField(ev, F_EVENT_TYPE, TYPE_GESTURE)
    Q.CGEventSetIntegerValueField(ev, F_HID_TYPE, hid_type)
    Q.CGEventSetIntegerValueField(ev, F_PHASE, phase)
    Q.CGEventSetDoubleValueField(ev, field, value)
    Q.CGEventPost(Q.kCGSessionEventTap, ev)


def magnify(phase, amount=0.0):
    _gesture(HID_ZOOM, phase, F_ZOOM, amount)


def rotate(phase, degrees=0.0):
    _gesture(HID_ROTATION, phase, F_ROTATION, degrees)
