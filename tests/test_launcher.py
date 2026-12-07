import hashlib
import json
import tempfile
import unittest
import zipfile
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

import bundle_launcher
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

    @patch.object(launcher.platform, "system", return_value="Linux")
    @patch.object(launcher.platform, "machine", return_value="aarch64")
    def test_selects_raspberry_pi_executable(self, _machine, _system):
        self.assertEqual(
            launcher.executable_path(launcher.Path("install")),
            launcher.Path("install/ai-buddy"),
        )
        self.assertEqual(
            launcher.launcher_asset_name("Linux", "aarch64"),
            "AI-Buddy-launcher-linux-aarch64.zip",
        )

    @patch.object(launcher.platform, "system", return_value="Darwin")
    @patch.object(launcher.platform, "machine", return_value="x86_64")
    def test_rejects_unsupported_operating_system(self, _machine, _system):
        with self.assertRaisesRegex(RuntimeError, "does not support Darwin"):
            launcher.executable_path(launcher.Path("install"))

    @patch.object(launcher.platform, "system", return_value="Linux")
    @patch.object(launcher.platform, "machine", return_value="armv7l")
    def test_rejects_unsupported_architecture(self, _machine, _system):
        with self.assertRaisesRegex(RuntimeError, "does not support the armv7l"):
            launcher.executable_path(launcher.Path("install"))


class LauncherUpdateTests(unittest.TestCase):
    build_tag = "build-0123456789ab"

    def make_release(self, binary_name, binary, system="Windows", machine=None):
        archive_buffer = BytesIO()
        with zipfile.ZipFile(archive_buffer, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(binary_name, binary)
            archive.writestr(
                launcher.BUILD_INFO_NAME,
                json.dumps({"build_tag": self.build_tag}),
            )
        payload = archive_buffer.getvalue()
        if machine is None:
            machine = "AMD64" if system == "Windows" else "x86_64"
        asset_name = launcher.launcher_asset_name(system, machine)
        release_url = (
            "https://github.com/UsualGothubGeek92735/AutoDesktopAi/releases/download/"
            f"{self.build_tag}/{asset_name}"
        )
        release = {
            "tag_name": self.build_tag,
            "assets": [
                {
                    "name": asset_name,
                    "browser_download_url": release_url,
                    "digest": f"sha256:{hashlib.sha256(payload).hexdigest()}",
                    "size": len(payload),
                }
            ],
        }
        return release, payload

    @patch.object(launcher.platform, "system", return_value="Windows")
    @patch.object(launcher.platform, "machine", return_value="AMD64")
    def test_installs_and_records_the_latest_release(self, _machine, _system):
        with tempfile.TemporaryDirectory() as directory:
            app_dir = Path(directory)
            executable = app_dir / "AiBuddy.exe"
            executable.write_bytes(b"old executable")
            (app_dir / launcher.BUILD_INFO_NAME).write_text(
                json.dumps({"build_tag": "build-aaaaaaaaaaaa"}),
                encoding="utf-8",
            )
            release, payload = self.make_release("AiBuddy.exe", b"new executable")
            with (
                patch.object(launcher, "fetch_latest_release", return_value=release),
                patch.object(launcher, "download_release_asset", return_value=payload),
            ):
                message = launcher.check_for_updates(app_dir, executable)

            self.assertEqual(executable.read_bytes(), b"new executable")
            self.assertEqual(
                json.loads((app_dir / launcher.BUILD_INFO_NAME).read_text())["build_tag"],
                self.build_tag,
            )
            self.assertIn(self.build_tag, message)

    @patch.object(launcher.platform, "system", return_value="Windows")
    @patch.object(launcher.platform, "machine", return_value="AMD64")
    def test_current_release_does_not_download_again(self, _machine, _system):
        with tempfile.TemporaryDirectory() as directory:
            app_dir = Path(directory)
            executable = app_dir / "AiBuddy.exe"
            executable.write_bytes(b"current executable")
            (app_dir / launcher.BUILD_INFO_NAME).write_text(
                json.dumps({"build_tag": self.build_tag}),
                encoding="utf-8",
            )
            with (
                patch.object(
                    launcher,
                    "fetch_latest_release",
                    return_value={"tag_name": self.build_tag},
                ),
                patch.object(launcher, "download_release_asset") as download,
            ):
                self.assertIsNone(launcher.check_for_updates(app_dir, executable))
            download.assert_not_called()

    @patch.object(launcher.platform, "system", return_value="Windows")
    @patch.object(launcher.platform, "machine", return_value="AMD64")
    def test_rejects_bad_checksum_without_replacing_installed_executable(
        self, _machine, _system
    ):
        with tempfile.TemporaryDirectory() as directory:
            app_dir = Path(directory)
            executable = app_dir / "AiBuddy.exe"
            executable.write_bytes(b"old executable")
            release, payload = self.make_release("AiBuddy.exe", b"new executable")
            release["assets"][0]["digest"] = f"sha256:{'0' * 64}"
            with (
                patch.object(launcher, "fetch_latest_release", return_value=release),
                patch.object(
                    launcher.urllib.request,
                    "urlopen",
                    return_value=BytesIO(payload),
                ),
            ):
                with self.assertRaisesRegex(RuntimeError, "SHA-256"):
                    launcher.check_for_updates(app_dir, executable)
            self.assertEqual(executable.read_bytes(), b"old executable")

    def test_refuses_to_download_an_asset_from_an_untrusted_host(self):
        asset = {
            "browser_download_url": "https://example.com/ai-buddy.zip",
            "size": 1,
            "digest": f"sha256:{'0' * 64}",
        }
        with patch.object(launcher.urllib.request, "urlopen") as urlopen:
            with self.assertRaisesRegex(RuntimeError, "not trusted"):
                launcher.download_release_asset(asset)
        urlopen.assert_not_called()

    @patch.object(launcher.platform, "system", return_value="Linux")
    @patch.object(launcher.platform, "machine", return_value="x86_64")
    def test_linux_update_keeps_the_executable_bit(self, _machine, _system):
        with tempfile.TemporaryDirectory() as directory:
            app_dir = Path(directory)
            executable = app_dir / "ai-buddy"
            release, payload = self.make_release("ai-buddy", b"new Linux executable", "Linux")
            with (
                patch.object(launcher, "fetch_latest_release", return_value=release),
                patch.object(launcher, "download_release_asset", return_value=payload),
                patch.object(launcher, "_atomic_write", wraps=launcher._atomic_write) as write,
            ):
                launcher.check_for_updates(app_dir, executable)

            self.assertEqual(executable.read_bytes(), b"new Linux executable")
            self.assertTrue(write.call_args_list[0].args[2] & 0o100)

    @patch.object(launcher.platform, "system", return_value="Linux")
    @patch.object(launcher.platform, "machine", return_value="aarch64")
    def test_installs_raspberry_pi_release_update(self, _machine, _system):
        with tempfile.TemporaryDirectory() as directory:
            app_dir = Path(directory)
            executable = app_dir / "ai-buddy"
            release, payload = self.make_release(
                "ai-buddy",
                b"new Raspberry Pi executable",
                system="Linux",
                machine="aarch64",
            )
            with (
                patch.object(launcher, "fetch_latest_release", return_value=release),
                patch.object(launcher, "download_release_asset", return_value=payload),
            ):
                message = launcher.check_for_updates(app_dir, executable)

            self.assertEqual(executable.read_bytes(), b"new Raspberry Pi executable")
            self.assertIn(self.build_tag, message)

    @patch.object(launcher.platform, "system", return_value="Windows")
    def test_offline_update_check_still_launches_the_installed_app(self, _system):
        with tempfile.TemporaryDirectory() as directory:
            executable = Path(directory) / "AiBuddy.exe"
            executable.write_bytes(b"installed executable")
            with (
                patch.object(launcher, "executable_path", return_value=executable),
                patch.object(
                    launcher,
                    "check_for_updates",
                    side_effect=launcher.urllib.error.URLError("offline"),
                ),
                patch.object(launcher, "show_launcher_status") as show_status,
                patch.object(launcher.subprocess, "call", return_value=0) as call_app,
            ):
                self.assertEqual(launcher.main(), 0)

            show_status.assert_called_once()
            call_app.assert_called_once()


class BundleBuildInfoTests(unittest.TestCase):
    def test_selects_supported_linux_arm64_bundle(self):
        self.assertEqual(
            bundle_launcher.platform_suffix("Linux", "aarch64"),
            "linux-aarch64",
        )

    def test_rejects_unsupported_bundle_architecture(self):
        with self.assertRaisesRegex(RuntimeError, "does not support Linux \\(armv7l\\)"):
            bundle_launcher.platform_suffix("Linux", "armv7l")

    @patch.dict("os.environ", {"GITHUB_SHA": "0123456789abcdef0123456789abcdef01234567"})
    def test_build_tag_matches_the_release_commit_prefix(self):
        self.assertEqual(bundle_launcher.build_tag(), "build-0123456789ab")

    @patch.dict("os.environ", {"GITHUB_SHA": "not-a-commit"})
    def test_build_tag_is_unknown_outside_a_github_build(self):
        self.assertIsNone(bundle_launcher.build_tag())


if __name__ == "__main__":
    unittest.main()
