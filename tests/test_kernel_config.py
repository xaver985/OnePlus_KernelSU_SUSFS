"""Offline tests for the build gate, using fixture configs and thin archives."""
import gzip
import itertools
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


CHECK = Path(__file__).resolve().parents[1] / "scripts/verify_kernel_config.py"
BASE = """CONFIG_DEVTMPFS=y
CONFIG_KSU=y
CONFIG_KSU_SUSFS=y
CONFIG_KSU_HOOK_SUSFS_INLINE=y
CONFIG_SCHED_CLASS_EXT=y
"""
NM = "CONFIG_NOMOUNT=y\n"
RE = "CONFIG_REKERNEL=y\nCONFIG_REKERNEL_NETWORK=y\n"


def image(text):
    return b"fixture-Image-IKCFG_ST" + gzip.compress(text.encode()) + b"IKCFG_ED"


class KernelConfigTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.config = self.out / ".config"
        self.auto = self.out / "include/config/auto.conf"
        self.auto.parent.mkdir(parents=True)
        self.boot = self.out / "Image"

    def check(self, text, *, nm=False, re=False, post=False, error=None,
              variant="FinaSU", model="OP-ACE-3-PRO-6.1.141", os_version="C16"):
        self.config.write_text(text)
        cmd = [sys.executable, str(CHECK), str(self.out), "--ksu", variant,
               "--nomount", str(nm).lower(), "--rekernel", str(re).lower(),
               "--model", model, "--os-version", os_version]
        if post:
            cmd += ["--image", str(self.boot)]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
        if error is None:
            self.assertEqual(result.returncode, 0, result.stderr)
        else:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn("::error::", result.stderr)
            self.assertIn(error, result.stderr)

    def test_all_requested_states_and_reversals(self):
        for nm, re in itertools.product((False, True), repeat=2):
            text = BASE + NM * nm + RE * re
            self.check(text, nm=nm, re=re)
            self.check(text, nm=not nm, re=re, error="CONFIG_NOMOUNT")
            self.check(text, nm=nm, re=not re, error="CONFIG_REKERNEL")

    def test_explicit_off_and_missing_allowed(self):
        self.check(BASE + "# CONFIG_NOMOUNT is not set\nCONFIG_REKERNEL=n\n")

    def test_modules_rejected_in_both_directions(self):
        for name in ("NOMOUNT", "REKERNEL", "REKERNEL_NETWORK"):
            for enabled in (False, True):
                self.check(BASE + f"CONFIG_{name}=m\n", nm=enabled, re=enabled, error=name)

    def test_missing_network_suboption(self):
        self.check(BASE + "CONFIG_REKERNEL=y\n", re=True, error="CONFIG_REKERNEL_NETWORK")

    def test_ambiguous_duplicate_rejected(self):
        self.check(BASE + NM + "# CONFIG_NOMOUNT is not set\n", error="duplicate")

    def test_only_target_needs_scx(self):
        text = BASE.replace("CONFIG_SCHED_CLASS_EXT=y\n", "")
        for os_version in ("C16", "A16"):
            with self.subTest(os_version=os_version):
                self.check(text, os_version=os_version, error="SCHED_CLASS_EXT")
        for os_version in ("A15", "C15", "C17"):
            self.check(text, os_version=os_version)
        self.check(text, model="OP-ACE-3-PRO-6.1.118")
        self.check(text, model="OP-ACE-5-6.1.141")

    def test_scx_required_in_embedded_config(self):
        text = BASE + "CONFIG_IKCONFIG=y\n"
        self.auto.write_text(text)
        self.boot.write_bytes(image(text.replace("CONFIG_SCHED_CLASS_EXT=y\n", "")))
        self.check(text, post=True, error="Image: CONFIG_SCHED_CLASS_EXT")

    def test_finasu_and_boot_guards(self):
        for name in ("KSU", "KSU_SUSFS", "KSU_HOOK_SUSFS_INLINE", "DEVTMPFS"):
            text = BASE.replace(f"CONFIG_{name}=y\n", "")
            self.check(text, error=name)
            if name == "KSU_HOOK_SUSFS_INLINE":
                for variant in ("SukiSU-Nova", "BakaSU"):
                    self.check(text, variant=variant)

    def test_post_build_syncconfig_drift(self):
        self.auto.write_text(BASE + NM)
        self.check(BASE, post=True, error="auto.conf: CONFIG_NOMOUNT")

    def test_ikconfig_drift_cannot_skip_image_check(self):
        self.auto.write_text(BASE + "CONFIG_IKCONFIG=y\n")
        self.check(BASE, post=True, error="CONFIG_IKCONFIG")

    def test_embedded_drift_and_damaged_image(self):
        text = BASE + "CONFIG_IKCONFIG=y\n"
        self.auto.write_text(text)
        self.boot.write_bytes(image(text))
        self.check(text, post=True)
        self.boot.write_bytes(image(text + RE))
        self.check(text, post=True, error="Image: CONFIG_REKERNEL")
        for bad in (b"", image(text) * 2, image(text)[:-12], b"IKCFG_STbadIKCFG_ED"):
            self.boot.write_bytes(bad)
            self.check(text, post=True, error="configuration check failed")

    @unittest.skipUnless(shutil.which("ar"), "requires ar")
    def test_thin_archives_and_unrelated_objects(self):
        text = BASE + NM + RE
        self.auto.write_text(text)
        self.boot.write_bytes(b"without IKCONFIG")
        for folder, obj in (("fs/nomount", "nomount.o"), ("drivers/rekernel", "rekernel_main.o")):
            path = self.out / folder
            path.mkdir(parents=True)
            archive = path / "built-in.a"
            for member in ("other.o", obj):
                (path / member).write_bytes(b"test")
                subprocess.run(["ar", "rcST", archive, path / member], check=True)
                if member == "other.o":
                    self.check(text, post=True, nm=True, re=True, error=folder)
        self.check(text, post=True, nm=True, re=True)


if __name__ == "__main__":
    unittest.main()
