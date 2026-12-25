# FastRhino R66S 固件

Actions → **FastRhino R66S** → **Run workflow**。一次运行分别从 LEDE master 和 ImmortalWrt openwrt-25.12 源码编译；也按独立时刻定时运行。两份固件不是通用镜像：平台都是 Rockchip RK3568（rockchip/armv8），LEDE 板型是 fastrhino_r66s，ImmortalWrt 板型是 lunzn_fastrhino-r66s。不能用于 R68S 或 x86 机器。

构建沿用对应源码的 R66S 引导配置、设备树和网口驱动，保留上游默认地址和登录行为。应用从对应 x86 配置继承 LuCI 应用、主题和中文选项，不复制 x86 硬件包、内核或 EFI 配置；不安装只适配 x86 升级流程的 GHFU。关键代理和文件服务包必须在最终清单出现才能发布。其他所选 LuCI 选项在该目标被取消的，随固件附 unavailable-luci-options.txt。这不是 x86 功能一对一的声明。

Release 标签以 -r66s 结尾并包含发行版、运行编号及尝试次数；不作为仓库全局 latest。下载对应板型的 squashfs-sysupgrade.img.gz 并按同发布的 sha256sums 检查。发布仅说明编译、设备元数据与校验和通过，不是实机刷写测试。根分区沿用当前项目的 1024 MiB 配置，设备空间还需容纳引导等分区；不要用压缩包大小估算介质容量。此流程不刷设备，不处理跨发行版迁移，不使用现有 x86 编译缓存。

独立 R66S 编译对象缓存：仅 master 在实际配置、所有源码/feeds 及实际下载归档的 SHA、构建宿主身份一致时恢复 `.ccache`，缓存键包含发行版和板型且与 x86 完全不同。以编译器内容校验模式构建，仅成功发布后保存；指纹计算失败时冷编译。无 OCI 整树恢复，也未实测跨运行暖缓存命中。
