# remarkable-trackpad

Use a reMarkable tablet as a Mac trackpad and drawing tablet. Plug it in over USB:

- **The pen works like a graphics-tablet pen.** It has pressure, tilt and the eraser end, hovers to move the pointer, and touches down to click and draw. Drawing apps get pressure-sensitive strokes, and web pages see a real pen (`pointerType: "pen"`).
- **The touchscreen works like a multi-touch trackpad.** You get tap to click, two-finger scrolling with momentum, two-finger tap to right-click, native pinch-to-zoom and rotate, and three-finger swipes for Mission Control.

It runs in the background. When you plug the tablet in, it takes over the pen and touchscreen so the tablet's own interface stops reacting. When you unplug, the tablet gets them back.

## Gestures

| On the tablet                     | On the Mac                                          |
| --------------------------------- | --------------------------------------------------- |
| Pen hovering                      | Moves the pointer to that spot                      |
| Pen touching                      | Click, drag, draw (with pressure and tilt)          |
| Eraser end                        | The eraser, in apps that support one                |
| One finger                        | Moves the pointer, like a trackpad                  |
| Tap                               | Click (tap twice to double-click)                   |
| Two fingers                       | Scroll, with momentum                               |
| Two-finger tap                    | Right-click                                         |
| Pinch                             | Zoom                                                |
| Twist two fingers                 | Rotate                                              |
| Three fingers up / down           | Mission Control / App Exposé                        |
| Three fingers left / right        | Switch Space                                        |
| Four-finger tap                   | Give the tablet its pen and touchscreen back, or take them again |

Scrolling follows your Mac's natural scrolling setting. Double-click timing follows its double-click speed. Touches are ignored while the pen is on the screen, so you can rest your hand while drawing.

## Requirements

- macOS. Developed on macOS 27.
- A reMarkable 2, connected by USB. Other models may work but haven't been tested.
- Python 3.10 or newer.
- SSH access to the tablet. Its root password is at the bottom of Copyrights and licenses in the tablet's settings (under Help or About, depending on the software version).

## Setup

1. Give the tablet an SSH key, so that no password is needed:

   ```sh
   ssh-keygen -t ed25519 -f ~/.ssh/remarkable -N ""
   ssh-copy-id -i ~/.ssh/remarkable root@10.11.99.1
   ```

2. Install it:

   ```sh
   pipx install git+https://github.com/zsrobinson/remarkable-trackpad
   ```

3. Try it in a terminal, with the tablet plugged in:

   ```sh
   remarkable-trackpad --ssh-key ~/.ssh/remarkable
   ```

   macOS asks you to allow your terminal to control the computer, under System Settings > Privacy & Security > Accessibility.

4. Once it works, run it in the background from now on:

   ```sh
   remarkable-trackpad install --ssh-key ~/.ssh/remarkable
   ```

   It starts at login and waits for the tablet. In the background it runs as Python rather than as your terminal, so macOS asks again. This time allow the Python executable that `install` prints.

To check on it, run `remarkable-trackpad status`. To remove it, run `remarkable-trackpad uninstall`.

## Options

`install` takes the same options as `run`. To change them, run `install` again.

| Option | What it does |
| --- | --- |
| `--ssh-key FILE` | SSH key for the tablet |
| `--address ADDR` | Tablet's address. The default is `10.11.99.1`, the USB connection. A Wi-Fi address works too, with more lag. |
| `--orientation {left,right,top,bottom}` | How the tablet is turned. These are the same values as [remarkable_mouse](https://github.com/evidlo/remarkable_mouse). If the pen moves the wrong way, try another one. |
| `--mode {fit,fill,stretch}` | How the tablet maps to the display. `fit` (the default) keeps its shape and fits it inside the display. `fill` keeps its shape and covers the display. `stretch` covers the display exactly. |
| `--display N` | Which display the pen maps to. `0` is the main display. |
| `--speed`, `--accel` | Pointer speed and acceleration for the touchscreen |
| `--scroll`, `--zoom` | Scroll speed and pinch-to-zoom sensitivity |
| `--tap-drag` | Tap, then touch again and move, to drag |
| `--no-grab` | Let the tablet's own interface keep reacting to the pen and touch too |
| `--no-notify` | Don't show notifications |
| `-v`, `--trace FILE` | Log every touch, and record every touch frame and every event sent to macOS, for troubleshooting |

## How it works

Over SSH, the tablet runs `evtest`, which ships with its system, for the pen and the touchscreen. `evtest --grab` gives this program exclusive use of them.

So that a grab can't outlive the connection, the Mac sends a heartbeat every second. If three seconds pass without one, the tablet-side script exits and the tablet gets its input back. That covers quitting, crashing and pulling the cable.

On the Mac, the pen becomes tablet proximity and tablet-point mouse events, the same kinds a graphics tablet's driver sends. The touchscreen goes through a gesture recognizer (`touch.py`). That produces pointer moves, clicks, continuous scroll events with momentum phases, and the private gesture events macOS uses for trackpad pinch and rotate.

## Limitations

- Three-finger swipes press Mission Control's keyboard shortcuts (Control-arrow keys), so the animation doesn't follow your fingers. Those shortcuts must be turned on, as they are by default, under System Settings > Keyboard > Keyboard Shortcuts > Mission Control.
- Pinch and rotate use undocumented macOS events. A future macOS update could break them.
- There's no click you can feel, no force click, and no haptics.

## Thanks

[remarkable_mouse](https://github.com/evidlo/remarkable_mouse) showed the way, and its pen orientation conventions are kept here. The gesture event fields come from reverse-engineering shared by [Mac Mouse Fix](https://github.com/noah-nuebling/mac-mouse-fix) and others.

## License

MIT
