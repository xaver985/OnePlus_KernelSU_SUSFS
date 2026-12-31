"""Exercise source packaging offline with a small post-build directory tree."""

from contextlib import redirect_stdout
import hashlib
import io
import json
from pathlib import Path
import subprocess
import tarfile
import tempfile
import unittest

from scripts.package_kernel_source import package


ROOT = Path(__file__).resolve().parents[1]


def write(path, content="source"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)


class KernelSourceTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="kernel source ")
        self.addCleanup(temp.cleanup)
        self.workspace = Path(temp.name).resolve()

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=self.workspace, text=True).strip()

        git("init", "--quiet")
        for file in ("scripts/scx.patch", "configs/device.json", "manifests/one.xml",
                     "kernel/Makefile", "kernel/configs/build.config", "kernel/compat/task_struct_kabi.h",
                     "devices.yml", ".github/actions/build-kernel/action.yml", "LICENSE",
                     "LICENSES/GPL-2.0.txt", "LICENSING.md", "docs/corresponding-source.md"):
            write(self.workspace / file)
        git("add", ".")
        revision = git("write-tree")
        write(self.workspace / "scripts/untracked.sh", "secret")
        write(self.workspace / "kernel_patches/common/fix.patch")
        write(self.workspace / "kernel_patches/ccache/ccache-x86-64", "binary")
        write(self.workspace / "susfs4ksu/kernel_patches/one.patch")
        self.device = self.workspace / "GT6"
        self.platform = self.device / "kernel_platform"
        self.common = self.platform / "common"
        for path in ("manifest.xml", "build-flags.txt", "AnyKernel3/anykernel.sh",
                     "AnyKernel3/LICENSE", "AnyKernel3/tools/ak3-core.sh",
                     "AnyKernel3/META-INF/com/google/android/update-binary"):
            write(self.device / path)
        for path in ("common/out/.config", "common/drivers/Kconfig", "common/security/Makefile",
                     "common/NoMount/kernel/src/nomount.c", "common/fs/susfs.c",
                     "KernelSU/kernel/Kbuild", "KernelSU/uapi/ksu.h", "Baseband-guard/setup.sh",
                     "build/kernel/_setup_env.sh"):
            write(self.platform / path)
        (self.common / "drivers/kernelsu").symlink_to("../../KernelSU/kernel")
        (self.common / "security/baseband-guard").symlink_to("../../Baseband-guard")
        (self.common / "fs/nomount").symlink_to("../NoMount/kernel/src")
        (self.platform / "KernelSU/kernel/uapi").symlink_to("../uapi")
        self.zip = self.device / "artifacts/GT6-AnyKernel3.zip"
        write(self.zip, "verified ZIP")
        self.source = self.device / "artifacts/source"
        self.tar = self.source / "GT6-Source.tar.gz"
        self.env = dict(GITHUB_WORKSPACE=str(self.workspace), CONFIG_FOLDER=str(self.device),
                        GITHUB_SHA=revision, DEVICE_JSON='{"bbg":true,"susfs":true}',
                        ZIP_NAME=self.zip.name, GITHUB_TOKEN="secret", IMAGE_SHA256="verified",
                        ZIP_SHA256=hashlib.sha256(self.zip.read_bytes()).hexdigest())

    def build(self):
        with redirect_stdout(io.StringIO()):
            package(self.env)

    def test_patched_sources_config_and_pairing_without_credentials(self):
        for path in ("common/.git/config", "common/out/certs/signing_key.pem",
                     "common/NoMount/.git/config", "common/.env", "common/private.key",
                     "KernelSU/.git/config", "common/install.log", "common/out/vmlinux",
                     "common/vendor.ko", "prebuilts/clang", "common/build.log"):
            write(self.platform / path, "secret")
        self.build()
        with tarfile.open(self.tar) as archive:
            stored = archive.getnames()
            for path in ("build/scripts/scx.patch", "build/.github/actions/build-kernel/action.yml",
                         "build/kernel/Makefile", "build/kernel/configs/build.config",
                         "build/kernel/compat/task_struct_kabi.h", "build/LICENSES/GPL-2.0.txt",
                         "device/manifest.xml", "device/final.config",
                         "device/AnyKernel3/tools/ak3-core.sh", "device/kernel_platform/common/fs/susfs.c",
                         "device/kernel_platform/KernelSU/uapi/ksu.h", "device/kernel_platform/Baseband-guard/setup.sh",
                         "device/kernel_platform/common/NoMount/kernel/src/nomount.c",
                         "patches/kernel_patches/common/fix.patch", "patches/susfs4ksu/kernel_patches/one.patch"):
                self.assertIn(path, stored)
            self.assertTrue(archive.getmember("device/kernel_platform/common/drivers/kernelsu").issym())
            self.assertNotIn("patches/kernel_patches/ccache/ccache-x86-64", stored)
            self.assertEqual(json.load(archive.extractfile("build.json"))["IMAGE_SHA256"], "verified")
            for member in archive:
                if member.isfile():
                    self.assertNotIn(b"secret", archive.extractfile(member).read(), member.name)
        checksum = hashlib.sha256(self.tar.read_bytes()).hexdigest()
        self.assertEqual((self.source / "SHA256SUMS").read_text(),
                         f"{self.env['ZIP_SHA256']}  {self.zip.name}\n{checksum}  {self.tar.name}\n")

    def test_linked_kernel_tree_keeps_relative_paths(self):
        kernel = self.device / "kernel-6.1"
        self.common.rename(kernel)
        self.common.symlink_to("../kernel-6.1")
        for entry, target in (("drivers/kernelsu", "KernelSU/kernel"),
                              ("security/baseband-guard", "Baseband-guard")):
            (kernel / entry).unlink()
            (kernel / entry).symlink_to("../../kernel_platform/" + target)
        self.build()
        with tarfile.open(self.tar) as archive:
            self.assertEqual(archive.getmember("device/kernel_platform/common").linkname,
                             "../kernel-6.1")
            self.assertIn("device/kernel-6.1/drivers/Kconfig", archive.getnames())

    def test_changed_zip_stops_packaging(self):
        write(self.zip, "different")
        with self.assertRaisesRegex(ValueError, "verified build"):
            self.build()

    def test_gt6_preserves_vendor_sources_without_unrelated_firmware(self):
        self.env["DEVICE_JSON"] = (ROOT / "configs/c16/OnePlus-Ace3-Pro-6.1.141.json").read_text()
        vendor = self.device / "vendor/oplus/kernel"
        for path in ("cpu/sched/sched_assist/sa_common_struct.h", "synchronize/oplus_locking.c",
                     "synchronize/oplus_locking.h", "storage/Kconfig", "storage/Makefile",
                     "storage/common/fmonitor/Kconfig", "storage/include/test.h",
                     "oplus_performance_5.10/oplus_resctrl/Makefile", "storage/bp/firmware.c"):
            write(vendor / path)
        for name, dest in (("kernel/oplus_cpu", "cpu"),
                           ("kernel/locking/sa_common_struct.h", "cpu/sched/sched_assist/sa_common_struct.h"),
                           ("kernel/locking/oplus_locking.c", "synchronize/oplus_locking.c"),
                           ("kernel/locking/locking_main.h", "synchronize/oplus_locking.h"),
                           ("drivers/soc/oplus/storage", "storage"),
                           ("drivers/soc/oplus/oplus_resctrl", "oplus_performance_5.10/oplus_resctrl")):
            link = self.common / name
            link.parent.mkdir(parents=True, exist_ok=True)
            link.symlink_to("../" * len(link.parent.relative_to(self.device).parts) +
                            "vendor/oplus/kernel/" + dest)
        self.build()
        with tarfile.open(self.tar) as archive:
            for path in vendor.rglob("*"):
                if path.is_file():
                    member = "device/" + str(path.relative_to(self.device))
                    self.assertEqual(member in archive.getnames(), "bp" not in path.parts, member)

    def test_gt6_rejects_redirected_vendor_source(self):
        self.env["DEVICE_JSON"] = (ROOT / "configs/c16/OnePlus-Ace3-Pro-6.1.141.json").read_text()
        (self.common / "kernel").mkdir()
        (self.common / "kernel/oplus_cpu").symlink_to("../../../artifacts")
        with self.assertRaisesRegex(ValueError, "Unexpected GT6 vendor link"):
            self.build()

    def test_missing_final_config_stops_packaging(self):
        (self.common / "out/.config").unlink()
        with self.assertRaises(FileNotFoundError):
            self.build()
        self.assertFalse((self.source / "SHA256SUMS").exists())

    def test_escaping_source_link_stops_packaging(self):
        (self.common / "outside").symlink_to("../../../../private")
        with self.assertRaisesRegex(ValueError, "Unsafe source link"):
            self.build()
        self.assertFalse((self.source / "SHA256SUMS").exists())

    def test_binaries_require_uploaded_source(self):
        action = (ROOT / ".github/actions/build-kernel/action.yml").read_text()
        sections = action.split("\n    - name: ")
        steps = {section.splitlines()[0]: section for section in sections}
        for name in ("Upload Debug Artifacts", "Upload Artifacts"):
            self.assertIn("steps.upload_source.conclusion == 'success'", steps[name])
        self.assertLess(action.index("id: create_zip"), action.index("id: package_source"))
        self.assertLess(action.index("id: package_source"), action.index("id: upload_source"))
        self.assertLess(action.index("id: upload_source"), action.index("- name: Upload Artifacts"))
        self.assertIn("archive: true", steps["Upload corresponding kernel source"])
        for name in ("Upload corresponding kernel source", "Upload Artifacts"):
            self.assertIn("retention-days: 90", steps[name])
            self.assertIn("if-no-files-found: error", steps[name])
