"""Archive tests use inert headers, never execute files or contact a registry."""

import io
import os
from pathlib import Path
import shutil
import tarfile
import tempfile
import unittest
import zipfile

import bundles


def stub(target):
    if target == "windows-x64":
        return b"MZ".ljust(60, b"\0") + (64).to_bytes(4, "little") + b"PE\0\0\x64\x86"
    if target.startswith("linux"):
        machine = 62 if target.endswith("x64") else 183
        return b"\x7fELF\x02\x01".ljust(18, b"\0") + machine.to_bytes(2, "little")
    cpu = 0x01000007 if target.endswith("x64") else 0x0100000C
    return b"\xcf\xfa\xed\xfe" + cpu.to_bytes(4, "little")


class ArchiveTests(unittest.TestCase):
    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def test_malformed_entries(self):
        for name in (
            "/tdl/tdl",
            "../tdl",
            "tdl/../config",
            "tdl/C:/tdl",
            "other/file",
            "tdl\\file",
            "tdl/config.yaml",
            "tdl/.env.prod",
            "tdl/a.session",
            "tdl/cache.sqlite",
            "tdl/private.key",
            "tdl/out.log",
        ):
            with self.subTest(name=name), self.assertRaises(ValueError):
                bundles._check_member(name, set())
        with self.assertRaises(ValueError):
            bundles._check_member("tdl/app", {"tdl/app"})

    def test_zip_traversal(self):
        path = self.temp / "bad.zip"
        with zipfile.ZipFile(path, "w") as z:
            z.writestr("tdl/../bad", "bad")
        with self.assertRaises(ValueError):
            bundles.unpack(path, self.temp / "out")

    def test_bad_links_and_special_files(self):
        for index, (kind, link) in enumerate(
            [
                (tarfile.SYMTYPE, "../../../outside"),
                (tarfile.SYMTYPE, "/outside"),
                (tarfile.LNKTYPE, "tdl/file"),
                (tarfile.FIFOTYPE, ""),
            ]
        ):
            with self.subTest(kind=kind, link=link):
                path = self.temp / "bad.tar.gz"
                with tarfile.open(path, "w:gz") as tar:
                    item = tarfile.TarInfo("tdl/_internal/file")
                    item.type = kind
                    item.linkname = link
                    tar.addfile(item, io.BytesIO())
                with self.assertRaises(ValueError):
                    bundles.unpack(path, self.temp / str(index))

    def test_unsupported_platform_and_unsafe_version(self):
        for version, target in [("1.0.0", "linux-arm"), ("../dev", "linux-x64")]:
            with self.assertRaises(ValueError):
                bundles.archive_name(version, target)

    def test_wrong_architecture(self):
        path = self.temp / "tdl"
        for source, target in [
            ("linux-x64", "linux-arm64"),
            ("macos-x64", "macos-arm64"),
            ("windows-x64", "linux-x64"),
        ]:
            with self.subTest(source=source, target=target):
                path.write_bytes(stub(source))
                path.chmod(0o755)
                with self.assertRaisesRegex(ValueError, "architecture"):
                    bundles._check_executable(path, target)


@unittest.skipUnless(os.name == "posix", "Requires POSIX permissions and symlinks")
class CollectionTests(unittest.TestCase):
    version = "3.1.0-rc.2"

    def setUp(self):
        self.temp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.incoming = self.temp / "incoming"
        self.dist = self.temp / "dist"
        self.archives = {}
        for target in bundles.TARGETS:
            root = self.temp / target / "tdl"
            internal = root / "_internal"
            web = Path(__file__).resolve().parents[1] / "module/static/app"
            shutil.copytree(web, internal / "module/static/app")
            for name in bundles.EXAMPLES:
                (root / name).write_text("# sample", encoding="utf-8")
            (internal / "LICENSE").write_text("license", encoding="utf-8")
            suffix = ".exe" if target == "windows-x64" else ""
            for name in ("tdl", "_internal/tmd_grammers/_bin/tdl-rust"):
                executable = root / (name + suffix)
                executable.parent.mkdir(parents=True, exist_ok=True)
                executable.write_bytes(stub(target))
                executable.chmod(0o755)
            if not suffix:
                (internal / "readme").symlink_to("LICENSE")
            self.archives[target] = bundles.pack(
                root,
                self.incoming / bundles.artifact_name(target),
                self.version,
                target,
            )

    def collect(self):
        bundles.collect(self.incoming, self.dist, self.version)

    def test_complete_release_and_preserved_symlink(self):
        self.collect()
        names = sorted(p.name for p in self.archives.values())
        self.assertEqual(len(names), 5)
        self.assertIn("telegram-media-downloader-3.1.0-rc.2-windows-x64.zip", names)
        self.assertEqual({p.name for p in self.dist.iterdir()}, {"SHA256SUMS", *names})
        self.assertEqual(
            (self.dist / "SHA256SUMS").read_bytes(),
            "".join(bundles.checksum_line(self.dist / n) for n in names).encode(
                "ascii"
            ),
        )
        root = bundles.unpack(self.archives["linux-arm64"], self.temp / "unpacked")
        self.assertTrue((root / "_internal/readme").is_symlink())
        with self.assertRaisesRegex(ValueError, "worker differs"):
            bundles.check_tree(root, "linux-arm64", "0" * 64)
        (root / "tdl").chmod(0o644)
        with self.assertRaisesRegex(ValueError, "permission"):
            bundles.check_tree(root, "linux-arm64")

    def test_missing_target_or_extra_file(self):
        path = self.incoming / "windows-app"
        extra = path / "unreviewed.txt"
        extra.touch()
        with self.assertRaises(ValueError):
            self.collect()
        shutil.rmtree(path)
        with self.assertRaises(ValueError):
            self.collect()

    def test_tamper_and_duplicate_checksums(self):
        path = self.archives["macos-arm64"]
        sums = path.parent / "SHA256SUMS"
        original = sums.read_bytes()
        sums.write_bytes(original * 2)
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.collect()
        sums.write_bytes(original)
        with path.open("ab") as f:
            f.write(b"changed")
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.collect()
        self.assertEqual(list(self.dist.iterdir()), [])

    def test_wrong_version_or_relabelled_archive(self):
        with self.assertRaises(ValueError):
            bundles.collect(self.incoming, self.dist, "3.1.0")
        path = self.archives["linux-arm64"]
        shutil.copyfile(self.archives["linux-x64"], path)
        (path.parent / "SHA256SUMS").write_bytes(
            bundles.checksum_line(path).encode("ascii")
        )
        with self.assertRaisesRegex(ValueError, "architecture"):
            self.collect()
