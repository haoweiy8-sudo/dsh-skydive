"""Tests that start Excel at the same moment could take each other's: one start at a time, for all live tests on this computer."""
import os
from pathlib import Path
import tempfile
import time

LOCK = Path(tempfile.gettempdir()) / 'skydive-test-starts-office'


def one_at_a_time(create):
    """``com.create`` so that only one test starts a program at any time."""
    def alone(program):
        while True:
            try:
                os.close(os.open(LOCK, os.O_CREAT | os.O_EXCL))
                break
            except FileExistsError:
                try:
                    if time.time() - LOCK.stat().st_mtime > 60:  # of a test that was ended
                        LOCK.unlink(missing_ok=True)
                except OSError:
                    pass
                time.sleep(.2)
        try:
            return create(program)
        finally:
            LOCK.unlink(missing_ok=True)
    return alone
