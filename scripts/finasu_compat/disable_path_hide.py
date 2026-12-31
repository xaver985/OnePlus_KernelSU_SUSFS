"""Select FinaSU's unsupported standalone Path Hide branch. Keep SUSFS Inline."""

import re
import sys
from pathlib import Path


# Port of LingLuo17/OnePlus_KernelSU_SUSFS 118f431b + a40e4cfa.
# The fallback never calls the version-dependent SUSFS helpers, so it needs
# neither the ARM64 code nor its private prototypes outside the ARM64 guard.
GUARD = "#if defined(__aarch64__)\n"
# FinaSU 2.3 already selects the unsupported branch when SUSFS SUS_PATH is built in.
NATIVE = "#if defined(__aarch64__) && defined(__NR_openat2) && !defined(CONFIG_KSU_SUSFS_SUS_PATH)\n"
DISABLED = "#if 0 /* Standalone FinaSU Path Hide disabled */\n"
HELPER = r"\bsusfs_is_(?:fuse_dirent|inode)_sus_path\b"


def select_fallback(text: str) -> str:
    guards = (GUARD, DISABLED, NATIVE)
    if sum(text.count(line) for line in guards) != 1:
        raise ValueError("unexpected ARM64 guard")
    header, guard, body = text.partition(next(line for line in guards if line in text))
    # In FinaSU 2.2 this is the outermost and last #else. Refuse a changed
    # layout rather than silently losing the status API or lifecycle stubs.
    fallback_match = re.search(r"\n#else\n([^#]*)\n#endif\s*\Z", body)
    if not fallback_match:
        raise ValueError("missing standalone feature fallback")
    fallback = re.sub(r"//[^\n]*|/\*.*?\*/", "", fallback_match[1], flags=re.S)
    required = (
        "ksu_path_hide_handle(", "KSU_PATH_HIDE_OP_STATUS", "cmd->supported = 0;",
        "return -EOPNOTSUPP;", "ksu_path_hide_init(", "ksu_path_hide_exit(",
    )
    if not all(item in fallback for item in required):
        raise ValueError("unexpected unsupported branch")
    if guard == NATIVE:
        # validate_manager_config.sh and the post-build gate require SUS_PATH=y.
        return text
    header = re.sub(rf"^extern bool {HELPER}\([^;\n]*\);\n", "", header, flags=re.M)
    if re.search(HELPER, header + fallback):
        raise ValueError("unexpected SUSFS helper outside disabled branch")
    return header + DISABLED + body


def main(kernel: Path) -> None:
    source = kernel / "feature/path_hide.c"
    if not source.is_file():
        if "feature/path_hide.o" in (kernel / "Kbuild").read_text(encoding="utf-8"):
            raise ValueError("Kbuild requires missing feature/path_hide.c")
        print("FinaSU has no standalone Path Hide, skipping")
        return
    original = source.read_text(encoding="utf-8")
    updated = select_fallback(original)
    if NATIVE in updated:
        print("FinaSU native Path Hide guard verified; SUSFS SUS_PATH required")
        return
    if updated != original:
        source.write_text(updated, encoding="utf-8")
    print("Disabled standalone FinaSU Path Hide, retained SUSFS Inline")


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]))
    except (OSError, ValueError) as error:
        sys.exit(f"::error::FinaSU path_hide.c: {error}")
