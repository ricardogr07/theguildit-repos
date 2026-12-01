"""Portable tests; actual Azure disk/cloud-init/Compose startup requires a VM."""
import importlib.util
import io
from pathlib import Path
import tarfile
import tempfile
import unittest

ROOT = Path(__file__).resolve().parent


def load(name, filename):
    spec = importlib.util.spec_from_file_location(name, ROOT / filename)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


files = load("host_files", "host-files.py")
renderer = load("renderer", "render_cloud_init.py")


class BootstrapTests(unittest.TestCase):
    def test_cloud_init_is_current(self):
        self.assertEqual((ROOT / "cloud-init.yaml").read_text(encoding="utf-8"), renderer.render())

    def test_token_validation(self):
        self.assertEqual(files.validate_tokens('{"tester":"' + 'a' * 64 + '"}'), {"tester": "a" * 64})
        for value in ['{}', '[]', '{"tester":"raw-token"}', '{"../tester":"' + 'a' * 64 + '"}',
                      '{"tester":"' + 'a' * 64 + '","tester":"' + 'b' * 64 + '"}']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                files.validate_tokens(value)

    def test_extract_rejects_unsafe_members_before_writing(self):
        for name, kind in [("../escape", tarfile.REGTYPE), ("/escape", tarfile.REGTYPE),
                           ("link", tarfile.SYMTYPE), ("device", tarfile.CHRTYPE)]:
            with self.subTest(name=name), tempfile.TemporaryDirectory() as directory:
                archive = Path(directory) / "source.tgz"
                output = Path(directory) / "out"
                output.mkdir()
                with tarfile.open(archive, "w:gz") as tar:
                    member = tarfile.TarInfo(name)
                    member.type = kind
                    tar.addfile(member)
                with self.assertRaises(ValueError):
                    files.extract(archive, output)
                self.assertEqual(list(output.iterdir()), [])

    def test_extract_regular_source(self):
        with tempfile.TemporaryDirectory() as directory:
            archive = Path(directory) / "source.tgz"
            output = Path(directory) / "out"
            output.mkdir()
            with tarfile.open(archive, "w:gz") as tar:
                member = tarfile.TarInfo("projects/example/run.sh")
                member.mode = 0o7777
                member.size = 3
                tar.addfile(member, io.BytesIO(b"ok\n"))
            files.extract(archive, output)
            self.assertEqual((output / member.name).read_bytes(), b"ok\n")


if __name__ == "__main__":
    unittest.main()
