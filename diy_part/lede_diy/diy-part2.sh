#!/bin/bash
#=================================================
# Description: LEDE DIY Part2 — 配置修改（feeds install 之后、defconfig 之前执行）
#=================================================

echo "=========================================="
echo "  LEDE DIY Part2: 配置定制"
echo "=========================================="

# Only the x86 LEDE 1.8.10 recipe audited at 326cb330 gets this mirror.
# Keep kernel.org first and preserve LEDE's archive name, hash and downloader.
erofs_recipe=tools/erofs-utils/Makefile
if [ -f "$erofs_recipe" ] && [ ! -L "$erofs_recipe" ] &&
   [ "$(sha256sum "$erofs_recipe" | cut -d' ' -f1)" = e3beb23de32a402c41c66b5d9d7bb797e12f509ac97f78b772e7dd892594fafd ]; then
  sed -i '/^PKG_SOURCE_URL=/s|$| https://sources.buildroot.net/erofs-utils/|' "$erofs_recipe" || exit 1
  echo "✓ erofs-utils 1.8.10: 已添加 Buildroot 源码镜像作为备用"
fi

# Go 软件包可按 go.mod 要求升级构建用工具链。
go_package_mk=feeds/packages/lang/golang/golang-package.mk
sed -i 's/GOTOOLCHAIN=local/GOTOOLCHAIN=auto/' "$go_package_mk" || exit 1
grep -q 'GOTOOLCHAIN=auto' "$go_package_mk" || exit 1

# 测试内核的 xt_FLOWOFFLOAD 与当前内核 API 不兼容。
SELECTED_VER=$(awk -F ':=' '/^KERNEL_PATCHVER:=/ {print $2; exit}' target/linux/x86/Makefile)
if [ -z "$SELECTED_VER" ]; then
  echo '无法确定 LEDE x86 稳定内核版本' >&2
  exit 1
fi
sed -i '/^CONFIG_TESTING_KERNEL=/d; /^# CONFIG_TESTING_KERNEL is not set$/d' .config || exit 1
echo '# CONFIG_TESTING_KERNEL is not set' >> .config
echo "✓ 使用稳定内核: $SELECTED_VER"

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

# 修改默认IP为 192.168.5.3
sed -i 's/192.168.1.1/192.168.5.3/g' package/base-files/files/bin/config_generate
echo "✓ 默认 IP: 192.168.5.3"

# 在 DISTRIB_REVISION 前插入编译日期
BUILD_DATE=$(date +%Y/%-m/%-d)
sed -i "s|DISTRIB_REVISION='|DISTRIB_REVISION='[$BUILD_DATE] |g" package/lean/default-settings/files/zzz-default-settings
echo "✓ 编译日期: $BUILD_DATE"

# ttyd 自动免密登录 root
sed -i "s|/bin/login'|/bin/login -f root'|g" feeds/packages/net/ttyd/files/ttyd.config 2>/dev/null || true
echo "✓ ttyd 免密登录"

# 清除默认密码
sed -i 's/$1$V4UetPzk$CYXluq4wUazHjmCDBCqXF.//g' package/lean/default-settings/files/zzz-default-settings 2>/dev/null || true
echo "✓ 已清除默认密码"

# GHFU 默认值、平台标记和服务端校验由 feeds setup 统一管理。

echo "DIY Part2 完成！"
