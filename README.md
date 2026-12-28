# ZTE ZXHN F7005MV3 — ZWRT (ImmortalWrt 25.12 / Linux 7.3) 云编译仓库

面向 **中兴 ZXHN F7005MV3（中国移动版，HW V3.0，`vid=5`）** 的独立 GitHub Actions 云编译仓库。  
上游基于 [fxfall/ZWRT](https://github.com/fxfall/ZWRT)（`next` 分支，ImmortalWrt `openwrt-25.12` / Linux `7.3.10`），参考 [pt1500-h01-immortalwrt](https://github.com/pangyuanyang-sketch/pt1500-h01-immortalwrt) 的 PT1570 定制需求构建，自动同步最新版 [SagerNet/sing-box](https://github.com/SagerNet/sing-box/releases) 及 [jerrykuku/luci-theme-argon](https://github.com/jerrykuku/luci-theme-argon/releases)，并将固件自动发布至本仓库 **Releases**。

## 目标硬件规格

| 项目 | 规格 |
| --- | --- |
| **型号 / Profile** | ZTE ZXHN F7005MV3（`zte_f7005mv3`，移动版 HW V3.0） |
| **SoC** | 中兴自研 ZX279133（双核 Cortex-A53，`133s` 安全启动） |
| **内存 / 闪存** | 512 MiB DDR3 / 256 MiB SkyHigh SPI-NAND（`16 MiB kernel + 233 MiB ubi` = `249 MiB` 大空间布局） |
| **网络与接口** | 10G XG-PON / 10G-EPON 光口 + 1× 2.5G (`RTL8221B`) + 3× 1G + USB 3.0 + USB 2.0 |
| **无线 / 语音** | 无 Wi-Fi、无 FXS 电话口 |
| **上游状态** | 🟢 已验证（支持持久化刷入闪存，首次需按 ZWRT 文档通过 TTL 修改 U-Boot 环境变量） |

## 定位与内置功能清单

定位：**光猫 + 2.5G 主路由一体机**，同时兼容切换为**纯桥接光猫**使用。

| 分类 | 已内置组件 | 说明 |
| --- | --- | --- |
| **NPU 硬件加速与光猫核心** | `kmod-zte-npu`、`kmod-npu-tun`、`kmod-zte-fnoffload`、`kmod-zte-direct-ge`、`kmod-zte-npu-pon`、`zte-pon-tools`、`luci-app-zte-pon`、`npu-qos`、`sqm-npu-policy`、`luci-app-zte-sqm`、`zx-sec-ctl` | ZWRT 原生 `ZFP V4.0` 硬件转发、BTTL SEC 硬件加密、10G 光口管理与 DDM 光功率、硬件 SQM v5 |
| **IPTV（默认内置）** | `luci-app-zte-iptv`（含 `zte-iptv-omcproxy`、`zte-iptv-msd`） | 全模式 IPTV 套件（专网拨号、纯二层/A+B 混合口桥接、fw4 组播代理、组播转单播） |
| **透明代理** | `momo` + `luci-app-momo` + `sing-box` | 引入 [nikkinikki-org/OpenWrt-momo](https://github.com/nikkinikki-org/OpenWrt-momo)，自动追更 SagerNet 最新 **Beta 测试版** `sing-box`（`full` 全协议版，自动转换 APK v3 版本号并跳过 `libcronet`），含 `rpcd` SIGCHLD 并发与上传路径兜底修复 |
| **USB 存储与共享** | `automount`、`ntfs3-mount`、`kmod-fs-{ext4,exfat,ntfs3,vfat}`、中文 NLS、`luci-app-unishare`（`samba4-server` + `webdav2`）、`luci-app-hd-idle` | 适配 F7005MV3 双 USB（USB 3.0 + USB 2.0）自动挂载、Samba4/WebDAV 统一文件共享与机械硬盘休眠 |
| **在线升级** | `fwupdate` + `luci-app-fwupdate` | 默认指向本仓库 `pangyuanyang-sketch/f7005mv3-zwrt` Releases；固件文件名遵循 `-r<rev>-<hash>.bin` 规范，开箱即用支持检测更新与校验升级 |
| **异地组网、DDNS 与拥塞控制** | `zerotier` + `luci-app-zerotier`、`ddns-scripts` + `luci-app-ddns`、`kmod-tcp-bbr` | ZeroTier + DDNS（原生支持花生壳 `oray.com` / `3322.org` 等，轻量零常驻）+ BBR 开箱即用；已从 ZWRT 默认包集合中移除 WireGuard |
| **主题与界面** | `luci-theme-argon`（jerrykuku 最新版，关在线壁纸 + 悬停防闪烁） | 仅保留 Argon 主题（已移除 ZWRT 默认 `luci-theme-design` 与 `luci-theme-bootstrap`）；保留 ZWRT `autocore` 与 `cpufreq` 信息展示 |
| **常用守护与工具** | `default-settings-chn`、`luci-app-watchcat`、`luci-app-autoreboot`、`luci-app-ttyd`、`luci-app-upnp`、`ethtool-full`、`iperf3`、`htop`、`curl`、`ip-full`、`openssh-sftp-server`、`tcpdump-mini` | 全套中文语言包、断网守护、定时重启、2.5G 测速与 SFTP 支持 |

## Workflow 与自动追更

| Workflow | 说明 |
| --- | --- |
| **Build ZWRT for ZTE ZXHN F7005MV3** (`build-f7005mv3.yml`) | 手动/自动触发云编译；界面仅保留 `lan_ip`、`hostname`、`publish_release`（固定使用最新 `sing-box` Beta full 版且禁用 NaiveProxy、仅保留 Argon 主题、移除 WireGuard、内置 DDNS 与 IPTV、固定开启并持久化 `ccache`、不启用 tmate SSH） |
| **Watch Upstream & Auto Build (F7005MV3)** (`watch-upstream.yml`) | 北京时间 `09:00` 及 `09:07–01:37` 每 30 分钟巡检上游（默认 10 分钟防抖；`02:00–09:00` 静默不发起自动编译，有更新则顺延至 `09:00` 编译），状态保存在独立分支 `upstream-state` |

监控的上游仓库/路径：
- `fxfall/ZWRT` (`next`)
- `nikkinikki-org/OpenWrt-momo` (`main`)
- `SagerNet/sing-box`（最新 Beta 测试版 Release）
- `jerrykuku/luci-theme-argon`（最新正式版 Release）
- `linkease/nas-packages`（`unishare`、`webdav2`）与 `linkease/nas-packages-luci`（`luci-app-unishare`）

每次发布 GitHub Release 时，自动运行 `scripts/generate-release-notes.py` 对比上一版 Release，输出 **升级建议、对 F7005MV3 生效的更新收益分类、关键组件版本变化表** 及可折叠提交明细。

也可在本地演练检查上游变化：
```sh
python3 scripts/watch-upstream.py --state-file /tmp/state.json --dry-run
```

## 刷机与安全须知

> 完整步骤请务必以 ZWRT 上游教程为准：[`docs/flashing/ttl-flash-f7005mv3.md`](https://github.com/fxfall/ZWRT/blob/next/docs/flashing/ttl-flash-f7005mv3.md)

1. **首次刷机必须备份原厂分区并留档环境变量**：通过 3.3V TTL（仅接 TX/RX/GND）进入 U-Boot，先留档 `printenv` / `mtd list`，再 TFTP 引导 `*-initramfs.itb` 进入内存版，备份 `mtd0`/`mtd1`/`mtd2`（`u-boot`、`others`、`parameter tags`）。
2. **正式固件采用 249 MiB 大空间分区方案**：`16 MiB kernel @ 0x700000` + `233 MiB ubi @ 0x1700000`。若曾刷过旧版 `8M + 145M` 小分区，**严禁直接 `sysupgrade` 跨分区升级**，须按教程通过 TTL 重刷并更新保存 U-Boot `mtdparts` 与 `bootcmd`。
3. **日常升级**：已在 249 MiB 方案运行后，可直接在 LuCI **系统 → 备份与升级** 上传 `*-squashfs-sysupgrade-*.bin`，或通过内置 `fwupdate`（在线升级）直接检测本仓库新 Release。

## 目录结构

```text
.
├── .github/workflows/
│   ├── build-f7005mv3.yml               # F7005MV3 云编译 & 自动 Release 流水线
│   └── watch-upstream.yml               # 每 30 分钟上游更新监控 & 自动触发编译流水线
├── configs/
│   └── f7005mv3.config                  # F7005MV3 编译配置种子
├── files/etc/uci-defaults/
│   └── 98-f7005mv3-custom-defaults      # 首次开机默认切换 Argon 主题并校验 fwupdate 仓库指向
└── scripts/
    ├── diy-part1.sh                     # feeds update 前置脚本（注入 momo 源）
    ├── diy-part2.sh                     # feeds install 后置脚本（同步最新 sing-box/Argon/UniShare、fwupdate 指向与稳定性修复）
    ├── generate-release-notes.py        # 自动对比上一版 Release 并生成中文更新收益、版本变更表与提交明细
    └── watch-upstream.py                # 上游提交/发布检测、防抖与工作流触发脚本
```
