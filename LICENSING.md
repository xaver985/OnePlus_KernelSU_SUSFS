# 许可范围与分发前核查

## 构建仓库

上游在 [520a7a80](https://github.com/LingLuo17/OnePlus_KernelSU_SUSFS/commit/520a7a80e88cb8ba53bb72788c1cc32e37304781) 添加了 [GPLv2 文本](LICENSES/GPL-2.0.txt)，提交说明提及构建脚本和衍生产物。随后 [8d48ef36](https://github.com/LingLuo17/OnePlus_KernelSU_SUSFS/commit/8d48ef369fdcddc5c84b81be30c21c0b4c72e32e) 将根 [LICENSE](LICENSE) 换为 GPLv3。

两份文本均按原样保留。现有记录不足以确认全部历史贡献均已获准改用 GPLv3，也无法据此认定可任选版本。对授权范围不明的贡献，公开分发前须向相关权利人确认。

## GT6 [Custom #18](https://github.com/xaver985/OnePlus_KernelSU_SUSFS/actions/runs/52091145601) 的组件

| 组件 | 已核实的声明与待核实事项 |
|---|---|
| Linux 6.1.141 | OnePlusOSS [COPYING](https://github.com/OnePlusOSS/android_kernel_common_oneplus_sm8650/blob/5c8c927af4bd98f35e4d0bfd5a2d1fdba30f3b56/COPYING) 指定内核整体仅适用 GPLv2，附 `Linux-syscall-note`。各文件还需核对其 SPDX 声明。 |
| 本仓 [SCX 补丁](scripts/oneplus_compat/ace3-pro-scx-lifetime.patch) | 补丁修改的三个调度器文件均标明 GPLv2，补丁本身未单列授权声明。保留原文件许可，向权利人确认补丁可随 GPLv2 内核分发。 |
| FinaSU | [根 LICENSE](https://github.com/LyraVoid/FinaSU/blob/708bf72d7864dbcb3c20ff79f09b756e5ce587eb/LICENSE) 为 GPLv3，[kernel/LICENSE](https://github.com/LyraVoid/FinaSU/blob/708bf72d7864dbcb3c20ff79f09b756e5ce587eb/kernel/LICENSE) 为 GPLv2。[上游说明](https://github.com/LyraVoid/FinaSU/blob/708bf72d7864dbcb3c20ff79f09b756e5ce587eb/README.md#L122-L123) 将 `kernel` 和 `uapi` 列为 `GPL-2.0-only`，`uapi` 头文件另有系统调用例外，其余部分为 GPLv3。 |
| AnyKernel3 | [WildKernels 版 LICENSE](https://github.com/WildKernels/AnyKernel3/blob/0b46673ae91aee8d60bd6ee257b4d56d3f6a0114/LICENSE) 分列脚本和二进制工具条款。保留脚本的版权、条件和免责声明，遵守禁止擅自背书的条款。 |

按该版 AnyKernel3 的[工具清单](https://github.com/WildKernels/AnyKernel3/blob/0b46673ae91aee8d60bd6ee257b4d56d3f6a0114/LICENSE#L37-L126)，`busybox` 仅适用 GPLv2，`magiskboot`、`magiskpolicy` 为 GPLv3 或更新版本，`fec`、`lptools_static`、`snapshotupdater_static` 为 Apache-2.0，`httools_static` 为 MIT。清单未列出 [`tools/getevent`](https://github.com/WildKernels/AnyKernel3/commit/287c4b33290704f558edbd169fa955fbe60bb6de)，其许可和源码来源待确认。

## 公开分发前

按实际 ZIP、APK 和模块逐项核对版本、许可证、版权声明及修改记录，包括 SUSFS 和可选驱动。依各自条款随附必要声明，并按[对应源码指引](docs/corresponding-source.md)提供匹配的源码、补丁、配置和构建脚本。授权或源码义务尚未核实的组件应暂缓分发。
