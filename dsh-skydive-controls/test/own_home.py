"""Import this first in every test that loads the bar or the session: settings and memory go to a folder of their own.

Without it the tests write their sentences into the user's real memory, which keeps only the last 20 tasks.
"""
import atexit
import os
import shutil
import tempfile

HOME = os.environ['DSH_SKYDIVE_HOME'] = tempfile.mkdtemp(prefix='skydive-test-')
atexit.register(shutil.rmtree, HOME, ignore_errors=True)
