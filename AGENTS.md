# OnePlus_KernelSU_SUSFS 维护约定

## 工作范围

- 先检查分支、HEAD 和工作区，保留已有改动。按用户要求区分只读评估、本地修改和远端操作。
- 推送、触发或重跑 Actions、发布和刷机分别需要用户明确授权。授权推送不包含手动构建。推送前检查工作流是否会自动启动。

## 设备与兼容性

- 真我 GT6（Android 16）沿用 `configs/c16/OnePlus-Ace3-Pro-6.1.141.json`，内核为 6.1.141，GKI 为 `android14-6.1`。Custom 仅选择 `op_model_c16` 下的 `OnePlus-Ace3-Pro-6.1.141`。不要将单机修复扩展到其他机型或覆盖公共默认值。
- 保留 `scripts/oneplus_compat/ace3-pro-scx-lifetime.patch` 和 `apply_kernel_fixes.py` 中的 SCX 修复逻辑。该补丁仅用于 `OP-ACE-3-PRO-6.1.141` 的 `C16` 配置（旧标识 `A16`），须核对 `pineapple` 与 6.1.141。若补丁失配，检查任务创建、取消和释放路径，不得静默跳过。用补丁日志或源码确认修复，不能只看 `CONFIG_SCHED_CLASS_EXT=y`。
- 保持 FinaSU、SUSFS Inline 和 AnyKernel3 兼容。FinaSU 2.2 的回退仅关闭独立 Path Hide。升级时复核接口、管理器与内核版本，避免重复调用兼容脚本。

## 构建与验证

- 同时核对 Custom 和 Release 的 `use_nomount`、`use_rekernel`、`clean_build`。复合动作显式比较布尔字符串。保留 `clean_build` 到 `clean` 的映射，跳过 `prepare_ccache` 时仍应允许满足其余条件的构建运行。
- 保留 `scripts/integrate_optional_driver.sh` 的源码、Kconfig、Makefile 检查和失败回滚。两个驱动均默认关闭。启用时要求内建，关闭时不得残留启用项。Re-Kernel 同时核对网络子项。
- 保留 `scripts/verify_kernel_config.py` 的两次检查。先查 `olddefconfig` 后的 `.config`，再查编译后的 `.config`、`auto.conf` 和已启用驱动的归档。启用 IKCONFIG 时核对 Image 内嵌配置。校验失败即停止打包，AnyKernel3 只使用已验证的 Image。

## 同步与测试

- 同步时从本仓当前基线开临时分支，先比较 `LingLuo17/OnePlus_KernelSU_SUSFS` 的 `main`，按需评估 `dev`。检查文本冲突、重复补丁和调用顺序。上游已有等效修复时，先给出源码证据和回归结果。
- 修改后在仓库根目录运行以下离线检查。行为变更需补相应回归测试。报告差异、通过数、跳过项、失败原因和未验证范围，分开说明离线测试、实际编译与真机结果。

```bash
python3 -B -m unittest discover -s tests -v
bash -n scripts/integrate_optional_driver.sh
git diff --check HEAD
```
