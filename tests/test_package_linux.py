import io
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import package_linux


def model_archive(entries):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, content in entries:
            archive.writestr(name, content)
    buffer.seek(0)
    return buffer


class AppImageModelPackagingTests(unittest.TestCase):
    def test_extracts_the_expected_model_files(self):
        prefix = package_linux.VOSK_MODEL_NAME
        response = model_archive(
            [
                (f"{prefix}/am/final.mdl", b"model"),
                (f"{prefix}/conf/model.conf", b"config"),
            ]
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            destination = root / prefix
            with (
                patch.object(package_linux, "DIST", root),
                patch.object(package_linux.urllib.request, "urlopen", return_value=response),
            ):
                package_linux.download_and_extract_model(destination)
            self.assertEqual((destination / "am/final.mdl").read_bytes(), b"model")
            self.assertEqual((destination / "conf/model.conf").read_bytes(), b"config")
            self.assertFalse((root / f"{prefix}.zip").exists())

    def test_rejects_archive_path_traversal(self):
        prefix = package_linux.VOSK_MODEL_NAME
        response = model_archive([(f"{prefix}/../../outside", b"unexpected")])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with (
                patch.object(package_linux, "DIST", root),
                patch.object(package_linux.urllib.request, "urlopen", return_value=response),
            ):
                with self.assertRaisesRegex(RuntimeError, "unsafe path"):
                    package_linux.download_and_extract_model(root / prefix)
            self.assertFalse((root.parent / "outside").exists())
            self.assertFalse((root / f"{prefix}.zip").exists())


if __name__ == "__main__":
    unittest.main()
