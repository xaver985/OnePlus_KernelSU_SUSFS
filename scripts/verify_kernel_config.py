#!/usr/bin/env python3
"""Check intended built-ins before compilation and again on the actual Image."""

import argparse
import gzip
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


def check_archive(out, directory, required):
    # Kbuild thin archives can contain paths relative to the object tree.
    archive = directory + "/built-in.a"
    listing = subprocess.check_output(["ar", "t", archive], cwd=out, text=True)
    names = {Path(line).name for line in listing.splitlines()}
    if not names.intersection(required):
        raise ValueError(f"{archive}: no built-in driver object")
    print(f"{archive}: {', '.join(sorted(names.intersection(required)))}")


def verify(args):
    nomount = args.nomount == "true"
    rekernel = args.rekernel == "true"
    expected = dict(NOMOUNT=nomount, REKERNEL=rekernel, REKERNEL_NETWORK=rekernel,
                    DEVTMPFS=True)
    if args.ksu == "FinaSU":
        expected.update(KSU=True, KSU_SUSFS=True, KSU_HOOK_SUSFS_INLINE=True)
    if args.model == "OP-ACE-3-PRO-6.1.141" and args.os_version in ("C16", "A16"):
        expected["SCHED_CLASS_EXT"] = True

    flags = read_flags((args.out / ".config").read_text())
    compare("final .config" if args.image else "olddefconfig", flags, expected)
    if not args.image:
        return

    auto = read_flags((args.out / "include/config/auto.conf").read_text())
    compare("auto.conf", auto, expected)
    if flags.get("IKCONFIG") == "y" or auto.get("IKCONFIG") == "y":
        if flags.get("IKCONFIG") != auto.get("IKCONFIG"):
            raise ValueError("CONFIG_IKCONFIG differs between .config and auto.conf")
        compare("Image", embedded_flags(args.image), expected)
    else:
        print("Image has no built-in IKCONFIG configured, checked .config and auto.conf")
    if nomount:
        check_archive(args.out, "fs/nomount", {"nomount.o"})
    if rekernel:
        # Depending on Kbuild, a multi-part driver is packed or flattened.
        check_archive(args.out, "drivers/rekernel", {"rekernel.o", "rekernel_main.o"})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("out", type=Path)
    parser.add_argument("--image", type=Path)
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
