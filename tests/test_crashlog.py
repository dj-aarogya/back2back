"""Absturz-Mitschrift: ein echter Absturz in einem eigenen Prozess."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

import crashlog

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class CrashLog(unittest.TestCase):
    def run_python(self, code, folder):
        return subprocess.run([sys.executable, "-c", f"import crashlog; print(crashlog.start({folder!r}, 'GTK x'), flush=True)\n" + code],
                              cwd=ROOT, capture_output=True, text=True, timeout=30)

    def test_crash(self):
        with tempfile.TemporaryDirectory() as folder:
            old = os.path.join(folder, crashlog.OLD_NAME)
            self.assertEqual(self.run_python("", folder).stdout.strip(), "None")            # normal beendet
            done = self.run_python("import faulthandler\ndef klick(): faulthandler._sigsegv()\nklick()", folder)
            self.assertNotEqual(done.returncode, 0)
            self.assertEqual(done.stdout.strip(), "None")
            self.assertEqual(self.run_python("", folder).stdout.strip(), old)               # nach dem Absturz
            with open(old, encoding="utf-8") as file:
                text = file.read()
            self.assertIn("GTK x", text)
            self.assertIn("in klick", text)
            self.assertEqual(self.run_python("", folder).stdout.strip(), "None")            # nur einmal melden

    def test_hang(self):
        with tempfile.TemporaryDirectory() as folder:
            self.run_python("import time; crashlog.HANG = 0.2\nfor _ in range(4): crashlog.alive(); time.sleep(0.05)",
                            folder)
            self.assertEqual(self.run_python("", folder).stdout.strip(), "None")            # lief durch
            self.run_python("import time; crashlog.HANG = 0.2; crashlog.alive()\n"
                            "def sichern(): time.sleep(0.8)\nsichern()", folder)
            old = os.path.join(folder, crashlog.OLD_NAME)
            self.assertEqual(self.run_python("", folder).stdout.strip(), old)
            with open(old, encoding="utf-8") as file:
                self.assertIn("in sichern", file.read())

    @unittest.skipUnless(sys.platform == "linux" and shutil.which("gdb"), "braucht gdb")
    def test_native_trace(self):
        with tempfile.TemporaryDirectory() as folder:
            self.run_python("import time; crashlog.NATIVE_AFTER = 0.3; crashlog.alive(); time.sleep(3)\n"
                            "import threading; [t.join(20) for t in threading.enumerate() if t is not threading.main_thread()]",
                            folder)
            with open(os.path.join(folder, crashlog.NAME), encoding="utf-8") as file:
                self.assertRegex(file.read(), r"#0 .*(sleep|poll|futex|wait)")


if __name__ == "__main__":
    unittest.main()
