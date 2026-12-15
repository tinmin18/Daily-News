# The Report - Xteink X4.
# Downloads run in a small separate step (fetch) on a fresh restart, so the secure
# connection has all the memory it needs; everything else is the reader (report).
import os

try:
    with open("/paper/fetch.flag") as f:
        job = f.read()
    os.remove("/paper/fetch.flag")
except OSError:
    job = None

if job:
    import fetch
    fetch.run(job)
else:
    import report  # noqa: F401
