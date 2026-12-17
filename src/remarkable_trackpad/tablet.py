"""Talking to the tablet over SSH: finding its input devices and streaming their events.

The tablet runs ``evtest`` (it ships with the reMarkable's OS) for the pen and the
touchscreen, which prints each input event as a line of text. ``evtest --grab`` takes
the devices for itself, so the tablet's own interface stops reacting while the Mac is
in control.

A grab must never outlive the Mac's interest in it, or the tablet stays unresponsive.
So the Mac sends a heartbeat line every second, and the tablet-side script kills
evtest (releasing the grab) once three seconds pass without one: that covers a
clean exit, a crash and a pulled cable alike.
"""

import re
import socket
import subprocess
import threading
from dataclasses import dataclass, field

HEARTBEAT_SECONDS = 1
REMOTE_TIMEOUT_SECONDS = 3

BTN_TOOL_PEN = 320
ABS_MT_POSITION_X = 53

_EVENT = re.compile(r"type (\d+) \(\w+\), code (\d+) \([^)]*\), value (-?\d+)")
_CODE = re.compile(r"^\s+Event code (\d+) \((\w+)\)")
_MAX = re.compile(r"^\s+Max\s+(-?\d+)")


class TabletError(Exception):
    pass


@dataclass
class Device:
    path: str
    name: str
    vendor: int = 0
    product: int = 0


@dataclass
class Devices:
    pen: Device
    touch: Device
    machine: str = ""
    model: str = ""


@dataclass
class Connection:
    address: str = "10.11.99.1"
    user: str = "root"
    key: str = None
    ssh_options: list = field(default_factory=list)

    def command(self, remote, *extra):
        cmd = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=5",
               "-o", "ServerAliveInterval=2", "-o", "ServerAliveCountMax=3"]
        if self.key:
            cmd += ["-i", self.key, "-o", "IdentitiesOnly=yes"]
        cmd += [*self.ssh_options, *extra, f"{self.user}@{self.address}", remote]
        return cmd

    def run(self, remote, timeout=15):
        try:
            done = subprocess.run(self.command(remote), capture_output=True, text=True,
                                  timeout=timeout, stdin=subprocess.DEVNULL)
        except subprocess.TimeoutExpired:
            raise TabletError(f"no answer from {self.address} over SSH")
        if done.returncode != 0:
            raise TabletError((done.stderr.strip() or f"ssh exited with {done.returncode}")
                              .splitlines()[-1])
        return done.stdout

    def reachable(self, port=22, timeout=1.0):
        try:
            with socket.create_connection((self.address, port), timeout=timeout):
                return True
        except OSError:
            return False


def _bits(words, word_bits):
    """Set bits of a bitmap as /proc/bus/input/devices prints it (most significant word first)."""
    out = set()
    for i, word in enumerate(reversed(words.split())):
        value = int(word, 16)
        for b in range(word_bits):
            if value >> b & 1:
                out.add(i * word_bits + b)
    return out


def parse_devices(text, machine=""):
    """Pick the pen and the touchscreen out of /proc/bus/input/devices."""
    word_bits = 64 if "64" in machine else 32
    pen = touch = None
    for block in text.strip().split("\n\n"):
        info = {}
        for line in block.splitlines():
            kind, _, rest = line.partition(": ")
            if kind == "N":
                info["name"] = rest.partition("=")[2].strip('"')
            elif kind == "H":
                info["event"] = next((h for h in rest.partition("=")[2].split()
                                      if h.startswith("event")), None)
            elif kind == "I":
                ids = dict(p.split("=") for p in rest.split() if "=" in p)
                info["vendor"] = int(ids.get("Vendor", "0"), 16)
                info["product"] = int(ids.get("Product", "0"), 16)
            elif kind == "B":
                key, _, words = rest.partition("=")
                info[key] = _bits(words, word_bits)
        if not info.get("event"):
            continue
        dev = Device(f"/dev/input/{info['event']}", info.get("name", ""),
                     info.get("vendor", 0), info.get("product", 0))
        if pen is None and BTN_TOOL_PEN in info.get("KEY", ()):
            pen = dev
        elif touch is None and ABS_MT_POSITION_X in info.get("ABS", ()):
            touch = dev
    return pen, touch


def find_devices(conn):
    text = conn.run("uname -m; cat /proc/device-tree/model 2>/dev/null; echo; "
                    "echo ===; cat /proc/bus/input/devices")
    head, _, devices = text.partition("===\n")
    lines = head.strip().splitlines()
    machine = lines[0].strip() if lines else ""
    model = lines[1].strip().strip("\x00") if len(lines) > 1 else ""
    pen, touch = parse_devices(devices, machine)
    if not pen or not touch:
        raise TabletError("couldn't find the pen and touchscreen among the tablet's input devices")
    return Devices(pen, touch, machine, model)


def remote_script(devices, grab):
    flag = "--grab " if grab else ""
    return f"""
trap 'trap - EXIT; kill 0 2>/dev/null' EXIT INT TERM HUP
evtest {flag}{devices.pen.path} 2>&1 | awk '{{print "p " $0; fflush()}}' &
evtest {flag}{devices.touch.path} 2>&1 | awk '{{print "t " $0; fflush()}}' &
while read -t {REMOTE_TIMEOUT_SECONDS} _; do :; done
"""


class EvtestParser:
    """Reads the lines the tablet-side script prints ("p ..." for the pen, "t ..." for touch).

    ``feed(line)`` returns (source, type, code, value) for an input event, else None.
    Along the way it collects each device's axis maximums from evtest's header into
    ``ranges[source]`` (code -> max), and anything else worth reporting into ``messages``.
    """

    def __init__(self):
        self.ranges = {"p": {}, "t": {}}
        self.messages = []
        self._code = {"p": None, "t": None}

    def feed(self, line):
        source, _, rest = line.partition(" ")
        if source not in ("p", "t") or line[1:2] != " ":
            if line.strip():
                self.messages.append(line.strip())
            return None
        if rest.startswith("Event: "):
            if "SYN_REPORT" in rest:
                return source, 0, 0, 0
            m = _EVENT.search(rest)
            return (source, int(m[1]), int(m[2]), int(m[3])) if m else None
        # the header evtest prints first: remember each axis's maximum
        m = _CODE.match(rest)
        if m:
            self._code[source] = int(m[1])
            return None
        m = _MAX.match(rest)
        if m and self._code[source] is not None:
            self.ranges[source][self._code[source]] = int(m[1])
            return None
        if any(w in rest.lower() for w in ("grab", "error", "no such", "not found")):
            self.messages.append(rest.strip())
        return None


class Stream:
    """A running SSH session streaming pen and touch events.

    Iterate it for (source, type, code, value), where source is "p" or "t". Iteration
    ends when the connection does. ``ranges[source]`` fills in with each device's
    maximum values (code -> max) as evtest prints them.
    """

    def __init__(self, conn, devices, grab=True):
        self.parser = EvtestParser()
        self.ranges = self.parser.ranges
        self.messages = self.parser.messages
        self.closed = False
        self.proc = subprocess.Popen(
            conn.command(remote_script(devices, grab)),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            bufsize=0,
        )
        self._stop = threading.Event()
        threading.Thread(target=self._heartbeat, daemon=True).start()

    def _heartbeat(self):
        while not self._stop.wait(HEARTBEAT_SECONDS):
            try:
                self.proc.stdin.write(b"\n")
                self.proc.stdin.flush()
            except (BrokenPipeError, OSError, ValueError):
                return

    def __iter__(self):
        for raw in self.proc.stdout:
            event = self.parser.feed(raw.decode(errors="replace").rstrip("\n"))
            if event:
                yield event

    def close(self):
        if self.closed:
            return
        self.closed = True
        self._stop.set()
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.proc.terminate()
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
