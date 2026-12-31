"""A client of the OpenOrange API, with no host execution authority."""

import time

__version__ = "1.126.105"
# When this process started, in microseconds, before its imports: on a busy computer they take seconds. A session hook's
# report is ordered by it (hooks.cli), so a hook that Codex started first but that imported slower is not taken as newer.
STARTED = time.time_ns() // 1000
