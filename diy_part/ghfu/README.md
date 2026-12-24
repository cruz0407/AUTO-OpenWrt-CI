# AUTO-OpenWrt-CI GHFU 下游安全集成（两平台）

原 feed smallprogram/luci-app-ghfu 1.3.3-r1，已核 revision 1f06bd2ffc6f897a71d96543faa99767833be5f1。原 DIY 使用 ghfu.@ghfu[0].repo（实际 controller 读取 ghfu.main.github_repo），原 GHFU 取整个仓库 /releases/latest，回退也未区分平台；下载信任客户端 URL、SHA256，升级只查文件名。UI 下载完成后自动倒数执行。新下游 package 1.3.3-r2：

- 新安装使用 cruz0407/AUTO-OpenWrt-CI。首次启动只修正缺失、空或旧 upstream 默认 github_repo，保留用户其他明确自定义 repo、keep_config、timeout；修正旧默认时清理旧 selected_release。无法区分用户刻意设置为与旧出厂值完全相同的 repo，这个值按旧默认迁移。
- 从固件随 GHFU 包安装的 /usr/share/ghfu/platform（非 UCI/UI 配置）读取 lede/immortalwrt，再读实际 x86/64 target、/proc/mounts 的 squashfs/ext4 和当前 EFI/BIOS。不支持/识别不出状态即拒绝。仅选择本平台最新稳定发布（保留 -lede/-immortalwrt 后缀），只接受现有 filesystem/boot mode 对应的 generic combined[-efi].img.gz。LEDE 目前只有 squashfs combined-efi，BIOS/ext4 如无对应镜像拒绝。rootfs 单独分区、ISO、qcow2/vmdk、另一平台一概不提供升级。
- 完整发布要求所有原始资产状态 uploaded、正数大小、真实 GitHub release URL、API SHA256 digest；需 config/feeds/version.buildinfo、平台 manifest、profiles.json、sha256sums 和对应 combined 镜像。经 API digest+字节数验证的 sha256sums 必须列齐并与每个资产 digest 相符，所选图像须与同样校验的 profiles.json target/arch/prefix/filesystem/type/sha256 匹配；如 profile 提供 size 也须匹配。最新同平台发布正上传或不完整即拒绝，不跨平台或回退旧版本。30 个稳定发布检索范围内找不到匹配时拒绝。
- 保存明确自定义 GitHub repo 后仍执行相同验证契约（需要该 repo 使用相同平台标记、镜像前缀与规范 release metadata；不会允许任意 URL、随便改后缀绕过）。这是对已选 GitHub 发布者及 HTTPS API 元数据的信任；不是第三方镜像代码签名/其作者真实性的独立证明。非规范仓库请走可信的手动升级。
- download 服务端重新查询并只认可同一资产；随机身份和可信 receipt 绑定 repo/tag/name/size/digest/keep_config；先 .part 下载，完整大小及 SHA256 匹配才原子改名。后端 upgrade 要用户明确确认、同 identity、同一 release 仍有效、重新读取 actual size/hash、native sysupgrade -T 通过；消费 identity 后才调用 sysupgrade。旧同名 /tmp 文件、伪 URL、客户端自填 digest/大小均不可信。下载完 UI 不再自动倒数，明确确认后才请求实际升级。未真实刷机。
- 不添加目标依赖。使用已有 LuCI/Lua、wget-ssl、sha256sum、sysupgrade。每个下载有独立临时文件；取消/失败可留待重启释放，重复下载须留足 /tmp 空间（本仓镜像约 200–330 MB；不足将安全失败）。仍保留上游 flash epoch 的新版本提示逻辑：首启未正确对时或单独升级插件可能影响提示，实际升级资格另有本轮严格门槛。未来 CI tag 只需保留平台后缀及安全字符。
- 两平台 CI feeds install 后显式验证活跃 GHFU recipe、应用确定上下文 patch（漂移失败关闭），在设备软件包安装目录放平台标记与 policy.lua。defconfig 后和实际 manifest 中必须包含 luci-app-ghfu。旧版本仍须通过可信手动方式更新到带修复的固件。
