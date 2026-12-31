"""Exercise the GT6 scheduler steps with tiny offline patches."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
ACTION = (ROOT / ".github/actions/build-kernel/action.yml").read_text()
BUILD = ROOT / "scripts/build"
DEVICE = json.loads((ROOT / "configs/c16/OnePlus-Ace3-Pro-6.1.141.json").read_text())


class Gt6SchedulerTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tree = Path(tmp.name)
        self.patches = self.tree / "patches/common"
        (self.patches / "adios").mkdir(parents=True)
        self.env = dict(os.environ, COMMON_KERNEL_FOLDER=str(self.tree),
                        KERNEL_PATCHES_FOLDER=str(self.patches.parent),
                        OP_MODEL=DEVICE["model"], OP_BRANCH=DEVICE["branch"],
                        KERNEL_VER=DEVICE["kernel_version"],
                        KERNEL_VERSION=DEVICE["kernel_version"],
                        TKERNEL_VER=DEVICE["model"].rsplit("-", 1)[1])

    def execute(self, script):
        return subprocess.run(["bash", "-euo", "pipefail", "-c", script],
                              cwd=self.tree, env=self.env, stdin=subprocess.DEVNULL,
                              text=True, capture_output=True, timeout=10)

    def test_schedutil_variant_and_missing_patch(self):
        self.assertTrue(DEVICE["opt"])
        self.assertEqual(ACTION.count("apply_kernel_fixes.py"), 1)
        self.assertEqual(ACTION.count("apply_optimizations.sh"), 1)
        self.assertLess(ACTION.index("apply_kernel_fixes.py"), ACTION.index("apply_optimizations.sh"))
        step = ACTION.split("    - name: Apply Optimisation Patches\n", 1)[1].split("\n    - name:", 1)[0]
        self.assertIn("env.OP_OPT == 'true'", step)
        self.assertIn("scripts/build/apply_optimizations.sh", step)
        script = (BUILD / "apply_optimizations.sh").read_text()
        # Exercise the scheduler loop without needing unrelated filesystem patches.
        scheduler = script[script.index("apply_optimization() {"):]
        features = ("schedutil", "fair", "cpufreq_force_schedutil", "rcu_unbound", "kernfs_stackbuf")
        for feature in features:
            (self.tree / feature).write_text("stock\n")
            patch = f"--- a/{feature}\n+++ b/{feature}\n@@ -1 +1 @@\n-stock\n+updated\n"
            (self.patches / f"{feature}_6.1.patch").write_text(patch)
        generic = self.patches / "schedutil_6.1.patch"
        vendor = generic.rename(self.patches / "schedutil_6.1_vendor.patch")
        generic.write_text(vendor.read_text().replace("-stock", "-other"))
        result = self.execute(scheduler)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Applying schedutil_6.1_vendor.patch", result.stdout)
        for feature in features:
            self.assertEqual((self.tree / feature).read_text(), "updated\n")
        self.assertFalse(list(self.tree.glob("*.rej")))
        vendor.unlink()
        (self.tree / "schedutil").write_text("stock\n")
        result = self.execute(scheduler)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No schedutil patch applies to 6.1.141", result.stdout)

    def test_adios_default_and_missing_patch(self):
        self.assertTrue(DEVICE["adios"])
        self.assertNotIn("plc", DEVICE)  # Retired from the device schema.
        step = ACTION.split("    - name: Add ADIOS I/O Scheduler\n", 1)[1].split("\n    - name:", 1)[0]
        self.assertIn("env.OP_ADIOS == 'true'", step)
        self.assertIn("scripts/build/apply_adios.sh", step)
        self.assertLess(ACTION.index("apply_optimizations.sh"), ACTION.index("apply_adios.sh"))
        script = (BUILD / "apply_adios.sh").read_text()
        self.assertNotEqual(self.execute(script).returncode, 0)
        (self.tree / "block").mkdir()
        (self.tree / "scripts").mkdir()
        config = self.tree / "scripts/config"
        config.write_text('#!/bin/sh\necho "$4" >> selected\n')
        config.chmod(0o755)
        (self.patches / "adios/adios_ioscheduler_6.1.patch").write_text(
            "--- /dev/null\n+++ b/block/adios.c\n@@ -0,0 +1 @@\n+fixture\n")
        result = self.execute(script)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual((self.tree / "block/adios.c").read_text(), "fixture\n")
        self.assertEqual((self.tree / "selected").read_text().splitlines(),
                         ["MQ_IOSCHED_ADIOS", "MQ_IOSCHED_DEFAULT_ADIOS"])
