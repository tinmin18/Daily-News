# Runs only when CircuitPython starts in safe mode.
# The X4 shouldn't sit on a safe-mode screen until it's plugged into a computer, so restart
# normally whatever the reason. A counter stops a crash loop: after 3 restarts in a row
# without The Report starting up, it stays in safe mode so it can be looked at.
import time

import microcontroller

try:
    import supervisor
    reason = str(supervisor.runtime.safe_mode_reason)
except Exception:
    reason = "?"
print("safe mode:", reason)

count = 0
try:
    nvm = microcontroller.nvm
    if nvm[0] == 0xA5:
        count = nvm[1]
    count += 1
    nvm[0:2] = bytes([0xA5, min(count, 250)])
    r = reason.split(".")[-1].encode()[:20]
    nvm[2:24] = bytes([len(r)]) + b"\x00" + r + b"\x00" * (20 - len(r))
except Exception as exc:
    print("nvm:", exc)

if count <= 3:
    time.sleep(1.5)     # give a held button time to be let go
    microcontroller.on_next_reset(microcontroller.RunMode.NORMAL)
    microcontroller.reset()
