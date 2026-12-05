import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from chromebook_device_probe import probe_linux_device


class ChromebookDeviceProbeTests(unittest.TestCase):
    def test_reads_lenovo_identity_cpu_and_chromeos_hwid_without_modifying_device(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dmi = root / "sys" / "class" / "dmi" / "id"
            dmi.mkdir(parents=True)
            (dmi / "sys_vendor").write_text("LENOVO\n", encoding="utf-8")
            (dmi / "product_name").write_text("100e Chromebook\n", encoding="utf-8")
            (dmi / "board_name").write_text("board-identifier\n", encoding="utf-8")
            proc = root / "proc"
            proc.mkdir()
            (proc / "cpuinfo").write_text(
                "processor: 0\nmodel name: AMD A4-9120C\n",
                encoding="utf-8",
            )
            runner = Mock(
                return_value=subprocess.CompletedProcess(
                    args=["crossystem", "hwid"],
                    returncode=0,
                    stdout="LENOVO_BOARD HWID\n",
                    stderr="",
                )
            )

            report = probe_linux_device(
                sys_root=root / "sys",
                proc_root=proc,
                root=root,
                environment={},
                executable_finder=lambda _: "crossystem",
                command_runner=runner,
            )

        self.assertEqual(report.system_vendor, "LENOVO")
        self.assertEqual(report.product_name, "100e Chromebook")
        self.assertEqual(report.board_name, "board-identifier")
        self.assertEqual(report.cpu_model, "AMD A4-9120C")
        self.assertEqual(report.chromeos_hwid, "LENOVO_BOARD HWID")
        self.assertTrue(report.identity_observed)
        runner.assert_called_once()

    def test_marks_container_context_and_does_not_infer_host_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ".dockerenv").touch()
            proc = root / "proc"
            proc.mkdir()

            report = probe_linux_device(
                sys_root=root / "sys",
                proc_root=proc,
                root=root,
                environment={},
                executable_finder=lambda _: None,
            )

        self.assertIn("Docker marker", report.container_indicators)
        self.assertFalse(report.identity_observed)
        self.assertIsNone(report.product_name)
        self.assertIsNone(report.board_name)

    def test_ignores_placeholder_dmi_values_and_reports_crossystem_errors(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            dmi = root / "sys" / "class" / "dmi" / "id"
            dmi.mkdir(parents=True)
            (dmi / "product_name").write_text("To be filled by O.E.M.\n", encoding="utf-8")
            proc = root / "proc"
            proc.mkdir()
            runner = Mock(
                return_value=subprocess.CompletedProcess(
                    args=["crossystem", "hwid"],
                    returncode=1,
                    stdout="",
                    stderr="unavailable",
                )
            )

            report = probe_linux_device(
                sys_root=root / "sys",
                proc_root=proc,
                root=root,
                environment={},
                executable_finder=lambda _: "crossystem",
                command_runner=runner,
            )

        self.assertIsNone(report.product_name)
        self.assertFalse(report.identity_observed)
        self.assertIn("crossystem did not provide a Chromebook HWID.", report.read_errors)


if __name__ == "__main__":
    unittest.main()
