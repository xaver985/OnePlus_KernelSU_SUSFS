# 内核源码的保存与分发

本流程适用于采用新版打包步骤的 Custom 和批量构建。它保存每个内核的源码快照，供复核和重建。公开仓库的 Actions 产物也可被其他用户下载，构建前请先核对[各组件的许可](../LICENSING.md)和下方清单。

## 找到与 ZIP 配套的源码

- 在同一次 Actions 运行中，下载 `<前缀>-AnyKernel3.zip` 和 `<前缀>-Source`。只解开后一个 Actions 外层 ZIP，将其中的 `<前缀>-Source.tar.gz`、`SHA256SUMS` 与原刷机 ZIP 放在同一目录，运行 `sha256sum -c SHA256SUMS`。两项都应通过。源码包不能刷入设备。
- Release 的 Assets 中按同一前缀下载 ZIP 和 `-Source.tar.gz`。对照 GitHub 资产摘要，并核对源码包中 `build.json` 的 `ZIP_SHA256` 和 `IMAGE_SHA256`。仓库标签自动生成的源码压缩包不含构建期间集成的外部代码。
- 两份 Actions 产物的保留期均设置为 90 天，可能因仓库策略、清理运行记录或手动删除而缩短。公开分发时请在与二进制同样可访问的位置持续提供配套源码。迁移或重新分享文件时保留对应关系和声明。

## 归档内容

| 路径 | 用途 |
|---|---|
| `build.json` | 运行与仓库提交、设备配置、内核及驱动版本、编译器、ZIP 和 Image 的 SHA-256 |
| `device/manifest.xml`、`device/build-flags.txt`、`device/final.config` | 实际清单、编译参数、编译后已验证的内核配置 |
| `device/kernel_platform/common` | 已应用修改的内核树。部分机型通过相对链接指向同包的 `device/kernel-X.Y` |
| `device/vendor/oplus/kernel/` | GT6 C16 的内核树通过软链接引用的 CPU 调度、锁、存储和资源控制源码，保留相对目录，不收录无关固件 |
| `device/kernel_platform/KernelSU`、`Baseband-guard` | 驱动和接口源码，BBG 随配置收录。启用的 Re-Kernel、NoMount 位于内核树中 |
| `device/AnyKernel3` | 本次实际使用的安装脚本、META-INF 和许可文件 |
| `build/`、`patches/` | 本仓构建工作流、脚本、`kernel/` 下的 Makefile、配置片段和兼容头文件、个人补丁、设备配置、清单和许可，以及外部补丁集中的源码与补丁。补丁集含未启用选项，最终状态以内核树为准 |

在干净目录中解压并保留软链接。按 `device/manifest.xml` 和 `build.json` 准备工具链，参照 `build/scripts/build/compile_kernel.sh` 和 `build/kernel/Makefile` 的编译步骤，将 `device/final.config` 放入 `common/out/.config`，按实际路径调整编译参数并复核配置。归档内的源码已打补丁，避免再跑一次补丁步骤。部分驱动从 Git 历史计算版本号，必要时在相同提交和历史的干净工作树中覆盖归档内的驱动源码，再核对版本。清单中的分支和外部下载地址可能变化，单凭分支名无法保证逐字节复现。

## 分发前检查

1. 用归档核对实际修改、设备配置、内建驱动、链接目标、构建与安装脚本、修改说明和版权声明。确认在独立环境中能取得所需源码和工具。脚本排除 Git 元数据、编译输出目录、常见密钥和日志，不要在源码目录存放凭据或个人资料。
2. 归档没有收齐任意第三方二进制的源码。单独核查 AnyKernel3 的工具（尤其是 `getevent`）、管理器 APK、配套模块、预编译 `.ko` 和厂商依赖。按许可补全实际使用版本的源码、构建材料及必要声明。授权或源码仍有缺口的组件暂缓分发。
3. 构建先上传源码，再上传内核和调试包。Release 在生成标签前按本次运行和机型检查配对，再逐份下载并比对两个文件的 SHA-256。所有源码上传成功后才上传内核等资产，全部成功才公开草稿。若中途失败，请检查残留标签和草稿，避免发布不完整的资产。多机型构建会增加传输时间和存储量。

历史 Custom #17 和 [#18](https://github.com/xaver985/OnePlus_KernelSU_SUSFS/actions/runs/52091145601) 没有这套快照。请保留原始记录，按当时的实际输入核实材料缺口。新构建产生的源码包只能对应新构建。
