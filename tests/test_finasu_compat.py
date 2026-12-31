"""Offline checks for the FinaSU 2.2 fallback and 2.3 native exclusion."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts/finasu_compat/disable_path_hide.py"
SUSFS = ROOT / "scripts/susfs_compat/apply_susfs.sh"
SOURCE = """\
#ifdef CONFIG_KSU_SUSFS_SUS_PATH
extern bool susfs_is_fuse_dirent_sus_path(struct super_block *sb, u64 ino);
extern bool susfs_is_inode_sus_path(struct inode *inode);
#endif
#if defined(__aarch64__)
#if TEST
active_arm64_branch
#else
susfs_is_fuse_dirent_sus_path(sb, ino);
#endif
#else
int ksu_path_hide_handle(struct ksu_path_hide_cmd *cmd)
{
    if (cmd->op == KSU_PATH_HIDE_OP_STATUS) {
        cmd->supported = 0;
        return 0;
    }
    return -EOPNOTSUPP;
}
int __init ksu_path_hide_init(void) { return 0; }
void __exit ksu_path_hide_exit(void) {}
#endif
"""


class FinaSUCompatTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.platform = Path(tmp.name)
        self.kernel = self.platform / "KernelSU/kernel"
        self.kernel.mkdir(parents=True)
        self.kbuild = self.kernel / "Kbuild"
        self.kbuild.write_text("kernelsu-objs += feature/path_hide.o\n")
        self.source = self.kernel / "feature/path_hide.c"
        self.source.parent.mkdir()

    def apply(self, succeeds=True):
        p = subprocess.run([sys.executable, str(SCRIPT), str(self.kernel)],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode == 0, succeeds, p.stderr + p.stdout)
        if not succeeds:
            self.assertIn("::error::", p.stderr)

    def test_legacy_release_without_feature(self):
        self.kbuild.write_text("kernelsu-objs += core/init.o\n")
        self.apply()
        self.assertFalse(self.source.exists())

    def test_missing_source_for_declared_object(self):
        self.apply(succeeds=False)

    def test_manager_and_susfs_order(self):
        action = (ROOT / ".github/actions/build-kernel/action.yml").read_text()
        manager = (ROOT / "scripts/managers/setup_finasu.sh").read_text()
        stage = SUSFS.read_text()
        self.assertEqual(action.count("setup_finasu.sh"), 1)
        self.assertEqual(action.count("apply_susfs.sh"), 1)
        self.assertLess(action.index("setup_finasu.sh"), action.index("apply_susfs.sh"))
        self.assertLess(action.index("apply_susfs.sh"), action.index("apply_kernel_fixes.py"))
        finasu = action.split("    - name: Add FinaSU\n", 1)[1].split("\n    - name:", 1)[0]
        for binding in ("BUILD_INPUT_KSU_COMMIT: ${{ inputs.ksu_commit }}",
                        "KSU_CERT_SIZE: ${{ inputs.ksu_cert_size }}",
                        "KSU_CERT_HASH: ${{ inputs.ksu_cert_hash }}"):
            self.assertIn(binding, finasu)
        self.assertLess(manager.index("checkout_manager"), manager.index("record_driver"))
        self.assertIn("-e KSU_HOOK_SUSFS_INLINE", manager)
        for name in ("disable_path_hide.py", "apply_driver_susfs.sh", "check_finasu_symbols.py"):
            self.assertEqual((action + manager + stage).count(name), 1)
        self.assertLess(stage.index("disable_path_hide.py"), stage.index("check_finasu_symbols.py"))
        self.assertLess(stage.index("check_finasu_symbols.py"), stage.index("apply_kernel_susfs_patch.sh"))

    def test_finasu_susfs_preflight(self):
        # Exercise the real driver stage up to the handoff to the common kernel.
        stage, boundary, _ = SUSFS.read_text().partition('\ncd "$COMMON_KERNEL_FOLDER"\n')
        self.assertTrue(boundary)
        common = self.platform / "common"
        patches = self.platform / "susfs/kernel_patches"
        for path in (common / "fs", common / "include/linux", patches / "fs",
                     patches / "include/linux", self.kernel / "extension"):
            path.mkdir(parents=True)
        (patches / "fs/susfs.c").write_text("/* fixture */\n")
        (patches / "include/linux/susfs.h").write_text('#define SUSFS_VERSION "v2.4.0"\n')
        (patches / "50_add_susfs_in_fixture.patch").write_text(
            "diff --git a/kernel/foo.c b/kernel/foo.c\n+ksu_required();\n")
        self.source.write_text(SOURCE)
        driver = self.kernel / "extension/susfs.c"
        driver.write_text("void ksu_required(void) {}\n")
        config = self.kernel / "Kconfig"
        config.write_text("config KSU_SUSFS_SUS_PATH\n")
        env = dict(os.environ, GITHUB_WORKSPACE=str(ROOT), KSU_VARIANT="FinaSU",
                   KERNEL_PLATFORM_FOLDER=str(self.platform), COMMON_KERNEL_FOLDER=str(common),
                   SUSFS_FOLDER=str(patches.parent), KSU_FOLDER=str(self.kernel.parent),
                   GITHUB_ENV=str(self.platform / "env"), ARTIFACTS_FOLDER=str(self.platform),
                   OP_MODEL="OP-ACE-3-PRO-6.1.141", OP_OS_VERSION="C16", SUSFS_KERNEL_BRANCH="fixture")

        def run_stage():
            return subprocess.run(["bash", "-c", stage], env=env, cwd=self.platform,
                                  text=True, capture_output=True, timeout=10)

        self.assertNotEqual(run_stage().returncode, 0)
        self.assertEqual(self.source.read_text(), SOURCE)
        config.write_text("config KSU_SUSFS\nconfig KSU_SUSFS_PRIORITY_UID_FILTER\n")
        result = run_stage()
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout.count("Disabled standalone FinaSU Path Hide"), 1)
        self.assertIn("symbol check passed (1 symbols)", result.stdout)
        self.assertIn("#if 0", self.source.read_text())
        self.assertEqual(driver.read_text(), "void ksu_required(void) {}\n")
        driver.write_text("/* missing driver symbol */\n")
        failure = run_stage()
        self.assertNotEqual(failure.returncode, 0)
        self.assertIn("ksu_required", failure.stdout)

    def test_idempotent_and_keeps_susfs(self):
        self.source.write_text(SOURCE)
        susfs = self.kernel / "extension/susfs.c"
        susfs.parent.mkdir()
        susfs.write_text("/* inline backend */\n")
        self.apply()
        once = self.source.read_text()
        self.assertNotIn("extern bool susfs_is_", once)
        self.assertIn("#if 0", once)
        self.apply()
        self.assertEqual(self.source.read_text(), once)
        self.assertEqual(susfs.read_text(), "/* inline backend */\n")

    @unittest.skipUnless(shutil.which("cpp"), "needs the C preprocessor")
    def test_arm64_preprocesses_only_unsupported_branch(self):
        self.source.write_text(SOURCE)
        self.apply()
        output = subprocess.check_output(
            ["cpp", "-P", "-D__aarch64__", "-DCONFIG_KSU_SUSFS_SUS_PATH", str(self.source)],
            text=True,
        )
        self.assertNotIn("susfs_is_", output)
        self.assertNotIn("active_arm64_branch", output)
        for marker in ("cmd->supported = 0;", "return -EOPNOTSUPP;",
                       "ksu_path_hide_init(", "ksu_path_hide_exit("):
            self.assertIn(marker, output)

    @unittest.skipUnless(shutil.which("cpp"), "needs the C preprocessor")
    def test_native_guard_uses_fallback_without_source_edits(self):
        guard = "#if defined(__aarch64__) && defined(__NR_openat2) && !defined(CONFIG_KSU_SUSFS_SUS_PATH)"
        original = guard + "\n" + SOURCE.split("#if defined(__aarch64__)\n", 1)[1]
        self.source.write_text(original)
        self.apply()
        self.apply()
        self.assertEqual(self.source.read_text(), original)
        cpp = ["cpp", "-P", "-D__aarch64__", "-D__NR_openat2=437", "-DTEST=1"]
        active = subprocess.check_output([*cpp, self.source], text=True)
        fallback = subprocess.check_output([*cpp, "-DCONFIG_KSU_SUSFS_SUS_PATH", self.source], text=True)
        self.assertIn("active_arm64_branch", active)
        self.assertNotIn("active_arm64_branch", fallback)
        self.assertIn("cmd->supported = 0;", fallback)
        for changed in (original.replace("!defined", "defined"), original.replace("return -EOPNOTSUPP;", "")):
            self.source.write_text(changed)
            self.apply(succeeds=False)
            self.assertEqual(self.source.read_text(), changed)

    def test_drift_fails_before_writing(self):
        for token in ("#if defined(__aarch64__)", "cmd->supported = 0;",
                      "ksu_path_hide_handle(", "ksu_path_hide_init(", "ksu_path_hide_exit(",
                      "return -EOPNOTSUPP;", "extern bool"):
            with self.subTest(token=token):
                changed = SOURCE.replace(token, "changed")
                self.source.write_text(changed)
                self.apply(succeeds=False)
                self.assertEqual(self.source.read_text(), changed)
