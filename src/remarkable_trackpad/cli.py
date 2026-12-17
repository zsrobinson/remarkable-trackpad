"""Command line: run in the foreground, or install as a background service."""

import argparse
import os
import plistlib
import subprocess
import sys
import time
from pathlib import Path

from . import __version__
from .pen import MODES, ORIENTATIONS
from .touch import TouchSettings

LABEL = "local.remarkable-trackpad"
PLIST = Path.home() / "Library/LaunchAgents" / f"{LABEL}.plist"
LOG = Path.home() / "Library/Logs/remarkable-trackpad.log"

DESCRIPTION = """\
Use a reMarkable tablet as a Mac trackpad and drawing tablet, over USB.

Without a command it runs in this terminal. "install" runs it in the background
instead: it starts at login, takes over the tablet whenever it's plugged in, and
lets go when it's unplugged. Options for "install" are the same as for "run".
"""


def add_run_options(p):
    c = p.add_argument_group("connection")
    c.add_argument("--address", default="10.11.99.1",
                   help="tablet's address (default: %(default)s, the USB connection)")
    c.add_argument("--ssh-key", metavar="FILE", help="SSH private key for the tablet "
                   "(default: whatever ssh would use)")
    c.add_argument("--no-grab", dest="grab", action="store_false",
                   help="leave the tablet's own interface responding to the pen and touch too")
    c.add_argument("--no-notify", dest="notify", action="store_false",
                   help="don't show a notification on connecting or switching")

    pen = p.add_argument_group("pen")
    pen.add_argument("--orientation", choices=ORIENTATIONS, default="left",
                     help="how the tablet is turned, as in remarkable_mouse (default: %(default)s)")
    pen.add_argument("--mode", choices=MODES, default="fit",
                     help="fit: the whole tablet maps inside the display; fill: the tablet "
                     "covers the display; stretch: both (default: %(default)s)")
    pen.add_argument("--display", type=int, default=0,
                     help="display to draw on, 0 being the main display (default: %(default)s)")

    d = TouchSettings()
    t = p.add_argument_group("trackpad")
    t.add_argument("--speed", type=float, default=d.speed, help="pointer speed (default: %(default)s)")
    t.add_argument("--accel", type=float, default=d.accel,
                   help="pointer acceleration (default: %(default)s)")
    t.add_argument("--scroll", type=float, default=d.scroll, help="scroll speed (default: %(default)s)")
    t.add_argument("--zoom", type=float, default=d.zoom,
                   help="pinch-to-zoom sensitivity (default: %(default)s)")
    t.add_argument("--tap-drag", action="store_true", help="tap, then touch again and move, to drag")

    g = p.add_argument_group("troubleshooting")
    g.add_argument("-v", "--verbose", action="store_true", help="log every touch")
    g.add_argument("--trace", metavar="FILE",
                   help="record every touch frame and every event sent to macOS, as JSON lines")


def parser():
    p = argparse.ArgumentParser(prog="remarkable-trackpad", description=DESCRIPTION,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = p.add_subparsers(dest="command", metavar="command")
    add_run_options(sub.add_parser("run", help="run in this terminal"))
    add_run_options(sub.add_parser("install", help="run in the background, starting at login"))
    sub.add_parser("uninstall", help="stop running in the background")
    sub.add_parser("status", help="show the background service's state and recent log")
    return p


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (argv[0].startswith("-") and argv[0] not in ("-h", "--help", "--version")):
        argv.insert(0, "run")
    opts = parser().parse_args(argv)

    if opts.command == "run":
        from .app import App
        opts.touch = TouchSettings(opts.speed, opts.accel, opts.scroll, opts.zoom, opts.tap_drag)
        if opts.ssh_key:
            opts.ssh_key = os.path.expanduser(opts.ssh_key)
        try:
            App(opts).run()
        except KeyboardInterrupt:
            pass
    elif opts.command == "install":
        install(argv[1:])
    elif opts.command == "uninstall":
        uninstall()
    elif opts.command == "status":
        status()


def _launchctl(*args):
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def _domain():
    return f"gui/{os.getuid()}"


def install(run_args):
    # store absolute paths: the service doesn't start in this directory
    args = []
    it = iter(run_args)
    for a in it:
        if a in ("--ssh-key", "--trace"):
            args += [a, os.path.abspath(os.path.expanduser(next(it)))]
        elif a.startswith(("--ssh-key=", "--trace=")):
            k, _, v = a.partition("=")
            args.append(f"{k}={os.path.abspath(os.path.expanduser(v))}")
        else:
            args.append(a)

    PLIST.parent.mkdir(parents=True, exist_ok=True)
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(PLIST, "wb") as f:
        plistlib.dump({
            "Label": LABEL,
            "ProgramArguments": [sys.executable, "-m", "remarkable_trackpad", "run", *args],
            "RunAtLoad": True,
            "KeepAlive": True,
            "ThrottleInterval": 10,
            "ProcessType": "Interactive",   # input handling: don't let macOS slow it down
            "StandardOutPath": str(LOG),
            "StandardErrorPath": str(LOG),
        }, f)
    _launchctl("bootout", f"{_domain()}/{LABEL}")
    for _ in range(20):   # bootout finishes in the background: wait for the old one to go
        done = _launchctl("bootstrap", _domain(), str(PLIST))
        if done.returncode == 0:
            break
        time.sleep(0.5)
    if done.returncode != 0:
        sys.exit(f"launchctl couldn't start the service: {done.stderr.strip()}")
    print(f"""Installed. It runs in the background from now on, and takes over the tablet
whenever it's plugged in.

One more step: macOS has to allow it to control the computer. If it hasn't asked
already, open System Settings > Privacy & Security > Accessibility and turn on
  {os.path.realpath(sys.executable)}
(use + to add it if it isn't listed). Then check on it with:
  remarkable-trackpad status""")


def uninstall():
    _launchctl("bootout", f"{_domain()}/{LABEL}")
    if PLIST.exists():
        PLIST.unlink()
        print("Uninstalled: it no longer runs in the background.")
    else:
        print("It wasn't installed.")


def status():
    if not PLIST.exists():
        print("Not installed as a background service (see: remarkable-trackpad install).")
    else:
        info = _launchctl("print", f"{_domain()}/{LABEL}").stdout
        fields = dict(line.strip().split(" = ", 1) for line in info.splitlines()
                      if " = " in line and line.startswith("\t") and not line.startswith("\t\t"))
        state = fields.get("state", "not loaded")
        pid = fields.get("pid")
        print(f"Background service: {state}" + (f" (pid {pid})" if pid else ""))
        args = plistlib.loads(PLIST.read_bytes())["ProgramArguments"]
        print("Options: " + (" ".join(args[4:]) or "(defaults)"))
    if LOG.exists():
        print(f"\nRecent log ({LOG}):")
        lines = LOG.read_text(errors="replace").splitlines()
        print("\n".join(lines[-15:]))
