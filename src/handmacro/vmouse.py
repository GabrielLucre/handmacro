"""Virtual mouse via uinput, used for clicks and scroll (Hyprland has no click dispatcher)."""

import logging
import time

log = logging.getLogger(__name__)

UINPUT_HINT = (
    "sem permissão em /dev/uinput. Rode uma vez:\n"
    "  sudo cp ~/Projects/handmacro/udev/60-handmacro-uinput.rules /etc/udev/rules.d/ && "
    "echo uinput | sudo tee /etc/modules-load.d/uinput.conf && sudo modprobe uinput && "
    "sudo udevadm control --reload && sudo udevadm trigger --sysname-match=uinput"
)


class VirtualMouse:
    def __init__(self):
        self._ui = None
        self._failed = False
        self._hires_acc = 0

    def ensure(self) -> bool:
        if self._ui or self._failed:
            return self._ui is not None
        try:
            from evdev import UInput, UInputError, ecodes as e

            self._ui = UInput(
                {
                    e.EV_KEY: [e.BTN_LEFT, e.BTN_RIGHT, e.BTN_MIDDLE],
                    e.EV_REL: [e.REL_X, e.REL_Y, e.REL_WHEEL, e.REL_WHEEL_HI_RES],
                },
                name="handmacro-mouse",
            )
            time.sleep(0.3)  # let libinput pick up the new device before the first event
        except (UInputError, OSError) as exc:
            self._failed = True
            log.error("mouse virtual indisponível (%s): %s", exc, UINPUT_HINT)
        return self._ui is not None

    def click(self, button: str = "left", count: int = 1) -> None:
        if not self.ensure():
            return
        from evdev import ecodes as e

        code = {"left": e.BTN_LEFT, "right": e.BTN_RIGHT, "middle": e.BTN_MIDDLE}[button]
        for i in range(count):
            self._ui.write(e.EV_KEY, code, 1)
            self._ui.syn()
            self._ui.write(e.EV_KEY, code, 0)
            self._ui.syn()
            if i + 1 < count:
                time.sleep(0.06)

    def scroll(self, notches: int) -> None:
        if not self.ensure():
            return
        from evdev import ecodes as e

        self._ui.write(e.EV_REL, e.REL_WHEEL, notches)
        self._ui.syn()

    def scroll_smooth(self, units: int) -> None:
        """High-resolution scroll; 120 units = one notch. Also emits classic notches for old apps."""
        if not units or not self.ensure():
            return
        from evdev import ecodes as e

        self._ui.write(e.EV_REL, e.REL_WHEEL_HI_RES, units)
        self._hires_acc += units
        notches = int(self._hires_acc / 120)
        if notches:
            self._ui.write(e.EV_REL, e.REL_WHEEL, notches)
            self._hires_acc -= notches * 120
        self._ui.syn()

    def close(self) -> None:
        if self._ui:
            self._ui.close()
            self._ui = None
