"""Run production stdin as-is, giving only that module a virtual monotonic clock."""

import builtins
import os
import sys
from pathlib import Path
from types import SimpleNamespace

clock = Path(os.environ["FAKE_SERVICE"]) / "clock"

def now():
    return float(clock.read_text()) if clock.exists() else 0.0

def sleep(seconds):
    assert 0 <= seconds <= 30, "poll interval out of bounds"
    clock.write_text(str(now() + seconds))

def isolated_import(name, *args, **kwargs):
    if name == "time":
        return SimpleNamespace(monotonic=now, sleep=sleep)
    return builtins.__import__(name, *args, **kwargs)

# Subprocesses and modules such as subprocess keep using the real Python clock.
exec(compile(sys.stdin.read(), "<npm-release-consumer>", "exec"), {
    "__name__": "__main__", "__builtins__": {**vars(builtins), "__import__": isolated_import},
})
