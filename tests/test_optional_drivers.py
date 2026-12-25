"""Exercise optional driver setup with tiny local sources. Never contact upstream."""
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts/integrate_optional_driver.sh"
DEFCONFIG = "arch/arm64/configs/gki_defconfig"


def write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


class OptionalDrivers(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="optional drivers ")
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.tree = self.base / "common"
        self.bin = self.base / "bin"
        self.repo = self.base / "upstream"
        (self.base / "runner").mkdir()
        self.defconfig = write(self.tree / DEFCONFIG, "CONFIG_KSU=y\nCONFIG_KSU_SUSFS=y\n")
        for parent in ("drivers", "fs"):
            write(self.tree / parent / "Kconfig", 'menu "Vendor"\nendmenu\n')
            write(self.tree / parent / "Makefile", "obj-y += vendor/\n")

        self.re = self.repo / "LKM-Source"
        write(self.re / "Kconfig",
              'config REKERNEL\n\tbool "Re"\n\tdepends on MODULES\n'
              'config REKERNEL_NETWORK\n\tbool "Net"\n\tdepends on REKERNEL\n'
              'config REKERNEL_LEGACY_NETLINK\n\tbool "Legacy"\n\tdepends on REKERNEL\n')
        parts = ["main", "netlink", "binder", "signal", "netfilter"]
        write(self.re / "Makefile", "obj-m := rekernel.o\nrekernel-y := " +
              " ".join(f"rekernel_{part}.o" for part in parts) + "\n")
        for part in parts:
            write(self.re / f"rekernel_{part}.c", "/* fixture */\n")
        write(self.re / "rekernel_binder.c",
              "#include <linux/kprobes.h>\n#include <../android/binder_internal.h>\n")
        self.nm = self.repo / "kernel/src"
        write(self.nm / "Kconfig", 'config NOMOUNT\n\ttristate "NoMount"\n\tdefault y\n')
        write(self.nm / "Makefile", "obj-$(CONFIG_NOMOUNT) += nomount.o\n")
        write(self.nm / "nomount.c", "/* fixture */\n")

        write(self.bin / "git", r"""#!/bin/bash
set -eu
case "$1" in
    clone)
        [[ "$FAULT" != clone ]] || exit 128
        mkdir -p "${!#}"
        cp -a "$UPSTREAM/." "${!#}/" ;;
    -C) echo 0123456789abcdef0123456789abcdef01234567 ;;
    *) exit 2 ;;
esac
""").chmod(0o755)
        write(self.bin / "curl", r"""#!/bin/bash
set -eu
[[ "$FAULT" != download ]] || exit 22
[[ "$*" == *"/master/kernel/setup.sh"* ]] || exit 2
while (($#)); do
    if [[ "$1" == -o || "$1" == --output ]]; then exec >"$2"; break; fi
    shift
done
cat "$UPSTREAM/kernel/setup.sh"
""").chmod(0o755)
        # Mimic successful setup, including the upstream substring check that
        # can mistakenly treat a comment as a make rule.
        write(self.repo / "kernel/setup.sh", r"""#!/bin/bash
set -eu
[[ "$1" == master ]] || exit 2
mkdir -p NoMount
cp -a "$UPSTREAM/." NoMount/
ln -sfn ../NoMount/kernel/src fs/nomount
if [[ "$FAULT" == dangling ]]; then ln -sfn ../missing fs/nomount; fi
grep -q nomount fs/Makefile || echo 'obj-$(CONFIG_NOMOUNT) += nomount/' >> fs/Makefile
grep -q nomount fs/Kconfig || echo 'source "fs/nomount/Kconfig"' >> fs/Kconfig
[[ "$FAULT" != setup ]] || exit 42
""")

    def integrate(self, driver, fault="", expect_success=True):
        env = dict(PATH=f"{self.bin}:{os.defpath}", HOME=str(self.base),
                   RUNNER_TEMP=str(self.base / "runner"), COMMON_KERNEL_FOLDER=str(self.tree),
                   FAULT=fault, UPSTREAM=str(self.repo))
        result = subprocess.run(["bash", str(SCRIPT), driver], cwd=self.base,
                                env=env, text=True, capture_output=True, timeout=10)
        self.assertEqual(result.returncode == 0, expect_success, result.stdout + result.stderr)
        if not expect_success:
            self.assertNotIn("integrated", result.stdout.lower())
            self.assertNotIn("source registered", result.stdout.lower())

    def reject(self, driver, fault=""):
        files = [self.defconfig] + [self.tree / parent / f for parent in ("drivers", "fs")
                                    for f in ("Kconfig", "Makefile")]
        before = {f: f.read_bytes() for f in files}
        self.integrate(driver, fault, expect_success=False)
        for f, data in before.items():
            self.assertEqual(f.read_bytes(), data, str(f))

    def test_both_drivers_idempotent(self):
        for _ in range(2):
            self.integrate("rekernel")
            self.integrate("nomount")
        for parent, name in (("drivers", "rekernel"), ("fs", "nomount")):
            folder = self.tree / parent
            self.assertEqual((folder / "Kconfig").read_text().splitlines().count(
                f'source "{parent}/{name}/Kconfig"'), 1)
            rule = f"obj-$(CONFIG_{name.upper()}) += "
            lines = (folder / "Makefile").read_text().splitlines()
            self.assertIn("obj-y += vendor/", lines)
            self.assertEqual(lines.count(rule + name + "/"), 1)
            self.assertIn(rule + name + ".o", (folder / name / "Makefile").read_text().splitlines())
        self.assertTrue((self.tree / "fs/nomount").is_symlink())
        re_dir = self.tree / "drivers/rekernel"
        self.assertNotIn("depends on MODULES", (re_dir / "Kconfig").read_text())
        self.assertIn('#include "../android/binder_internal.h"', (re_dir / "rekernel_binder.c").read_text())
        for key in ("KSU", "KSU_SUSFS", "REKERNEL", "REKERNEL_NETWORK", "NOMOUNT"):
            self.assertEqual(self.defconfig.read_text().splitlines().count(f"CONFIG_{key}=y"), 1)

    def test_rekernel_clone_failure(self):
        self.reject("rekernel", "clone")

    def test_rekernel_missing_kconfig(self):
        (self.re / "Kconfig").unlink()
        self.reject("rekernel")

    def test_rekernel_no_network_symbol(self):
        write(self.re / "Kconfig", 'config REKERNEL\n\tbool "Re"\n')
        self.reject("rekernel")

    def test_rekernel_missing_object_rule(self):
        makefile = self.re / "Makefile"
        write(makefile, "# " + makefile.read_text())
        self.reject("rekernel")

    def test_rekernel_missing_composite_source(self):
        (self.re / "rekernel_main.c").unlink()
        self.reject("rekernel")

    def test_rekernel_object_only_in_comment(self):
        makefile = self.re / "Makefile"
        write(makefile, makefile.read_text().replace("rekernel_netfilter.o", "# rekernel_netfilter.o"))
        self.reject("rekernel")

    def test_rekernel_missing_registration_anchor(self):
        write(self.tree / "drivers/Kconfig", '# source "drivers/rekernel/Kconfig"\n')
        self.reject("rekernel")

    def test_rekernel_preserves_existing_sources(self):
        marker = write(self.tree / "drivers/rekernel/local.c", "vendor\n")
        self.reject("rekernel")
        self.assertEqual(marker.read_text(), "vendor\n")

    def test_nomount_download_failure(self):
        self.reject("nomount", "download")

    def test_nomount_setup_fails_after_registration(self):
        self.reject("nomount", "setup")
        self.assertFalse((self.tree / "NoMount").exists())
        self.assertFalse((self.tree / "fs/nomount").is_symlink())

    def test_nomount_dangling_symlink(self):
        self.reject("nomount", "dangling")

    def test_nomount_missing_kconfig(self):
        (self.nm / "Kconfig").unlink()
        self.reject("nomount")

    def test_nomount_missing_source(self):
        (self.nm / "nomount.c").unlink()
        self.reject("nomount")

    def test_nomount_missing_object_rule(self):
        write(self.nm / "Makefile", "# obj-$(CONFIG_NOMOUNT) += nomount.o\n")
        self.reject("nomount")

    def test_nomount_commented_registration(self):
        write(self.tree / "fs/Makefile", "obj-y += vendor/\n# obj-$(CONFIG_NOMOUNT) += nomount/\n")
        self.reject("nomount")

    def test_nomount_commented_kconfig(self):
        write(self.tree / "fs/Kconfig", '# source "fs/nomount/Kconfig"\n')
        self.reject("nomount")

    def test_nomount_preserves_existing_sources(self):
        marker = write(self.tree / "NoMount/local.c", "vendor\n")
        self.reject("nomount")
        self.assertEqual(marker.read_text(), "vendor\n")

    def test_nomount_preserves_existing_directory(self):
        marker = write(self.tree / "fs/nomount/local.c", "vendor\n")
        self.reject("nomount")
        self.assertEqual(marker.read_text(), "vendor\n")

    def test_nomount_rollback_if_final_link_fails(self):
        # Only fail after installation reaches the real kernel tree.
        write(self.bin / "ln", r"""#!/bin/bash
if [[ "$PWD" == "$COMMON_KERNEL_FOLDER" ]]; then
    touch "$RUNNER_TEMP/failed-link"
    exit 1
fi
exec /bin/ln "$@"
""").chmod(0o755)
        self.reject("nomount")
        self.assertTrue((self.base / "runner/failed-link").exists())
        self.assertFalse((self.tree / "NoMount").exists())
        self.assertFalse((self.tree / "fs/nomount").is_symlink())


if __name__ == "__main__":
    unittest.main()
