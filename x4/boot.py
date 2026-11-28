# Let code.py save the downloaded pages to flash while the web workflow can
# still edit files. Both writing at the same moment could corrupt a file, so
# don't edit files from the browser while a paper is downloading.
import storage

try:
    storage.remount("/", readonly=False, disable_concurrent_write_protection=True)
except Exception as exc:  # keep booting even if this fails
    print("remount failed:", exc)
