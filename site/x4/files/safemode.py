# Runs only when CircuitPython starts in safe mode.
# On the X4 the Power button doubles as CircuitPython's "boot button", so holding Power a
# moment too long while waking lands in safe mode. If that's the reason, just restart normally.
# Any other reason (a real crash, low power) stays in safe mode so it can be looked at.
import microcontroller
import supervisor

if supervisor.runtime.safe_mode_reason == supervisor.SafeModeReason.USER:
    microcontroller.on_next_reset(microcontroller.RunMode.NORMAL)
    microcontroller.reset()
