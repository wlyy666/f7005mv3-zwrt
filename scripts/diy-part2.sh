#!/usr/bin/env bash
# 在 feeds install 之后执行（当前工作目录为 zwrt 源码根目录）
set -euo pipefail

REPO_ROOT="${REPO_ROOT:?REPO_ROOT env var is required}"
TARGET_REPO="${TARGET_REPO:-pangyuanyang-sketch/f7005mv3-zwrt}"
LAN_IP="${LAN_IP:-192.168.1.1}"
HOSTNAME="${HOSTNAME:-F7005MV3}"
SINGBOX_VERSION="${SINGBOX_VERSION:-beta}"
SINGBOX_WITH_NAIVE="${SINGBOX_WITH_NAIVE:-false}"
BUILD_DATE_TAG="${BUILD_DATE:-$(date +%Y%m%d)}"

echo ">>> [diy-part2] 安装 momo feed 包..."
./scripts/feeds install -a -p momo

sync_singbox_upstream() {
  local mk="feeds/packages/net/sing-box/Makefile"
  if [ ! -f "${mk}" ]; then
    echo "::warning::${mk} not found, skipping sing-box upstream sync"
    return 0
  fi

  if [ "${SINGBOX_VERSION}" = "feed" ]; then
    local cur_ver
    cur_ver="$(sed -n 's/^PKG_VERSION:=//p' "${mk}" | head -n1)"
    echo ">>> [diy-part2] 保持 feed 原版 sing-box: ${cur_ver}"
    [ -n "${GITHUB_ENV:-}" ] && echo "SINGBOX_RESOLVED_VERSION=${cur_ver}" >> "${GITHUB_ENV}"
    return 0
  fi

  local curl_auth=()
  if [ -n "${GITHUB_TOKEN:-}" ]; then
    curl_auth=(-H "Authorization: Bearer ${GITHUB_TOKEN}")
  fi

  echo ">>> [diy-part2] 同步 immortalwrt/packages 主线 net/sing-box 与 libs/libcronet（保证 full 版 ABI 匹配）..."
  local tmp_pkg_dir
  tmp_pkg_dir="$(mktemp -d)"
  if git clone --depth=1 --filter=blob:none --sparse -b master \
    https://github.com/immortalwrt/packages.git "${tmp_pkg_dir}" && \
    git -C "${tmp_pkg_dir}" sparse-checkout set net/sing-box libs/libcronet && \
    [ -f "${tmp_pkg_dir}/net/sing-box/Makefile" ]; then
    rm -rf feeds/packages/net/sing-box
    cp -a "${tmp_pkg_dir}/net/sing-box" feeds/packages/net/sing-box
    if [ -f "${tmp_pkg_dir}/libs/libcronet/Makefile" ]; then
      rm -rf feeds/packages/libs/libcronet
      cp -a "${tmp_pkg_dir}/libs/libcronet" feeds/packages/libs/libcronet
    fi
  else
    echo "::warning::Failed to sparse-checkout immortalwrt/packages master net/sing-box & libs/libcronet, keeping feed version"
  fi
  rm -rf "${tmp_pkg_dir}"

  local tag=""
  local api_json=""
  if [ "${SINGBOX_VERSION}" = "beta" ]; then
    echo ">>> [diy-part2] 查询 SagerNet/sing-box 最新 Beta 测试版 Release..."
    api_json="$(curl -fsSL "${curl_auth[@]}" -H "Accept: application/vnd.github+json" \
      "https://api.github.com/repos/SagerNet/sing-box/releases?per_page=30" || \
      curl -fsSL -H "Accept: application/vnd.github+json" \
      "https://api.github.com/repos/SagerNet/sing-box/releases?per_page=30")"
    tag="$(printf '%s' "${api_json}" | jq -r '([.[] | select((.prerelease == true) and (.tag_name | test("beta"; "i")))][0].tag_name) // ([.[] | select(.prerelease == true)][0].tag_name) // .[0].tag_name')"
  elif [ "${SINGBOX_VERSION}" = "latest" ]; then
    echo ">>> [diy-part2] 查询 SagerNet/sing-box 最新正式版 Release..."
    api_json="$(curl -fsSL "${curl_auth[@]}" -H "Accept: application/vnd.github+json" \
      "https://api.github.com/repos/SagerNet/sing-box/releases/latest" || \
      curl -fsSL -H "Accept: application/vnd.github+json" \
      "https://api.github.com/repos/SagerNet/sing-box/releases/latest")"
    tag="$(printf '%s' "${api_json}" | jq -r '.tag_name')"
  elif [ "${SINGBOX_VERSION}" = "prerelease" ]; then
    echo ">>> [diy-part2] 查询 SagerNet/sing-box 最新版本（含预发布版）..."
    api_json="$(curl -fsSL "${curl_auth[@]}" -H "Accept: application/vnd.github+json" \
      "https://api.github.com/repos/SagerNet/sing-box/releases?per_page=1" || \
      curl -fsSL -H "Accept: application/vnd.github+json" \
      "https://api.github.com/repos/SagerNet/sing-box/releases?per_page=1")"
    tag="$(printf '%s' "${api_json}" | jq -r '.[0].tag_name')"
  else
    tag="v${SINGBOX_VERSION#v}"
  fi

  if [ -z "${tag}" ] || [ "${tag}" = "null" ]; then
    echo "::error::无法解析 SagerNet/sing-box 目标版本号 (input=${SINGBOX_VERSION})"
    exit 1
  fi

  local target_ver="${tag#v}"
  # OpenWrt 25.12 APK v3 不允许 PKG_VERSION 含 '-' 或预发布 '.'（如 1.15.0-beta.6 -> 1.15.0_beta6）
  local apk_pkg_ver
  apk_pkg_ver="$(printf '%s' "${target_ver}" | sed -E 's/-(alpha|beta|pre|rc)\.([0-9]+)/_\1\2/i; s/-/_/g')"
  local cur_ver
  cur_ver="$(sed -n 's/^PKG_VERSION:=//p' "${mk}" | head -n1)"
  echo ">>> [diy-part2] SagerNet/sing-box 目标版本: ${target_ver} (APK PKG_VERSION: ${apk_pkg_ver}, 当前 Makefile: ${cur_ver})"

  if [ "${cur_ver}" != "${apk_pkg_ver}" ] || [ "${target_ver}" != "${apk_pkg_ver}" ]; then
    local tar_url="https://codeload.github.com/SagerNet/sing-box/tar.gz/v${target_ver}?"
    local tmp_tar="/tmp/sing-box-${target_ver}.tar.gz"
    echo ">>> [diy-part2] 下载 SagerNet/sing-box v${target_ver} 源码并计算 SHA256..."
    curl -fsSL "${tar_url}" -o "${tmp_tar}"
    local target_hash
    target_hash="$(sha256sum "${tmp_tar}" | awk '{print $1}')"
    rm -f "${tmp_tar}"

    echo ">>> [diy-part2] 更新 ${mk}: PKG_VERSION=${apk_pkg_ver}, upstream=${target_ver}, PKG_HASH=${target_hash}"
    sed -i "s|^PKG_VERSION:=.*|PKG_VERSION:=${apk_pkg_ver}|" "${mk}"
    sed -i "s|^PKG_RELEASE:=.*|PKG_RELEASE:=1|" "${mk}"
    sed -i "s|^PKG_HASH:=.*|PKG_HASH:=${target_hash}|" "${mk}"

    if [ "${apk_pkg_ver}" != "${target_ver}" ]; then
      sed -i "s|^PKG_SOURCE:=.*|PKG_SOURCE:=\$(PKG_NAME)-${target_ver}.tar.gz|" "${mk}"
      sed -i "s|^PKG_SOURCE_URL:=.*|PKG_SOURCE_URL:=https://codeload.github.com/SagerNet/sing-box/tar.gz/v${target_ver}?|" "${mk}"
      if grep -q '^PKG_BUILD_DIR:=' "${mk}"; then
        sed -i "s|^PKG_BUILD_DIR:=.*|PKG_BUILD_DIR:=\$(BUILD_DIR)/\$(PKG_NAME)-${target_ver}|" "${mk}"
      else
        sed -i "/^PKG_HASH:=/a PKG_BUILD_DIR:=\$(BUILD_DIR)/\$(PKG_NAME)-${target_ver}" "${mk}"
      fi
      sed -i "s|constant\.Version=\$(PKG_VERSION)|constant.Version=${target_ver}|g" "${mk}"
    fi
  fi

  # 校验 sing-box go.mod 需求与 feed 中默认 golang 版本兼容性（仅提示告警）
  local go_vals="feeds/packages/lang/golang/golang-values.mk"
  if [ -f "${go_vals}" ]; then
    local feed_go
    feed_go="$(sed -n 's/^GO_DEFAULT_VERSION:=//p' "${go_vals}" | head -n1)"
    local sb_go
    sb_go="$(curl -fsSL "${curl_auth[@]}" "https://raw.githubusercontent.com/SagerNet/sing-box/v${target_ver}/go.mod" 2>/dev/null | awk '/^go /{print $2; exit}' || true)"
    if [ -n "${feed_go}" ] && [ -n "${sb_go}" ]; then
      echo ">>> [diy-part2] Go 版本核对: feed golang=${feed_go}, sing-box v${target_ver} go.mod=${sb_go}"
    fi
  fi

  # 默认关闭 full 版强制依赖 Chromium libcronet（NaiveProxy 出站），避免 4 核 Runner 编译耗时暴涨 3-4 小时
  if [ "${SINGBOX_WITH_NAIVE}" != "true" ]; then
    echo ">>> [diy-part2] 禁用 sing-box 默认 libcronet (NaiveProxy) 依赖，保留全部 Go 原生 full 协议..."
    sed -i '/config SING_BOX_BUILD_NAIVE_OUTBOUND/{n;s/def_bool y/def_bool n/;}' "${mk}"
  else
    echo ">>> [diy-part2] 保留 sing-box NaiveProxy (libcronet) 依赖（将从源码编译 Chromium 网络栈）"
  fi

  # 清理包索引缓存并刷新 packages 链接，确保 OpenWrt 重新解析更新后的 Makefile
  rm -rf tmp/.packageinfo tmp/.config-package.in
  ./scripts/feeds install -f -p packages sing-box libcronet

  local final_ver
  final_ver="$(sed -n 's/^PKG_VERSION:=//p' "${mk}" | head -n1)"
  echo ">>> [diy-part2] 最终将编译 SagerNet/sing-box 版本: ${target_ver} (APK PKG_VERSION=${final_ver})"
  [ -n "${GITHUB_ENV:-}" ] && echo "SINGBOX_RESOLVED_VERSION=${target_ver}" >> "${GITHUB_ENV}"
}

sync_argon_upstream() {
  local argon_dir="feeds/luci/themes/luci-theme-argon"
  local curl_auth=()
  if [ -n "${GITHUB_TOKEN:-}" ]; then
    curl_auth=(-H "Authorization: Bearer ${GITHUB_TOKEN}")
  fi

  echo ">>> [diy-part2] 查询 jerrykuku/luci-theme-argon 原作者最新正式版 Release..."
  local argon_tag=""
  local api_json=""
  api_json="$(curl -fsSL "${curl_auth[@]}" -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/jerrykuku/luci-theme-argon/releases/latest" || \
    curl -fsSL -H "Accept: application/vnd.github+json" \
    "https://api.github.com/repos/jerrykuku/luci-theme-argon/releases/latest" || true)"

  if [ -n "${api_json}" ]; then
    argon_tag="$(printf '%s' "${api_json}" | jq -r '.tag_name // empty')"
  fi

  local clone_ref="${argon_tag:-master}"
  echo ">>> [diy-part2] 拉取 jerrykuku/luci-theme-argon (${clone_ref}) 覆盖 feed 版本..."
  local tmp_argon_dir
  tmp_argon_dir="$(mktemp -d)"
  if git clone --depth=1 -b "${clone_ref}" \
    https://github.com/jerrykuku/luci-theme-argon.git "${tmp_argon_dir}" && \
    [ -f "${tmp_argon_dir}/Makefile" ]; then
    rm -rf "${argon_dir}" feeds/luci/applications/luci-app-argon-config "${tmp_argon_dir}/.git"
    mv "${tmp_argon_dir}" "${argon_dir}"

    # 保持 Argon 默认关闭在线壁纸，避免首次无网启动拉取壁纸卡顿
    if [ -f "${argon_dir}/root/etc/config/argon" ]; then
      sed -i "s/online_wallpaper '.*'/online_wallpaper 'none'/g" "${argon_dir}/root/etc/config/argon"
    fi

    rm -rf tmp/.packageinfo tmp/.config-package.in
    ./scripts/feeds install -f -p luci luci-theme-argon
  else
    rm -rf "${tmp_argon_dir}"
    echo "::error::拉取 jerrykuku/luci-theme-argon (${clone_ref}) 失败"
    exit 1
  fi

  local final_ver
  final_ver="$(sed -n 's/^PKG_VERSION:=//p' "${argon_dir}/Makefile" | head -n1)"
  echo ">>> [diy-part2] 最终将编译 jerrykuku/luci-theme-argon 版本: ${final_ver} (ref=${clone_ref})"
  [ -n "${GITHUB_ENV:-}" ] && echo "ARGON_RESOLVED_VERSION=${final_ver}" >> "${GITHUB_ENV}"
}

sync_unishare_packages() {
  echo ">>> [diy-part2] 按需拉取 linkease 统一文件共享套件 (unishare / webdav2 / luci-app-unishare)..."

  local tmp_nas_dir
  tmp_nas_dir="$(mktemp -d)"
  if git clone --depth=1 --filter=blob:none --sparse -b master \
    https://github.com/linkease/nas-packages.git "${tmp_nas_dir}" && \
    git -C "${tmp_nas_dir}" sparse-checkout set network/services/unishare network/services/webdav2 && \
    [ -f "${tmp_nas_dir}/network/services/unishare/Makefile" ] && \
    [ -f "${tmp_nas_dir}/network/services/webdav2/Makefile" ]; then
    rm -rf package/unishare package/webdav2
    cp -a "${tmp_nas_dir}/network/services/unishare" package/unishare
    cp -a "${tmp_nas_dir}/network/services/webdav2" package/webdav2
  else
    rm -rf "${tmp_nas_dir}"
    echo "::error::拉取 linkease/nas-packages (unishare / webdav2) 失败"
    exit 1
  fi
  rm -rf "${tmp_nas_dir}"

  local tmp_nas_luci_dir
  tmp_nas_luci_dir="$(mktemp -d)"
  if git clone --depth=1 --filter=blob:none --sparse -b main \
    https://github.com/linkease/nas-packages-luci.git "${tmp_nas_luci_dir}" && \
    git -C "${tmp_nas_luci_dir}" sparse-checkout set luci/luci-app-unishare && \
    [ -f "${tmp_nas_luci_dir}/luci/luci-app-unishare/Makefile" ]; then
    rm -rf package/luci-app-unishare
    cp -a "${tmp_nas_luci_dir}/luci/luci-app-unishare" package/luci-app-unishare

    # 适配 ImmortalWrt APK v3 版本规范并补全 Lua CBI 运行时依赖
    sed -i 's/\r$//' package/luci-app-unishare/Makefile
    sed -i -E \
      -e 's|^PKG_VERSION:=([0-9]+\.[0-9]+\.[0-9]+)-r([0-9]+)$|PKG_VERSION:=\1|' \
      -e 's|^PKG_RELEASE:=[[:space:]]*$|PKG_RELEASE:=1|' \
      -e 's|^LUCI_DEPENDS:=\+unishare[[:space:]]*$|LUCI_DEPENDS:=+unishare +luci-compat +luci-lua-runtime|' \
      package/luci-app-unishare/Makefile

    # 去除与 po/zh_Hans 重复的旧版 po/zh-cn，避免翻译包重复警告
    if [ -d package/luci-app-unishare/po/zh_Hans ] && [ -e package/luci-app-unishare/po/zh-cn ]; then
      rm -rf package/luci-app-unishare/po/zh-cn
    fi
  else
    rm -rf "${tmp_nas_luci_dir}"
    echo "::error::拉取 linkease/nas-packages-luci (luci-app-unishare) 失败"
    exit 1
  fi
  rm -rf "${tmp_nas_luci_dir}"

  rm -rf tmp/.packageinfo tmp/.config-package.in
  echo ">>> [diy-part2] 已就绪: package/unishare, package/webdav2, package/luci-app-unishare"
}

remove_wireguard_and_zwrt_themes() {
  echo ">>> [diy-part2] 从 ZWRT 默认包集合中移除 WireGuard 与 Design/Bootstrap 主题..."

  # 1. 移除 ZWRT SoC 级强制 select 的 WireGuard 包
  local zte_cfg_in="target/linux/zte/image/Config.in"
  if [ -f "${zte_cfg_in}" ]; then
    sed -i -E '/select[[:space:]]+PACKAGE_(kmod-wireguard|wireguard-tools|luci-proto-wireguard)([[:space:]]|$)/d' "${zte_cfg_in}"
    echo ">>> [diy-part2] 已从 ${zte_cfg_in} 移除 WireGuard 强依赖"
  fi
  local zte_target_mk="target/linux/zte/zx279133/target.mk"
  if [ -f "${zte_target_mk}" ]; then
    sed -i -E '/^[[:space:]]*(kmod-wireguard|wireguard-tools|luci-proto-wireguard)[[:space:]]*\\?[[:space:]]*$/d' "${zte_target_mk}"
    echo ">>> [diy-part2] 已从 ${zte_target_mk} 移除 WireGuard 默认包"
  fi
  local zte_kmod_mk="package/kernel/linux/modules/zte.mk"
  if [ -f "${zte_kmod_mk}" ]; then
    sed -i -E 's/[[:space:]]*\+kmod-wireguard([[:space:]]|\\|$)/\1/g' "${zte_kmod_mk}"
    echo ">>> [diy-part2] 已从 ${zte_kmod_mk} (kmod-zte-fnoffload) 移除 +kmod-wireguard 依赖"
  fi

  # 2. 移除 pon-onus.mk 中的 luci-theme-bootstrap 与 luci-theme-design，统一改为 luci-theme-argon
  local pon_mk="target/linux/zte/image/pon-onus.mk"
  if [ -f "${pon_mk}" ]; then
    sed -i -E 's/luci-theme-bootstrap[[:space:]]+luci-theme-design/luci-theme-argon/g; s/(^|[[:space:]])luci-theme-design([[:space:]]|$)/\1\2/g; s/(^|[[:space:]])luci-theme-bootstrap([[:space:]]|$)/\1luci-theme-argon\2/g' "${pon_mk}"
    echo ">>> [diy-part2] 已将 ${pon_mk} 默认主题替换为仅保留 luci-theme-argon"
  fi

  rm -rf tmp/.packageinfo tmp/.config-package.in
}

configure_fwupdate_repo() {
  local fw_cfg="package/utils/fwupdate/files/fwupdate.config"
  local fw_uc="package/utils/fwupdate/files/fwupdate.uc"
  if [ -f "${fw_cfg}" ]; then
    sed -i "s|option repo '.*'|option repo '${TARGET_REPO}'|" "${fw_cfg}"
    echo ">>> [diy-part2] fwupdate.config 默认仓库已指向: ${TARGET_REPO}"
  fi
  if [ -f "${fw_uc}" ]; then
    sed -i "s|const DEFAULT_REPO = '.*';|const DEFAULT_REPO = '${TARGET_REPO}';|" "${fw_uc}"
    echo ">>> [diy-part2] fwupdate.uc DEFAULT_REPO 已指向: ${TARGET_REPO}"
  fi
}

apply_package_fixes() {
  echo ">>> [diy-part2] 应用已知上游包稳定性补丁..."

  # 1. 仅当 libwebsockets >= 5.1 时修复 ttyd 1.7.7 启动后立即退出问题 (openwrt/packages#31418)
  local ttyd_dir="feeds/packages/utils/ttyd"
  local lws_mk="feeds/packages/libs/libwebsockets/Makefile"
  if [ -f "${ttyd_dir}/Makefile" ] && [ -f "${lws_mk}" ] && \
     grep -Eq '^PKG_VERSION:=1\.7\.7[[:space:]]*$' "${ttyd_dir}/Makefile" && \
     grep -Eq '^PKG_VERSION:=5\.' "${lws_mk}"; then
    if [ ! -d "${ttyd_dir}/patches" ] || ! grep -rq 'uv_run' "${ttyd_dir}/patches"; then
      mkdir -p "${ttyd_dir}/patches"
      cat > "${ttyd_dir}/patches/999-fix-libwebsockets-5.1-uv-loop.patch" << 'EOF'
--- a/src/server.c
+++ b/src/server.c
@@ -610,7 +610,7 @@ int main(int argc, char **argv) {
     uv_signal_start(&signals[i], signal_cb, sig_nums[i]);
   }
 
-  lws_service(context, 0);
+  uv_run(server->loop, UV_RUN_DEFAULT);
 
   for (int i = 0; i < sig_count; i++) {
     uv_signal_stop(&signals[i]);
EOF
      echo ">>> [fix] Applied ttyd 1.7.7 libwebsockets 5.x uv_run patch."
    fi
  else
    echo ">>> [fix] Skipped ttyd lws 5.1 patch (current libwebsockets is not 5.x)."
  fi

  # 2. 关闭 GnuTLS 的 TPM2 自动探测，避免引入未声明的 TSS2 依赖
  local gnutls_mk="feeds/packages/libs/gnutls/Makefile"
  if [ -f "${gnutls_mk}" ] && ! grep -q -- '--without-tpm2' "${gnutls_mk}"; then
    sed -i '/package\.mk/a CONFIGURE_ARGS += --without-tpm2' "${gnutls_mk}"
    echo ">>> [fix] Disabled TPM2 auto-detection in gnutls."
  fi

  # 3. 守卫式兼容修复：防止未来上游升级 miniupnpd >= 2.3.12 时 musl 下调用 arc4random_uniform 编不过
  local miniupnpd_mk="feeds/packages/net/miniupnpd/Makefile"
  if [ -f "${miniupnpd_mk}" ] && grep -Eq '^PKG_VERSION:=2\.3\.12' "${miniupnpd_mk}" && \
     ! grep -q 'arc4random_uniform' "${miniupnpd_mk}" && grep -q 'Build/Prepare/Default' "${miniupnpd_mk}"; then
    awk '
      { print }
      /\$\(call Build\/Prepare\/Default\)/ && !done {
        print "\t[ ! -f $(PKG_BUILD_DIR)/miniupnpd/natpmp.c ] || $(SED) '\''s/arc4random_uniform(16384)/(unsigned short)((unsigned long)random() % 16384)/g'\'' $(PKG_BUILD_DIR)/miniupnpd/natpmp.c"
        done = 1
      }
    ' "${miniupnpd_mk}" > "${miniupnpd_mk}.tmp" && mv -f "${miniupnpd_mk}.tmp" "${miniupnpd_mk}"
    echo ">>> [fix] Applied miniupnpd 2.3.12 musl arc4random_uniform patch."
  fi

  # 4. 移除自编固件不适用的 attendedsysupgrade，并将集合中默认 bootstrap 主题替换为 argon（仅保留 Argon 主题）
  if [ -d "feeds/luci/collections" ]; then
    find feeds/luci/collections -type f -name "Makefile" -exec sed -i '/attendedsysupgrade/d' {} +
    find feeds/luci/collections -type f -name "Makefile" -exec sed -i 's/luci-theme-bootstrap/luci-theme-argon/g' {} +
  fi

  # 5. 在 LuCI 系统概览页注入编译日期标识，并将编译日期拼入静态资源 ?v= 自动失效浏览器旧 JS 缓存
  if [ -d "feeds/luci/modules/luci-mod-status" ]; then
    find feeds/luci/modules/luci-mod-status -type f -name "10_system.js" \
      -exec sed -i "s/(\(luciversion || ''\))/(\1) + (' \/ ${HOSTNAME}-${BUILD_DATE_TAG}')/g" {} +
  fi
  if [ -d "feeds/luci/modules/luci-base" ]; then
    find feeds/luci/modules/luci-base -type f -name "dispatcher.uc" \
      -exec sed -i "s/let res = { luciname, luciversion };/let res = { luciname, luciversion: luciversion + '-${BUILD_DATE_TAG}' };/g" {} +
    echo ">>> [fix] Injected build tag (${BUILD_DATE_TAG}) into luci-base dispatcher.uc for JS cache busting."
  fi

  # 6. 修复 luci-app-momo「上传配置文件」按钮在 get_paths 返回空/异常时永久转圈的问题
  local momo_js="feeds/momo/luci-app-momo/htdocs/luci-static/resources/tools/momo.js"
  local momo_profile_js="feeds/momo/luci-app-momo/htdocs/luci-static/resources/view/momo/profile.js"
  if [ -f "${momo_js}" ] || [ -f "${momo_profile_js}" ]; then
    python3 - "${momo_js}" "${momo_profile_js}" << 'PYEOF'
import os
import re
import sys

momo_js, profile_js = sys.argv[1], sys.argv[2]

if os.path.isfile(momo_js):
    with open(momo_js, "r", encoding="utf-8", newline="") as f:
        src = f.read()
    if "const defaults = {" not in src:
        pattern = re.compile(
            r"getPaths\s*:\s*async\s+function\s*\(\s*\)\s*\{\s*return\s+callMomoGetPaths\(\s*\)\s*;\s*\}",
            re.MULTILINE,
        )
        replacement = (
            "getPaths: async function () {\n"
            "        const defaults = {\n"
            "            home_dir: '/etc/momo',\n"
            "            profiles_dir: '/etc/momo/profiles',\n"
            "            subscriptions_dir: '/etc/momo/subscriptions',\n"
            "            run_dir: '/etc/momo/run',\n"
            "            run_profile_path: '/etc/momo/run/config.json',\n"
            "            log_dir: '/var/log/momo',\n"
            "            app_log_path: '/var/log/momo/app.log',\n"
            "            core_log_path: '/var/log/momo/core.log',\n"
            "            debug_log_path: '/var/log/momo/debug.log'\n"
            "        };\n"
            "        const res = await L.resolveDefault(callMomoGetPaths(), {});\n"
            "        if (res && typeof res === 'object') {\n"
            "            for (const key of Object.keys(res)) {\n"
            "                if (res[key]) defaults[key] = res[key];\n"
            "            }\n"
            "        }\n"
            "        return defaults;\n"
            "    }"
        )
        new_src, count = pattern.subn(replacement, src, count=1)
        if count == 1:
            with open(momo_js, "w", encoding="utf-8", newline="") as f:
                f.write(new_src)
            print(">>> [fix] Patched luci-app-momo tools/momo.js with getPaths() fallback defaults.")
        else:
            print("::warning::luci-app-momo tools/momo.js getPaths() pattern not matched; skipping.")

if os.path.isfile(profile_js):
    with open(profile_js, "r", encoding="utf-8", newline="") as f:
        src = f.read()
    if "'/etc/momo/profiles'" not in src:
        pattern = re.compile(r"o\.root_directory\s*=\s*paths\.profiles_dir\s*;")
        new_src, count = pattern.subn(
            "o.root_directory = (paths && paths.profiles_dir) || '/etc/momo/profiles';",
            src,
            count=1,
        )
        if count == 1:
            with open(profile_js, "w", encoding="utf-8", newline="") as f:
                f.write(new_src)
            print(">>> [fix] Patched luci-app-momo view/momo/profile.js with profiles_dir fallback.")
        else:
            print("::warning::luci-app-momo view/momo/profile.js root_directory pattern not matched; skipping.")
PYEOF
  fi

  # 7. 修复 Argon 3.2.x 左侧一级菜单悬停背景色过渡闪烁
  local argon_admin_css="feeds/luci/themes/luci-theme-argon/htdocs/luci-static/argon/css/admin.css"
  if [ -f "${argon_admin_css}" ] && ! grep -q 'f7005mv3-argon-sidebar-hover-fix' "${argon_admin_css}"; then
    cat >> "${argon_admin_css}" << 'EOF'

/* f7005mv3-argon-sidebar-hover-fix: disable sidebar top-level hover transition flicker */
@media (hover: hover) {
  .main-left .nav > li > :is(a, button):first-child,
  .main-left .nav > li > :is(a, button):first-child .menu-icon {
    transition: none !important;
  }
}
EOF
    echo ">>> [fix] Patched luci-theme-argon admin.css to disable sidebar hover transition flicker."
  fi

  # 8. 修复 momo rpcd 并发调用时 system()/popen() 被 SIGCHLD 打断导致版本空白与 get_paths 返回空对象
  local momo_rpcd="feeds/momo/luci-app-momo/root/usr/share/rpcd/ucode/luci.momo"
  local momo_inc="feeds/momo/momo/files/ucode/include.uc"
  if [ -f "${momo_rpcd}" ] || [ -f "${momo_inc}" ]; then
    python3 - "${momo_rpcd}" "${momo_inc}" << 'PYEOF'
import os
import re
import sys

momo_rpcd, momo_inc = sys.argv[1], sys.argv[2]

if os.path.isfile(momo_inc):
    with open(momo_inc, "r", encoding="utf-8", newline="") as f:
        src = f.read()
    if "profiles_dir: '/etc/momo/profiles'" not in src:
        pattern = re.compile(
            r"export function get_paths\(\)\s*\{.*?\n\};",
            re.DOTALL,
        )
        replacement = (
            "export function get_paths() {\n"
            "\treturn {\n"
            "\t\thome_dir: '/etc/momo',\n"
            "\t\tprofiles_dir: '/etc/momo/profiles',\n"
            "\t\tsubscriptions_dir: '/etc/momo/subscriptions',\n"
            "\t\trun_dir: '/etc/momo/run',\n"
            "\t\trun_profile_path: '/etc/momo/run/config.json',\n"
            "\t\tucode_dir: '/etc/momo/ucode',\n"
            "\t\tinclude_uc: '/etc/momo/ucode/include.uc',\n"
            "\t\thijack_ut: '/etc/momo/ucode/hijack.ut',\n"
            "\t\tsh_dir: '/etc/momo/scripts',\n"
            "\t\tinclude_sh: '/etc/momo/scripts/include.sh',\n"
            "\t\tfirewall_include_sh: '/etc/momo/scripts/firewall_include.sh',\n"
            "\t\tdebug_sh: '/etc/momo/scripts/debug.sh',\n"
            "\t\tfirewall_dir: '/etc/momo/firewall',\n"
            "\t\tgeoip_cn_nft: '/etc/momo/firewall/geoip_cn.nft',\n"
            "\t\tgeoip6_cn_nft: '/etc/momo/firewall/geoip6_cn.nft',\n"
            "\t\tlog_dir: '/var/log/momo',\n"
            "\t\tapp_log_path: '/var/log/momo/app.log',\n"
            "\t\tcore_log_path: '/var/log/momo/core.log',\n"
            "\t\tdebug_log_path: '/var/log/momo/debug.log',\n"
            "\t\ttemp_dir: '/var/run/momo',\n"
            "\t\tpid_file_path: '/var/run/momo/momo.pid',\n"
            "\t\tstarted_flag_path: '/var/run/momo/started.flag',\n"
            "\t\thijacked_flag_path: '/var/run/momo/hijacked.flag',\n"
            "\t\tbridge_nf_call_iptables_flag_path: '/var/run/momo/bridge_nf_call_iptables.flag',\n"
            "\t\tbridge_nf_call_ip6tables_flag_path: '/var/run/momo/bridge_nf_call_ip6tables.flag'\n"
            "\t};\n"
            "};"
        )
        new_src, count = pattern.subn(replacement, src, count=1)
        if count == 1:
            with open(momo_inc, "w", encoding="utf-8", newline="") as f:
                f.write(new_src)
            print(">>> [fix] Patched momo ucode/include.uc get_paths() to pure ucode (SIGCHLD-safe).")
        else:
            print("::warning::momo ucode/include.uc get_paths() pattern not matched; skipping.")

if os.path.isfile(momo_rpcd):
    with open(momo_rpcd, "r", encoding="utf-8", newline="") as f:
        src = f.read()
    if "extract_field(" not in src:
        src = src.replace("import { popen } from 'fs';", "import { popen, readfile } from 'fs';", 1)
        pattern = re.compile(
            r"\tversion:\s*\{.*?\n\t\},(?=\n\tprofile:\s*\{)",
            re.DOTALL,
        )
        replacement = (
            "\tversion: {\n"
            "\t\tcall: function() {\n"
            "\t\t\tfunction extract_field(buf, header, field) {\n"
            "\t\t\t\tif (!buf)\n"
            "\t\t\t\t\treturn '';\n"
            "\t\t\t\tconst flen = length(field);\n"
            "\t\t\t\tconst blocks = split(replace(buf, /\\r/g, ''), '\\n\\n');\n"
            "\t\t\t\tfor (let i = 0; i < length(blocks); i++) {\n"
            "\t\t\t\t\tconst lines = split(blocks[i], '\\n');\n"
            "\t\t\t\t\tlet matched = false;\n"
            "\t\t\t\t\tlet val = '';\n"
            "\t\t\t\t\tfor (let j = 0; j < length(lines); j++) {\n"
            "\t\t\t\t\t\tconst line = lines[j];\n"
            "\t\t\t\t\t\tif (line == header)\n"
            "\t\t\t\t\t\t\tmatched = true;\n"
            "\t\t\t\t\t\telse if (substr(line, 0, flen) == field)\n"
            "\t\t\t\t\t\t\tval = replace(trim(substr(line, flen)), /-r[0-9]+$/, '');\n"
            "\t\t\t\t\t}\n"
            "\t\t\t\t\tif (matched)\n"
            "\t\t\t\t\t\treturn val;\n"
            "\t\t\t\t}\n"
            "\t\t\t\treturn '';\n"
            "\t\t\t}\n"
            "\t\t\tconst apk = readfile('/lib/apk/db/installed');\n"
            "\t\t\tconst opkg = apk ? null : readfile('/usr/lib/opkg/status');\n"
            "\t\t\tlet app = apk ? extract_field(apk, 'P:luci-app-momo', 'V:') : extract_field(opkg, 'Package: luci-app-momo', 'Version: ');\n"
            "\t\t\tlet core = apk ? extract_field(apk, 'P:sing-box', 'V:') : extract_field(opkg, 'Package: sing-box', 'Version: ');\n"
            "\t\t\tif (!core) {\n"
            "\t\t\t\tfor (let i = 0; i < 3 && !core; i++) {\n"
            "\t\t\t\t\tconst process = popen('sing-box version | grep sing-box | cut -d \" \" -f 3');\n"
            "\t\t\t\t\tif (process) {\n"
            "\t\t\t\t\t\tcore = trim(process.read('all') || '');\n"
            "\t\t\t\t\t\tprocess.close();\n"
            "\t\t\t\t\t}\n"
            "\t\t\t\t}\n"
            "\t\t\t}\n"
            "\t\t\treturn { app: app, core: core };\n"
            "\t\t}\n"
            "\t},"
        )
        new_src, count = pattern.subn(replacement, src, count=1)
        if count == 1:
            with open(momo_rpcd, "w", encoding="utf-8", newline="") as f:
                f.write(new_src)
            print(">>> [fix] Patched luci-app-momo rpcd/ucode/luci.momo version() to pure ucode (SIGCHLD-safe).")
        else:
            print("::warning::luci-app-momo rpcd/ucode/luci.momo version() pattern not matched; skipping.")
PYEOF
  fi
}

sync_singbox_upstream
sync_argon_upstream
sync_unishare_packages
remove_wireguard_and_zwrt_themes
configure_fwupdate_repo
apply_package_fixes

echo ">>> [diy-part2] 设定默认 LAN IP: ${LAN_IP}, 主机名: ${HOSTNAME}"
if [ -n "${LAN_IP}" ] && [ "${LAN_IP}" != "192.168.1.1" ]; then
  sed -i "s/192\.168\.1\.1/${LAN_IP}/g" package/base-files/files/bin/config_generate
  if [ -d "feeds/luci/modules/luci-mod-system" ]; then
    find feeds/luci/modules/luci-mod-system -type f -name "flash.js" \
      -exec sed -i "s/192\.168\.[0-9]*\.[0-9]*/${LAN_IP}/g" {} +
  fi
fi

if [ -n "${HOSTNAME}" ]; then
  sed -i "s/hostname='ImmortalWrt'/hostname='${HOSTNAME}'/g" package/base-files/files/bin/config_generate
  sed -i "s/hostname='OpenWrt'/hostname='${HOSTNAME}'/g" package/base-files/files/bin/config_generate
  sed -i "s/hostname='ZWRT'/hostname='${HOSTNAME}'/g" package/base-files/files/bin/config_generate
fi

echo ">>> [diy-part2] 注入自定义 files/ 覆盖文件..."
if [ -d "${REPO_ROOT}/files" ]; then
  mkdir -p files
  cp -a "${REPO_ROOT}/files/." files/
  if [ -d "files/etc/uci-defaults" ]; then
    chmod 0755 files/etc/uci-defaults/*
  fi
fi

echo ">>> [diy-part2] 完成。"
