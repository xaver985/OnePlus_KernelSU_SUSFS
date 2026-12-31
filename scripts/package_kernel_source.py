"""Keep the post-patch kernel tree and build inputs alongside one verified ZIP."""

import hashlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import tarfile


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def source_only(member):
    # tarfile never follows links. Keep relative in-tree links (including
    # KSU, BBG and NoMount), without exporting host paths or build output.
    name = Path(member.name).name
    if name in {".git", ".github", ".ssh", ".env", ".netrc", ".git-credentials",
                "out", "__pycache__", "Image", "id_rsa", "id_ed25519"}:
        return None
    if name.startswith(".env.") or name.endswith((
            ".log", ".key", ".pem", ".p12", ".jks", ".keystore", ".ko", ".apk")):
        return None
    # The patch repository also ships ccache and precompiled device tools.
    if member.name.startswith("patches/") and not member.isdir():
        if not (name.endswith((".patch", ".diff", ".sh", ".py", ".c", ".h", ".S", ".mk"))
                or name.startswith(("LICENSE", "COPYING", "README", "NOTICE"))
                or name in {"Makefile", "Kbuild", "Kconfig", ".wild-upstream-sha"}):
            return None
    if member.issym():
        target = os.path.normpath(os.path.join(os.path.dirname(member.name), member.linkname))
        if not target.startswith(member.name.split("/", 1)[0] + "/"):
            raise ValueError(f"Unsafe source link: {member.name} -> {member.linkname}")
    elif not (member.isfile() or member.isdir() or member.islnk()):
        raise ValueError(f"Unexpected source entry: {member.name}")
    return member


def add_repository(archive, workspace, revision):
    # Use tracked files from the run's commit, never the checkout's .git,
    # other jobs' downloads or the runner's environment.
    data = subprocess.check_output([
        "git", "archive", "--prefix=build/", revision, "--", "scripts", "kernel", "configs",
        "manifests", "devices.yml", ".github", "LICENSE", "LICENSES", "LICENSING.md",
        "docs/corresponding-source.md",
    ], cwd=workspace)
    with tarfile.open(fileobj=io.BytesIO(data)) as repo:
        for item in repo:
            archive.addfile(item, repo.extractfile(item) if item.isfile() else None)


def add_sources(archive, workspace, device, config):
    platform = device / "kernel_platform"
    common = platform / "common"
    kernel = common.resolve(strict=True)
    ksu = platform / "KernelSU"
    ak3 = device / "AnyKernel3"
    # Some MediaTek manifests link common to a sibling kernel-X.Y.
    if kernel != common and not (kernel.parent == device and
                                 re.fullmatch(r"kernel-\d+\.\d+", kernel.name)):
        raise ValueError("Unexpected kernel source location")
    if not (kernel / "drivers/kernelsu").samefile(ksu / "kernel"):
        raise ValueError("KernelSU source does not match the linked driver")
    if config.get("bbg") and not (kernel / "security/baseband-guard").samefile(platform / "Baseband-guard"):
        raise ValueError("BBG source does not match the linked driver")

    def add(path, name=None):
        # Check parent components too. tarfile only avoids dereferencing the
        # last component when a subtree is supplied as a separate input.
        if path.resolve(strict=True) != path:
            raise ValueError(f"Unexpected redirected source path: {path}")
        if path.is_file() and not path.stat().st_size:
            raise ValueError(f"Empty source input: {path}")
        archive.add(path, name or f"device/{path.relative_to(device)}", filter=source_only)

    add(device / "manifest.xml")
    add(device / "build-flags.txt")
    add(kernel / "out/.config", "device/final.config")
    if common != kernel:
        archive.add(common, "device/kernel_platform/common", filter=source_only)
    add(kernel)
    # The GT6 tree links Kbuild inputs into the separate OnePlus vendor
    # checkout. Preserve those paths without following arbitrary symlinks
    # or copying unrelated firmware and prebuilt vendor modules.
    if (config.get("model") == "OP-ACE-3-PRO-6.1.141" and
            config.get("os_version") == "C16" and config.get("soc") == "pineapple"):
        vendor = device / "vendor/oplus/kernel"
        links = {
            "kernel/oplus_cpu": "cpu",
            "kernel/locking/oplus_locking.c": "synchronize/oplus_locking.c",
            "kernel/locking/locking_main.h": "synchronize/oplus_locking.h",
            "drivers/soc/oplus/storage": "storage",
            "drivers/soc/oplus/oplus_resctrl": "oplus_performance_5.10/oplus_resctrl",
        }
        for entry, relative in links.items():
            link = kernel / entry
            if not link.is_symlink():
                continue
            target = vendor / relative
            if link.resolve(strict=True) != target:
                raise ValueError(f"Unexpected GT6 vendor link: {entry}")
            if relative == "storage":
                for item in ("Kconfig", "Makefile", "common", "include"):
                    add(target / item)
            else:
                add(target)
    add(ksu / "kernel")
    if (ksu / "uapi").is_dir():
        add(ksu / "uapi")
    if config.get("bbg"):
        add(platform / "Baseband-guard")
    if (platform / "build/kernel").is_dir():
        add(platform / "build/kernel")
    for item in ("LICENSE", "anykernel.sh", "tools/ak3-core.sh", "META-INF"):
        add(ak3 / item)

    patches = workspace / "kernel_patches"
    add(patches, "patches/kernel_patches")
    susfs = workspace / "susfs4ksu"
    if config.get("susfs"):
        add(susfs / "kernel_patches", "patches/susfs4ksu/kernel_patches")
    for root, prefix in [(ksu, "device/kernel_platform/KernelSU"),
                         (susfs, "patches/susfs4ksu")]:
        for pattern in ("LICENSE*", "COPYING*", "README*"):
            for path in root.glob(pattern):
                add(path, f"{prefix}/{path.name}")


def package(env):
    workspace = Path(env["GITHUB_WORKSPACE"]).resolve()
    device = Path(env["CONFIG_FOLDER"])
    if device.parent != workspace or device.resolve() != device:
        raise ValueError("Invalid device directory")
    config = json.loads(env["DEVICE_JSON"])
    zip_name = env["ZIP_NAME"]
    if not re.fullmatch(r"[^/\\\r\n]+-AnyKernel3\.zip", zip_name):
        raise ValueError("Invalid kernel ZIP name")
    artifacts = device / "artifacts"
    binary = artifacts / zip_name
    if binary.resolve() != binary or sha256(binary) != env["ZIP_SHA256"]:
        raise ValueError("Kernel ZIP does not match the verified build")
    source = artifacts / "source"
    source.mkdir()
    output = source / (zip_name.removesuffix("-AnyKernel3.zip") + "-Source.tar.gz")
    metadata = {key: env.get(key) for key in (
        "GITHUB_REPOSITORY", "GITHUB_SHA", "GITHUB_RUN_ID", "GITHUB_RUN_ATTEMPT",
        "ZIP_NAME", "ZIP_SHA256", "IMAGE_SHA256", "KERNEL_SRC_HASH12", "KERNEL_RELEASE",
        "KSU_VARIANT", "KSUVER", "KSU_COMMIT_SHA", "SUSFS_COMMIT_SHA", "SUSVER",
        "CLANG_VERSION", "EFFECTIVE_BUILD_TIMESTAMP", "USE_REKERNEL", "USE_NOMOUNT",
    )}
    payload = json.dumps({**metadata, "device": config}, indent=2).encode()
    with tarfile.open(output, "x:gz", compresslevel=3, dereference=False) as archive:
        info = tarfile.TarInfo("build.json")
        info.size = len(payload)
        archive.addfile(info, io.BytesIO(payload))
        add_repository(archive, workspace, env["GITHUB_SHA"])
        add_sources(archive, workspace, device, config)
    checksums = f"{env['ZIP_SHA256']}  {zip_name}\n{sha256(output)}  {output.name}\n"
    (source / "SHA256SUMS").write_text(checksums)
    print(checksums, end="")


if __name__ == "__main__":
    package(os.environ)
