# 增量编译与验证

该工作流仍在每天北京时间 03:17 及手动运行时编两套 x86/64 固件。推送时读取 `before..after` 的完整 Git 树差异；仅某平台配置、seed、依赖清单或 DIY 目录的变动只编该平台。跨平台重命名按删除和新增两端处理；共享脚本、顶层 `files/`、未知路径、首次推送和无法取得的差异保守地编两套。列出的纯文档变更只运行轻量规划作业。

**三层缓存均非发布资产。** 仅 master、非 SSH 调试的可信构建参与；不会读旧的 `:latest`、缓存 runner 主目录、GITHUB_TOKEN、固件、目标 rootfs、私钥目录或整棵目标内核树。Docker 仍在宿主机；大缓存用 ORAS 直接读写 OCI，不需在 Docker data-root 同时保留导出 tar 和镜像。

| 层 | 何时保存 | 内容 / 失效边界 |
| --- | --- | --- |
| GHCR `base` | `tools/compile`、`toolchain/compile` 均成功后，正式固件编译前 | 仅 host 工具和 toolchain 的 build/staging 目录，不含 downloads、hostpkg 或任何 target 产物。平台、架构、路径、宿主环境、实际配置和工具链输入必须匹配。与工具链无关的应用 feed 更新或每日固件日期可跨越。 |
| GHCR `full` | 完整编译、manifest、EFI/摘要以及 GitHub 发布成功后 | 除以上基础目录，还含允许的 hostpkg、zlib/xz/zstd/libpng/bzip2 的目标构建目录（不含最终打包目录/已签名包）。精确匹配实际源码、feeds commit 和工作树、配置、DIY 与宿主环境。不会回放 target staging、rootfs、bin 或旧固件。旧日期、源码与配置不能冒充当日构建。 |
| Actions ccache | 成功后；单目录最多 2 GB | 上游实际 `CONFIG_CCACHE=y`，目录 `openwrt/.ccache`，只在临时源码中开放该 Kconfig 选项，不启用其他 DEVEL 选项；编译命令强制 `CCACHE_COMPILERCHECK=content`。相同编译器命名空间可跨应用 feed/日期尝试使用；ccache 自行核验编译器、源码、头文件与参数。内核走上游的 `KERNEL_CC/TARGET_CC`，复用符合 ccache 条件的编译对象，不复用旧内核镜像或密钥。 |

宿主键取自安装依赖之后，包含 runner 镜像、系统架构、已安装软件版本（含 libc）、实际编译/链接工具、Python、ccache 和有效 config。变动导致冷编译是正确行为，不应用旧键勉强命中。启用后若需确认配置内容，以实际 defconfig 和发布 manifest 为准。构建中会打印三个键和 cache kind，编译结束记录本轮 hit/miss 与落盘容量。缓存没有被设计为省掉所有打包、签名或镜像校验。

**真实下载与时间戳**：每轮先下载 tools/toolchain 并记录文件名与 SHA-256，再完成全量下载、记录完整清单指纹。前者约束基础和编译器缓存，后者进一步约束完整快照。`dl/` 不从 OCI 回放：以重复下载/读取的成本，防止同名源文件换了内容仍沿用旧编译。只有所有身份键都取得后，才在一次性 checkout 中将源码配方与顶层已验下载文件的时间统一到固定过去时刻，不触碰编译目录；这是因为两套上游默认的 prepared stamp 会对文件路径和纳秒 mtime 建键。内容/路径、重命名和删除由独立的 SHA/键检查负责，不能单凭相同 mtime 命中。下载或源码无法安全建立指纹时正常冷编；不使用不完整的键。

**并发及校验**：GHCR 专用包 `openwrt-cache-v2-{平台}-x86_64` 的标签带类型、完整键、run number 和 attempt；没有共享可写指针。优先读精确兼容的成功缓存，再试基础缓存，按 run/attempt 排序而非上传完成时间。压缩与分块逐段检查退出码；读取时校验清单、完整连续分块、大小、SHA-256 和实际解压。只在隔离解压完成后替换允许目录，失败回滚；不能确认恢复一致时停止，而不是继续生成固件。普通缓存不可用/损坏可冷构建，不会把失败写成 full。首次启用一定是新的命名空间。

**容量/保留**：新增 GHCR 快照按不同键累积；同一键已命中且成功时无需重复存储；旧包、旧发布均不自动删除。Actions 的独立 ccache 受仓库自身缓存配额/回收规则约束。上线后先检查包体积、实际命中和传输时间，再决定是否要对 **v2 专用缓存** 单独设置保留策略。只读预览（以仓库所有者身份运行，用真实账号替换 OWNER）：

```sh
oras repo tags ghcr.io/OWNER/openwrt-cache-v2-lede-x86_64
oras repo tags ghcr.io/OWNER/openwrt-cache-v2-immortalwrt-x86_64
```

**验收与回退**：用相同 runner 镜像、依赖、源码/feeds 和配置至少比较冷、暖两次的 keys、restore 日志、ccache hit/miss 和阶段总耗时，记录 run/attempt、两个 manifest/EFI 摘要。Runner/feeds 不同不能直接当成等条件加速数据。在同一分钟产生的发布之间，以完整 tag `YYYY.MM.DD-HHMM-r<run_id>-a<attempt>-<platform>` 与精确 commit SHA 区分；不要移动已有 tag。撤回本次独立 CI 提交即恢复上版流程，不需要改固件插件或删除任何资产。

### LibreSSL 公共 CA 文件例外

run #58 的 ImmortalWrt 固件仍成功，但基础、完整 OCI 保存均被旧防泄漏规则拒绝。该日志没有输出实际路径；用两套配方固定的 LibreSSL 公开源码和原生安装钩子已确切复现同一拒绝：`staging_dir/host/etc/ssl/cert.pem` 是 host 工具的公开 CA 证书集合，并非私钥。当前仅该固定路径、普通独立文件（禁止链接）、且字节 SHA-256 等于已核验的 3.7.3 或 4.2.1 公共证书集合时，才会保留。其他 PEM（含同名、其他位置、篡改、大小写、链接和未知版本）不得凭名字进入归档；签名/下载/rootfs/固件边界不变。归档恢复亦重新核验。未匹配诊断只记录固定类别，不记录真实未知文件名、内容或 digest。

若上游 LibreSSL 升版、CA 集合改变，遵循 fail-closed：固件照常构建，但本轮专用 OCI 快照不保存。维护者应读取对应平台当前 `tools/libressl/Makefile` 的 `PKG_HASH`，从官方镜像取得并核对源码 tarball，再用原生安装钩子确认固定文件的真实路径、仅公有 X.509 证书与安装字节 SHA-256；通过双平台原安装/归档和恶意路径测试后，才能为新版本新增精确 SHA-256。切勿全局放开 `*.pem` 或接受仅以名称判断的证书。

### LEDE vlmcsd 编译回归（run #58）

LEDE #58 原生工具链成功，正式并行编译在 `package/feeds/lienol/vlmcsd` 首次报 GCC `cannot specify '-o' with '-c', '-S' or '-E' with multiple files`，全局单线程重试仍失败。固定源码 svn1113 的 `src/GNUmakefile` 原本将 `CC="ccache <compiler>"` 中的空格带入未经 shell 分组的显示宏 `-DVLMCSD_COMPILER`，把真实编译器名变成额外文件参数。本仓仅在 LEDE 当前活动 Lienol 配方安装一行源码补丁：显示宏使用真实末尾编译器 basename，编译命令仍走完整 CC（含 ccache）。原有版本/source hash、软件包配置、编译和部署逻辑不改。全局失败重试保持原样（并行→一次单线程 verbose），新增显式日志警告，方便识别 fallback 及原错误。

当前真实 Lienol 配方及 SHA-256 固定源码已复现旧错误；补丁后真实 ccache/GCC 对象测试及完整宿主源码编译均通过，未执行生成程序。CI 实际 musl GCC 13.3 完整固件仍需下一轮验收。后续源码更新若版本/哈希漂移，禁止把此补丁盲套到其他 recipe；应重新审查和验证。

### x86 固件通过校验、但 GitHub 发布故障（run #65）

ImmortalWrt #65 实际完整编译、manifest/EFI/本地 SHA 验证成功，GitHub 上传第 19 个资产时返回服务端错误，留下包含 18 个资产的未公开 draft。这不是固件重新编译失败；不得因缺失 qcow2 而发布不完整的资产集合。

后续 x86 流程仍使用原有 Release 名称、平台后缀、UTC 时间、run/attempt 标签与精确 commit SHA，成功发布的 latest 行为仍采用 GitHub API 默认值。新本仓 helper 仅面向当前 run/attempt 的唯一标签：先完成本地 checksum、profile 和 EFI 验证；建立/识别唯一 draft 并核对实际 ID、tag、SHA、名称、draft/immutable 状态；仅上传缺失资产。已存在资产必须为 uploaded、相同文件名、字节数和 GitHub 返回的 SHA-256 digest（含 sha256sums 自身），冲突、starter、未知/缺失 digest 或重复 draft 均保守停止，不删除或覆盖任何旧文件/草稿。服务端 408/429/5xx、连接中断等暂态错误采用有界等待和重试；上传失败先重新读取当前 draft 的完整资产清单，仅当目标文件仍不存在时再试一次。创建 draft 的 POST 响应丢失时只读查找并复核，查不到就停止，避免重复创建。仅资产集合完整才公开，并在结束时确认实际 Git tag 指向精确 commit；最终不能确认则本轮发布仍失败。

只在未取消且确实进入发布步骤、发布失败的本轮保留一个 recovery artifact（名称含 distro/run/attempt，3 天保留，已压缩镜像不再次压缩）。它只包含已重新通过原 release-check 的全部发布资产；同目录映射的合法别名以普通文件名保存，不归档工作目录、缓存、编译日志或签名目录。可在 Actions 对应 job 下载该 artifact 后先核对 sha256sums、profiles、manifest 与 draft 精确 SHA，单独恢复发布，无需重跑整个编译。恢复包可能有较大体积并占仓库 Actions artifact 配额，正常成功发布不上传它；取消、runner 丢失、配额/上传故障均可能使 recovery 不可用。没有自动清理历史 Release、草稿或缓存。本轮未成功发布仍保留失败结果，即使 recovery artifact 上传成功也不会把它改成成功。

x86 .ccache 的成功保存移到完整编译及本地发布清单校验之后、发布步骤之前；仍使用原有兼容键和缓存准入条件，正式编译失败不会保存，不使失败发布丢掉可复用的编译对象。GHCR full 仍按原政策仅在成功发布后保存，不扩大其准入。R66S 流程未改。

依据：GitHub REST API 2022-11-28 的 [Release](https://docs.github.com/en/rest/releases/releases?apiVersion=2022-11-28) 和 [Release assets](https://docs.github.com/en/rest/releases/assets?apiVersion=2022-11-28) 明确提供 draft/immutable、state/size/digest，以及 draft 发布与资产上传接口。#65 原 Action 的确切版本 [3bb1273](https://github.com/softprops/action-gh-release/blob/3bb12739c298aeb8a4eeaf626c5b8d85266b0e65/src/github.ts) 的默认覆盖策略及重复 draft 清理可能触发删除，故本仓改为无需删除的受约束流程。实际线上新 helper 的 GitHub API、artifact 下载与真实暖缓存仍需后续 CI 验证。
