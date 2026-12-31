#!/usr/bin/env python3
"""Prepare GT6 Landlock and check built-ins before and after compilation."""

import argparse
import gzip
import hashlib
import re
import subprocess
import sys
import zlib
from pathlib import Path


def read_flags(text):
    flags = {}
    for line in text.splitlines():
        entry = re.fullmatch(r"CONFIG_(\w+)=(.*)", line)
        disabled = re.fullmatch(r"# CONFIG_(\w+) is not set", line)
        if not (entry or disabled):
            continue
        name = (entry or disabled)[1]
        if name in flags:
            flags[name] = "duplicate"
        else:
            flags[name] = entry[2] if entry else "n"
    return flags


def gt6_landlock(args):
    # C16 is the ROM label. android14-6.1 is the GKI, not the phone's OS.
    if args.model != "OP-ACE-3-PRO-6.1.141" or args.os_version != "C16":
        return False
    # As with the SCX patch, a mismatched source for this exact model is
    # an error. Never silently drop the checks when a manifest moves.
    if (args.soc, args.kernel_version) != ("pineapple", "6.1.141"):
        raise ValueError(f"Unexpected GT6 SoC or kernel: {args.soc} / {args.kernel_version}")
    if args.gki != "android14-6.1" or args.source_gki != args.gki:
        raise ValueError(f"Unexpected GT6 GKI: device={args.gki}, source={args.source_gki}")
    if args.bbg is None:
        raise ValueError("GT6 requires an explicit BBG selection")
    return True


def lsm_names(label, flags, bbg, *, preparing=False):
    # Kconfig quotes strings in .config / IKCONFIG but not in auto.conf.
    # The kernel splits on commas without trimming whitespace.
    value = flags.get("LSM", "")
    if value == "duplicate":
        raise ValueError(f"{label}: duplicate CONFIG_LSM")
    if value.startswith('"') and value.endswith('"'):
        value = value[1:-1]
    names = value.split(",")
    if not all(re.fullmatch(r"[A-Za-z0-9_.-]+", n) for n in names) or len(names) != len(set(names)):
        raise ValueError(f"{label}: malformed or duplicate CONFIG_LSM: {value!r}")
    required = ["selinux"]
    if not preparing:
        required.append("landlock")
    if bbg:
        required.append("baseband_guard")
    for name in required:
        if name not in names:
            raise ValueError(f"{label}: CONFIG_LSM missing {name}")
    if bbg and names.index("selinux") > names.index("baseband_guard"):
        raise ValueError(f"{label}: CONFIG_LSM must place selinux before baseband_guard")
    return names


def prepare_landlock(args, flags):
    config = args.out / ".config"
    names = lsm_names(str(config), flags, args.bbg == "true", preparing=True)
    if flags.get("SECURITY_LANDLOCK") == "duplicate":
        raise ValueError("duplicate CONFIG_SECURITY_LANDLOCK")
    command = ["scripts/config", "--file", str(config), "-e", "SECURITY_LANDLOCK"]
    if "landlock" not in names:
        names.insert(0, "landlock")
        command.extend(["--set-str", "LSM", ",".join(names)])
    subprocess.run(command, check=True, stdout=sys.stderr)
    # Pass the complete expected order to both gates, never reuse a cached list.
    print(",".join(names))


def compare(label, flags, expected):
    errors = []
    for name, enabled in expected.items():
        value = flags.get(name, "absent")
        print(f"{label}: CONFIG_{name}={value}")
        if value not in (("y",) if enabled else ("n", "absent")):
            want = "y" if enabled else "n or absent"
            errors.append(f"{label}: CONFIG_{name} expected {want}, got {value}")
    if errors:
        raise ValueError(" / ".join(errors))


def embedded_flags(image):
    data = image.read_bytes()
    start = b"IKCFG_ST"
    if data.count(start) != 1:
        raise ValueError("expected a unique IKCONFIG payload in Image")
    begin = data.index(start) + len(start)
    end = data.find(b"IKCFG_ED", begin)
    if end == -1:
        raise ValueError("missing IKCONFIG end marker in Image")
    return read_flags(gzip.decompress(data[begin:end]).decode("utf-8", errors="replace"))


def archive_members(out, directory):
    # Kbuild thin archives can contain paths relative to the object tree.
    archive = directory + "/built-in.a"
    listing = subprocess.check_output(["ar", "t", archive], cwd=out, text=True)
    return [Path(line) for line in listing.splitlines()]


def check_archive(out, directory, required):
    names = {path.name for path in archive_members(out, directory)}
    archive = directory + "/built-in.a"
    if not names.intersection(required):
        raise ValueError(f"{archive}: no built-in driver object")
    print(f"{archive}: {', '.join(sorted(names.intersection(required)))}")


def require_members(out, directory, needed):
    # Kbuild 6.1 uses thin archives. Leftover object files alone are not evidence.
    members = {(out / p).resolve() for p in archive_members(out, directory)}
    for name in needed:
        obj = out / directory / name
        if obj.resolve() not in members or not obj.is_file() or not obj.stat().st_size:
            raise ValueError(f"{directory}/built-in.a: missing or empty {name}")
    print(f"{directory}/built-in.a: " + ", ".join(needed))
    return members


def check_security_archive(out, bbg):
    needed = ["selinux/hooks.o"]
    needed.extend(f"landlock/{n}.o" for n in ("setup", "syscalls", "object", "ruleset", "cred", "ptrace", "fs"))
    if bbg:
        needed.extend(("baseband-guard/baseband_guard.o", "baseband-guard/tracing/tracing.o",
                       "baseband-guard/blkdev_helper.o"))
    members = require_members(out, "security", needed)
    if not bbg:
        directory = (out / "security/baseband-guard").resolve()
        if any(directory in member.parents for member in members):
            raise ValueError("security/built-in.a: unexpected BBG object with CONFIG_BBG disabled")


def verify_susfs_source(label, expected):
    # Like scripts/config, this source path is relative to the kernel root.
    if not expected:
        raise ValueError(f"{label}: missing GT6 SUSFS patch digest")
    actual = hashlib.sha256(Path("fs/susfs.c").read_bytes()).hexdigest()
    if actual != expected:
        raise ValueError(f"{label}: fs/susfs.c changed after GT6 patch verification")
    print(f"{label}: fs/susfs.c SHA256={actual}")


def verify(args):
    gt6 = gt6_landlock(args)
    if args.prepare_landlock:
        if gt6:
            prepare_landlock(args, read_flags((args.out / ".config").read_text()))
        return

    nomount = args.nomount == "true"
    rekernel = args.rekernel == "true"
    expected = dict(NOMOUNT=nomount, REKERNEL=rekernel, REKERNEL_NETWORK=rekernel,
                    DEVTMPFS=True)
    if args.ksu == "FinaSU":
        expected.update(KSU=True, KSU_SUSFS=True, KSU_HOOK_SUSFS_INLINE=True, KSU_SUSFS_SUS_PATH=True)
    if args.model == "OP-ACE-3-PRO-6.1.141" and args.os_version in ("C16", "A16"):
        expected["SCHED_CLASS_EXT"] = True

    flags = read_flags((args.out / ".config").read_text())
    bbg = args.bbg == "true"
    if gt6:
        expected.update(SYSFS=True, MULTIUSER=True, SECURITY=True, SECURITY_PATH=True,
                        ARCH_EPHEMERAL_INODES=False, SECURITY_LANDLOCK=True,
                        SECURITY_SELINUX=True, SECURITY_NETWORK=True, AUDIT=True,
                        NET=True, INET=True, NETWORK_SECMARK=True, BBG=bbg,
                        IKCONFIG=args.require_ikconfig or flags.get("IKCONFIG") == "y")

    def check(label, actual):
        compare(label, actual, expected)
        if gt6:
            order = ",".join(lsm_names(label, actual, bbg))
            if order != args.expected_lsm:
                raise ValueError(f"{label}: CONFIG_LSM changed: expected {args.expected_lsm}, got {order}")
            print(f"{label}: CONFIG_LSM={order}")

    stage = "final .config" if args.image else "olddefconfig"
    check(stage, flags)
    if gt6:
        verify_susfs_source(stage, args.susfs_sha256)
    if not args.image:
        return

    auto = read_flags((args.out / "include/config/auto.conf").read_text())
    check("auto.conf", auto)
    if flags.get("IKCONFIG") == "y" or auto.get("IKCONFIG") == "y":
        if flags.get("IKCONFIG") != auto.get("IKCONFIG"):
            raise ValueError("CONFIG_IKCONFIG differs between .config and auto.conf")
        check("Image", embedded_flags(args.image))
    else:
        if gt6 and b"IKCFG_ST" in args.image.read_bytes():
            raise ValueError("Image contains IKCONFIG but CONFIG_IKCONFIG is disabled")
        print("Image has no built-in IKCONFIG configured, checked .config and auto.conf")
    if nomount:
        check_archive(args.out, "fs/nomount", {"nomount.o"})
    if rekernel:
        # Depending on Kbuild, a multi-part driver is packed or flattened.
        check_archive(args.out, "drivers/rekernel", {"rekernel.o", "rekernel_main.o"})
    if gt6:
        check_security_archive(args.out, bbg)
        require_members(args.out, "fs", ["susfs.o"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--image", type=Path)
    mode.add_argument("--prepare-landlock", action="store_true")
    parser.add_argument("--soc")
    parser.add_argument("--kernel-version")
    parser.add_argument("--gki")
    parser.add_argument("--source-gki")
    parser.add_argument("--bbg", choices=("true", "false"))
    parser.add_argument("--expected-lsm")
    parser.add_argument("--susfs-sha256")
    parser.add_argument("--require-ikconfig", action="store_true")
    for flag in ("nomount", "rekernel"):
        parser.add_argument("--" + flag, choices=("true", "false"), required=True)
    for field in ("ksu", "model", "os-version"):
        parser.add_argument("--" + field, required=True)
    try:
        verify(parser.parse_args())
    except (ValueError, OSError, EOFError, zlib.error, subprocess.CalledProcessError) as exc:
        sys.exit(f"::error::Kernel configuration check failed: {exc}")


if __name__ == "__main__":
    main()
