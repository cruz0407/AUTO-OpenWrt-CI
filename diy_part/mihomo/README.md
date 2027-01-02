# 三套 LuCI 共存（不是三个透明代理同时接管网络）

两套 x86 固件都选 Clashoo、FCHomo 和 Nikki，不选 OpenClash。保持三者上游的出厂关闭设置；使用透明代理时只启用一个。更新已有系统时请自行检查已保存的服务配置。

* Nikki、FCHomo 继续使用系统包 `mihomo` 的 `/usr/bin/mihomo`。Clashoo 不提供同名虚拟包、不接管全局链接，内置 stable 位于 `/usr/libexec/clashoo/mihomo-stable`；其用户安装的 stable、alpha、smart 在 `/usr/share/clashoo/bin/`。Smart 核心不是随包附送，不能用 stable 的存在推断 Smart 策略可用。
* Clashoo 的主程序/界面随本固件更新，避免从应用内重装未经隔离的包；其内核、规则等更新保持可用。不要手工覆盖安装未隔离的 Clashoo 包。
* Clashoo 1.34 的 Concord 为可选实验内核，仍使用私有路径。仅对模板原始 YAML 做预检时，若所选内核为 Concord，则用 Clashoo 私有 stable Mihomo；正式启动/切核时继续由上游 Concord 适配器校验已编译 JSON。模板预检不会覆盖正在运行的 Concord 候选配置，也不使用系统 Mihomo。其他内核和无参数的内核查询语义不变。
* FCHomo 保留其分段式配置界面；此处不承诺任意完整 Clash YAML 可以原样导入。内置规则集帮助与图片离线打包；使用系统 pandoc，不在构建时下载可执行文件。装饰性声音留空不影响网络功能。
* 来源：两平台已使用的 `kenzok8/small`（核对版本 `1d9b6bb3298fe45f3171d164921da92a84e9d7ad`），与 [Clashoo](https://github.com/kenzok8/openwrt-clashoo/tree/56127661908b82aefe22882edb726c745e5d2b84) 和 [FCHomo](https://github.com/fcshark-org/openwrt-fchomo/tree/39f33a9434baf0225fde4293fa73c2c0fc80144e) 核对。FCHomo 的 md5.js 在镜像里原是断链，此目录保存[官方指定子模块 js-md5](https://github.com/emn178/js-md5/tree/ee1c332b607ae5cf68d8950f5a82a6c65d9f4ac4)的 build/md5-lite.min.js 和原 MIT 许可（LICENSE.txt）。
* Setup 只修改 CI 里的活动配方，不向上游提交。改变了本补丁所依据的上下文时，CI 会失败而非悄悄回退到冲突安装。defconfig 与最终 manifest 分别设门槛。
