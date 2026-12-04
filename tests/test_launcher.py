import unittest
from unittest.mock import patch

import launcher


class ExecutablePathTests(unittest.TestCase):
    @patch.object(launcher.platform, "system", return_value="Windows")
    @patch.object(launcher.platform, "machine", return_value="AMD64")
    def test_selects_windows_executable(self, _machine, _system):
        self.assertEqual(
            launcher.executable_path(launcher.Path("install")),
            launcher.Path("install/AiBuddy.exe"),
        )

    @patch.object(launcher.platform, "system", return_value="Linux")
    @patch.object(launcher.platform, "machine", return_value="x86_64")
    def test_selects_linux_executable(self, _machine, _system):
        self.assertEqual(
            launcher.executable_path(launcher.Path("install")),
            launcher.Path("install/ai-buddy"),
        )

    @patch.object(launcher.platform, "system", return_value="Darwin")
    @patch.object(launcher.platform, "machine", return_value="x86_64")
    def test_rejects_unsupported_operating_system(self, _machine, _system):
        with self.assertRaisesRegex(RuntimeError, "does not support Darwin"):
            launcher.executable_path(launcher.Path("install"))

    @patch.object(launcher.platform, "system", return_value="Linux")
    @patch.object(launcher.platform, "machine", return_value="aarch64")
    def test_rejects_unsupported_architecture(self, _machine, _system):
        with self.assertRaisesRegex(RuntimeError, "does not support the aarch64"):
            launcher.executable_path(launcher.Path("install"))


if __name__ == "__main__":
    unittest.main()
