#!/bin/bash
#=================================================
# Description: ImmortalWrt DIY Part2 — 配置修改（feeds install 之后、defconfig 之前执行）
#=================================================

echo "=========================================="
echo "  ImmortalWrt DIY Part2: 配置定制"
echo "=========================================="

# 本平台使用 APK。仅纠正LuCI Design 主题已确认不合法的旧版本号。
# 此时第三方包已就位；在 make defconfig / download 之前更新打包元数据。
python3 "$(dirname "$0")/fix-luci-apk-versions.py" || exit 1

# Go 软件包可按 go.mod 要求升级构建用工具链。
go_package_mk=feeds/packages/lang/golang/golang-package.mk
sed -i 's/GOTOOLCHAIN=local/GOTOOLCHAIN=auto/' "$go_package_mk" || exit 1
grep -q 'GOTOOLCHAIN=auto' "$go_package_mk" || exit 1

# 修改默认IP为 192.168.5.3
sed -i 's/192.168.1.1/192.168.5.3/g' package/base-files/files/bin/config_generate
echo "✓ 默认 IP: 192.168.5.3"

# 在 DISTRIB_REVISION 前插入编译日期
BUILD_DATE=$(date +%Y/%-m/%-d)
sed -i "s|DISTRIB_REVISION='|DISTRIB_REVISION='[$BUILD_DATE] |g" package/base-files/files/etc/openwrt_release 2>/dev/null || true
echo "✓ 编译日期: $BUILD_DATE"

# ttyd 自动免密登录 root（ImmortalWrt 路径可能有差异，用 find）
find . -path "*/ttyd/files/ttyd.config" -exec sed -i "s|/bin/login'|/bin/login -f root'|g" {} \; 2>/dev/null || true
echo "✓ ttyd 免密登录"

# 自动判断内核版本：testing 版本更高则启用 CONFIG_TESTING_KERNEL
KERNEL_VER=$(grep 'KERNEL_PATCHVER:=' target/linux/x86/Makefile | awk -F':=' '{print $2}' | tr -d ' ')
TESTING_VER=$(grep 'KERNEL_TESTING_PATCHVER:=' target/linux/x86/Makefile | awk -F':=' '{print $2}' | tr -d ' ')
HIGHEST=$(printf "%s\n%s" "$KERNEL_VER" "$TESTING_VER" | sort -V | tail -1)
if [ "$HIGHEST" = "$TESTING_VER" ] && [ "$TESTING_VER" != "$KERNEL_VER" ]; then
  sed -i 's/.*CONFIG_TESTING_KERNEL.*/CONFIG_TESTING_KERNEL=y/' .config
  SELECTED_VER="$TESTING_VER"
  echo "✓ 使用 testing 内核: $TESTING_VER"
else
  sed -i 's/.*CONFIG_TESTING_KERNEL.*/# CONFIG_TESTING_KERNEL is not set/' .config
  SELECTED_VER="$KERNEL_VER"
  echo "✓ 使用稳定内核: $KERNEL_VER"
fi

# 确保 .config 中的 CONFIG_LINUX_X_XX 与实际内核版本一致
CONFIGURED_KERNEL=$(grep -oP 'CONFIG_LINUX_\K[0-9_]+(?==y)' .config 2>/dev/null | head -1 | tr '_' '.')
if [ -n "$CONFIGURED_KERNEL" ] && [ "$CONFIGURED_KERNEL" != "$SELECTED_VER" ]; then
  echo "⚠ .config 内核版本 ($CONFIGURED_KERNEL) 与源码树 ($SELECTED_VER) 不一致，自动修正..."
  sed -i '/CONFIG_LINUX_[0-9]_[0-9]*=/d' .config
  KERNEL_UNDERSCORE=$(echo "$SELECTED_VER" | tr '.' '_')
  echo "CONFIG_LINUX_${KERNEL_UNDERSCORE}=y" >> .config
  echo "✓ 已修正为内核 $SELECTED_VER"
else
  echo "✓ 内核版本 $SELECTED_VER 与源码树一致"
fi

# 配置 OTA 固件更新插件 (luci-app-ghfu)
mkdir -p files/etc/uci-defaults
cat << 'EOF' > files/etc/uci-defaults/99-ghfu-config
#!/bin/sh
uci set ghfu.@ghfu[0].repo='cruz0407/AUTO-OpenWrt-CI'
uci set ghfu.@ghfu[0].enabled='1'
uci commit ghfu
exit 0
EOF
chmod +x files/etc/uci-defaults/99-ghfu-config
echo "✓ OTA 更新插件已配置"

echo "DIY Part2 完成！"
