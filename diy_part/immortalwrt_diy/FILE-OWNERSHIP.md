# ImmortalWrt APK 服务文件所有权
#56 的 rootfs 安装失败：
- Kenzo filebrowser 2.63.23-r1 和 luci-app-filebrowser 1.0-r1 都写入 /etc/config/filebrowser、/etc/init.d/filebrowser。前者用命名 UCI section config，后者用 global；不能仅删除 LuCI 的文件。
- Lienol luci-app-zerotier 1.0-r21 的旧 init 与官方 zerotier 1.16.2-r2 重叠，而且旧 UI 使用 sample_config/join/nat、旧 init 调用 iptables，官方后台用 global/network 与 fw4/nftables。
- 本平台仅：让 Kenzo LuCI 成为 FileBrowser config/init 唯一 owner（config 0600 保护，init 跟随更新）；后台保留固件内二进制。保留自定义可执行目录，只有该文件不可执行或缺失时回退固件 /usr/bin/filebrowser；初始用户/密码仅用于新数据库，不覆盖现有数据库账号；未设置初始密码时由 FileBrowser 生成随机密码。日志 0600。2.63.23 真实 CLI 的 TLS flags 是 --cert/--key。禁止可选下载器覆盖 APK 自带二进制。
- FileBrowser 老独立后台 UCI section config 若仍存在、且没有已有 global，boot uci-defaults 将其镜像为 global（原 section 留存，数据库原路径/端口/root/enabled 不变；LAN 地址无法解析时不拓宽绑定且延期迁移）。已有 global 完全不改。未在真实路由器做 sysupgrade 或原地 apk upgrade，尤其已有自定义 init、额外 LuCI 配置、旧版本 FileBrowser DB 的跨版本 schema 需备份后验证。
- ZeroTier 使用 ImmortalWrt 自带 LuCI 和官方 backend（两个 package 名、中文语言包均保留），明确 native init 单一 owner。官方 UI 可设置 network ID、enable、managed/global/default/DNS、每网络 fw4 input/forward/masq、全局 port/secret/config_path 等。原 upstream 80-zt-migration 在存在旧 join list 时将其转换成独立 network 并重命名 global、转换 nat、local_conf、移动旧持久目录；官方 81-zt-firewall 生成 nftables include，LuCI 40_luci-zerotier 清理旧 firewall script include。未修改 native 迁移或防火墙。无 join 的 legacy section、旧身份 sentinel generate、已有目标目录等边界未经实机迁移验证，不能承诺旧版 Lienol UI 完整一键升级；如从旧版迁移请备份原 UCI/identity 并核对 global/network 和 fw4 选项。
- 仅改变 ImmortalWrt。LEDE #56 已成功，保留原配置、feed 与安装流程。
- 前置脚本验证实际活跃 recipe 链接；对不符合明确旧配方上下文的版本失败关闭。修订 recipe 与源链接之后清除生成 package scan 列表；真实 defconfig 后用分支 native metadata 检查两套后台和 UI 均被选、解析到预期 recipe、中文语言包 y；发布前验证实际 manifest。
- 专项包冲突回归：tests/file_ownership_smoke.py，旧配方 stage 重复 3 文件，改后重复 0；真实 Alpine apk-tools 3.0.15-r0 安装旧 4 个专项 fixture APK exit 2，改后 exit 0。fixture 中仅编译二进制被替换为无害占位、未执行 package scripts；不是完整固件 rootfs。完整编译及原路由器使用仍待检验。
