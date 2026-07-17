import os
import sys
import time

HEARTBEAT_FILE = "/tmp/dark-studio-worker-heartbeat"
MAX_AGE_SECONDS = 30

try:
    mtime = os.path.getmtime(HEARTBEAT_FILE)
    age = time.time() - mtime
    if age <= MAX_AGE_SECONDS:
        sys.exit(0)
    else:
        print(f"Heartbeat file age {age:.0f}s exceeds limit {MAX_AGE_SECONDS}s", file=sys.stderr)
        sys.exit(1)
except FileNotFoundError:
    print(f"Heartbeat file not found: {HEARTBEAT_FILE}", file=sys.stderr)
    sys.exit(1)
