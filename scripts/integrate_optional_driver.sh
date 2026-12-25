#!/usr/bin/env bash
# Run as its own process. An "if ( ... )" around the installation would
# suppress errexit and let a successful defconfig edit mask a failed clone.
set -euo pipefail

fail() { echo "::error::$*" >&2; exit 1; }
require() {
    grep -Eq "^[[:space:]]*$2[[:space:]]*(#.*)?$" "$1" ||
        fail "Missing active rule in $1: $2"
}

driver=$1
case "$driver" in
    rekernel) parent=drivers; source_dir=drivers/rekernel; flags=(REKERNEL REKERNEL_NETWORK) ;;
    nomount)  parent=fs; source_dir=NoMount; flags=(NOMOUNT) ;;
    *) fail "Unknown optional driver: $driver" ;;
esac

cd "$COMMON_KERNEL_FOLDER"
root=$PWD
dir="$parent/$driver"
defconfig=arch/arm64/configs/gki_defconfig
tmp=$(mktemp -d "$RUNNER_TEMP/$driver.XXXXXXXX")
installing=false
cleanup() {
    local status=$?
    set +e
    if (( status != 0 )); then echo "::error::$driver setup failed (exit $status)" >&2; fi
    if (( status != 0 )) && [[ $installing == true ]]; then
        cd "$root" || exit 1
        cp -p "$tmp/original/"{Kconfig,Makefile} "$parent/"
        cp -p "$tmp/original/gki_defconfig" "$defconfig"
        # Only these paths were absent before this invocation.
        if [[ $driver == nomount ]]; then rm -f fs/nomount; fi
        rm -rf -- "$source_dir"
    fi
    rm -rf -- "$tmp"
    exit "$status"
}
trap cleanup EXIT

verify_tree() {
    local flag obj part
    local -a objects
    require "$parent/Kconfig" "source[[:space:]]+\"$dir/Kconfig\""
    local rule='obj-\$\(CONFIG_'"${flags[0]}"'\)[[:space:]]*\+=[[:space:]]*'
    require "$parent/Makefile" "$rule$driver/"
    require "$dir/Makefile" "$rule$driver\\.o"
    for flag in "${flags[@]}"; do
        require "$dir/Kconfig" "(menu)?config[[:space:]]+$flag"
    done
    if [[ $driver == nomount ]]; then
        [[ -L $dir && -d $dir && $dir -ef NoMount/kernel/src && -s $dir/nomount.c ]] ||
            fail "Invalid NoMount source or link"
    else
        [[ ! -L $dir && -s $dir/rekernel_binder.c ]] || fail "Invalid Re-Kernel source"
        # Validate the actual split object list, not matches in comments.
        read -ra objects < <(sed -En 's/#.*//; s/^[[:space:]]*rekernel-y[[:space:]]*:?=[[:space:]]*//p' "$dir/Makefile") ||
            fail "Missing rekernel-y list"
        for part in main binder netlink signal netfilter; do
            [[ " ${objects[*]} " == *" rekernel_$part.o "* ]] || fail "Missing rekernel_$part.o"
        done
        for obj in "${objects[@]}"; do
            [[ $obj == *.o && -s $dir/${obj%.o}.c ]] || fail "Missing source for $obj"
        done
        if grep -Eq '^[[:space:]]*depends on MODULES[[:space:]]*$' "$dir/Kconfig"; then
            fail "Re-Kernel still depends on MODULES"
        fi
    fi
}

if [[ -e $source_dir || -L $source_dir || -e $dir || -L $dir ]]; then
    # Never run an upstream reset/cleanup on a vendor or pre-existing tree.
    verify_tree
    for flag in "${flags[@]}"; do require "$defconfig" "CONFIG_$flag=y"; done
    echo "$driver already registered, verified existing files"
    exit 0
fi

# Stage both drivers outside the live kernel tree. Run the NoMount installer
# against copies: its --cleanup would also erase unrelated vendor lines.
mkdir "$tmp/original" "$tmp/$parent"
cp -p "$parent/Kconfig" "$parent/Makefile" "$defconfig" "$tmp/original/"
cp -p "$tmp/original/"{Kconfig,Makefile} "$tmp/$parent/"
cp -p "$tmp/original/gki_defconfig" "$tmp/gki_defconfig"
cd "$tmp"
if [[ $driver == rekernel ]]; then
    git clone --depth 1 https://github.com/Sakion-Team/Re-Kernel.git upstream
    cp -a upstream/LKM-Source "$dir"
    sed -Ei 's/^obj-m[[:space:]]*:=[[:space:]]*rekernel\.o[[:space:]]*$/obj-$(CONFIG_REKERNEL) += rekernel.o/' "$dir/Makefile"
    legacy='ccflags-$(CONFIG_REKERNEL_LEGACY_NETLINK) += -DLEGACY_NETLINK'
    grep -Fxq "$legacy" "$dir/Makefile" || printf '\n%s\n' "$legacy" >> "$dir/Makefile"
    sed -i '/^[[:space:]]*depends on MODULES[[:space:]]*$/d' "$dir/Kconfig"
    sed -i 's|#include <../android/binder_internal.h>|#include "../android/binder_internal.h"|g' "$dir/rekernel_binder.c"
    # 5.10 needs DEFINE_SHOW_ATTRIBUTE from seq_file.h.
    grep -qF '#include <linux/seq_file.h>' "$dir/rekernel_binder.c" ||
        sed -i '/#include <linux\/kprobes.h>/a #include <linux/seq_file.h>' "$dir/rekernel_binder.c"
    grep -Fxq 'source "drivers/rekernel/Kconfig"' drivers/Kconfig ||
        sed -i '/^endmenu$/i source "drivers/rekernel/Kconfig"' drivers/Kconfig
    entry='obj-$(CONFIG_REKERNEL) += rekernel/'
    grep -Fxq "$entry" drivers/Makefile || printf '\n%s\n' "$entry" >> drivers/Makefile
    repo=upstream
else
    curl -fsSL --retry 5 --retry-delay 5 --retry-all-errors \
        https://raw.githubusercontent.com/maxsteeel/nomount/refs/heads/master/kernel/setup.sh -o setup.sh
    bash setup.sh master
    repo=NoMount
fi
verify_tree
revision=$(git -C "$repo" rev-parse HEAD)
for flag in "${flags[@]}"; do
    sed -i -E "/^(CONFIG_$flag=|# CONFIG_$flag is not set$)/d" gki_defconfig
    printf '\nCONFIG_%s=y\n' "$flag" >> gki_defconfig
done

cd "$root"
installing=true
mv -T "$tmp/$source_dir" "$source_dir"
if [[ $driver == nomount ]]; then ln -s ../NoMount/kernel/src fs/nomount; fi
cp -p "$tmp/$parent/"{Kconfig,Makefile} "$parent/"
cp -p "$tmp/gki_defconfig" "$defconfig"
verify_tree
for flag in "${flags[@]}"; do require "$defconfig" "CONFIG_$flag=y"; done
installing=false
echo "$driver source registered at $revision. Configuration will be checked after olddefconfig."
