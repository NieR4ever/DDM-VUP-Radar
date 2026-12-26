import subprocess
import sys
import unittest
from pathlib import Path


class OfflineTests(unittest.TestCase):
    def test_plugin(self):
        subprocess.run([sys.executable, '-X', 'utf8', 'check.py'],
                       cwd=Path(__file__).resolve().parents[1], check=True)
