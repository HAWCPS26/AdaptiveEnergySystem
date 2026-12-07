# /// script
# requires-python = ">=3.10"
# dependencies = [
#   "asyncua==2.1.0",
# ]
# ///
"""Run all deferrable-load tests using the dependencies declared above."""

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

if __name__ == "__main__":
    suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    raise SystemExit(not result.wasSuccessful())
