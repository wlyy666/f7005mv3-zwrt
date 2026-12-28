#!/usr/bin/env python3
"""Generate GitHub Release notes with automatic update benefits & changelog for ZWRT F7005MV3.

Compares the current build's upstream commits & key package versions against
the most recent previous GitHub Release, classifies each change by benefit area
and relevance to ZTE ZXHN F7005MV3 (no Wi-Fi / no FXS / no FTTR / dual USB),
and emits a hidden <!-- BUILD_META {...} --> block for exact diffing next time.
"""

import argparse
import datetime
import json
import os
import pathlib
import re
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_REPO = "pangyuanyang-sketch/f7005mv3-zwrt"
TAG_PREFIX = "f7005mv3-"

KEY_PACKAGES = [
    ("Linux 内核", "kernel"),
    ("sing-box", "sing-box"),
    ("Momo", "momo"),
    ("NPU 驱动", "kmod-zte-npu"),
    ("PON 驱动", "kmod-zte-npu-pon"),
    ("PON 工具", "zte-pon-tools"),
    ("PON 界面", "luci-app-zte-pon"),
    ("NPU SQM", "npu-qos"),
    ("SQM 界面", "luci-app-zte-sqm"),
    ("IPTV 套件", "luci-app-zte-iptv"),
    ("在线升级", "fwupdate"),
    ("UniShare", "unishare"),
    ("Samba4", "samba4-server"),
    ("WebDAV2", "webdav2"),
    ("Argon 主题", "luci-theme-argon"),
    ("DDNS", "ddns-scripts"),
]

CATEGORY_META = {
    "critical_fix": ("🔥 稳定性 / 关键故障修复", 1),
    "network_npu": ("🌐 NPU 硬件转发 / 2.5G 吞吐与加密", 2),
    "pon_omci": ("🔌 光猫 PON / OMCI / EPON 认证与校准", 3),
    "qos_sqm": ("📊 NPU Smart SQM 流控", 4),
    "iptv": ("📺 IPTV 组播与桥接", 5),
    "proxy": ("🚀 透明代理（sing-box / Momo）", 6),
    "storage": ("💾 USB 存储与 UniShare 文件共享", 7),
    "theme_ui": ("🎨 界面主题与在线升级", 8),
    "ci_maint": ("🛠️ 构建 / 其他机型 / 文档维护", 9),
}


def resolve_token():
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
    if token:
        return token.strip()
    try:
        out = subprocess.check_output(
            ["gh", "auth", "token"], stderr=subprocess.DEVNULL, text=True, timeout=5
        ).strip()
        return out or None
    except Exception:
        return None


def github_get(url, token=None):
    headers = {
        "User-Agent": "f7005mv3-zwrt-release-notes",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8", errors="replace"))


def git_rev(repo_dir):
    if not repo_dir or not os.path.isdir(repo_dir):
        return ""
    try:
        return subprocess.check_output(
            ["git", "-C", repo_dir, "rev-parse", "HEAD"],
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=5,
        ).strip()
    except Exception:
        return ""


def read_manifest_packages(assets_dir):
    pkgs = {}
    if not assets_dir or not os.path.isdir(assets_dir):
        return pkgs
    for path in sorted(pathlib.Path(assets_dir).glob("*.manifest")):
        for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
            if " - " in line:
                name, ver = line.split(" - ", 1)
                pkgs[name.strip()] = ver.strip()
        break
    return pkgs


def clean_kernel_version(ver):
    if not ver:
        return ""
    m = re.match(r"^([0-9]+\.[0-9]+\.[0-9]+)", ver)
    return m.group(1) if m else ver


def detect_kernel_info(zwrt_dir, manifest_pkgs):
    kernel_pkg = manifest_pkgs.get("kernel", "")
    kernel_ver = clean_kernel_version(kernel_pkg) or clean_kernel_version(
        manifest_pkgs.get("kmod-tcp-bbr", "")
    )
    if not kernel_ver and zwrt_dir and os.path.isdir(zwrt_dir):
        generic_dir = pathlib.Path(zwrt_dir) / "target/linux/generic"
        for kfile in sorted(generic_dir.glob("kernel-*"), reverse=True):
            txt = kfile.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"^LINUX_VERSION-([0-9]+\.[0-9]+)\s*=\s*(\.[0-9]+)", txt, re.M)
            if m:
                kernel_ver = f"{m.group(1)}{m.group(2)}"
                break
    return kernel_ver, kernel_pkg


def extract_build_meta(body):
    if not body:
        return None
    m = re.search(r"<!--\s*BUILD_META\s+(\{.*?\})\s*-->", body, re.DOTALL)
    if m:
        try:
            return json.loads(m.group(1))
        except Exception:
            pass
    return None


def find_previous_release(target_repo, current_tag, token):
    releases = github_get(
        f"https://api.github.com/repos/{target_repo}/releases?per_page=30", token
    )
    for rel in releases:
        if rel.get("draft"):
            continue
        tag = rel.get("tag_name") or ""
        if current_tag and tag == current_tag:
            continue
        if tag.startswith(TAG_PREFIX):
            return rel
    return None


def fetch_commits_between(repo, prev_sha, curr_sha, token, max_commits=30):
    if not curr_sha or not prev_sha:
        return [], ""
    if prev_sha == curr_sha or curr_sha.startswith(prev_sha) or prev_sha.startswith(curr_sha):
        return [], ""
    url = f"https://api.github.com/repos/{repo}/compare/{prev_sha}...{curr_sha}"
    data = github_get(url, token)
    commits = data.get("commits", [])
    compare_url = data.get("html_url") or f"https://github.com/{repo}/compare/{prev_sha[:8]}...{curr_sha[:8]}"
    return commits[-max_commits:], compare_url


def classify_commit(repo_key, subject, body):
    text = f"{subject}\n{body}".lower()
    sub_low = subject.lower()

    if repo_key == "self":
        if any(k in sub_low for k in ("watch", "cron", "readme", "release note", "changelog")):
            return "ci_maint", False, "仓库自动化/文档维护（不影响固件运行体验）"
        return "ci_maint", True, "本仓库固件配置或定制脚本调整"

    if sub_low.startswith(("ci:", "docs:", "test:")):
        return "ci_maint", False, "上游 CI / 文档维护（对已刷机运行无影响）"

    # Skip commits specific to unrelated ZWRT devices / Wi-Fi / FTTR / Mesh / dual-slot
    unrelated_keywords = (
        "sr7420", "sr1010", "g7615", "g7715", "g7611", "g7606", "g100", "g1615",
        "f7015", "f7615", "f7005tv3", "fxm6000", "dcmg150", "sg350", "sg651", "sg659",
        "sk-d84", "hx5", "t60g", "zx279131", "zx279128", "z500", "fttr", "zmesh",
        "prplmesh", "mt791", "mt799", "ath12k", "qcn", "wifi", "wi-fi", "woe",
        "fwslot", "rtl8372", "zx279201", "roompon", "miniolt",
    )
    if any(k in sub_low for k in unrelated_keywords) and "f7005mv3" not in sub_low:
        return "ci_maint", False, "仅针对其他机型 / Wi-Fi / FTTR（F7005MV3 无影响）"

    is_critical = any(
        k in text
        for k in (
            "hard freeze", "hard lockup", "kernel panic", "wdt reset",
            "crash", "deadlock", "oom", "use-after-free", "null pointer",
        )
    )

    if repo_key == "openwrt_momo":
        return "proxy", True, "更新 Momo 透明代理前端与路由规则修复"

    if any(k in sub_low for k in ("f7005mv3",)):
        return ("critical_fix" if is_critical else "network_npu"), True, "针对 F7005MV3 的专属修复或优化"

    if any(k in sub_low for k in ("pon", "omci", "epon", "gpon", "gn28l9", "bosa", "xgpon")):
        return ("critical_fix" if is_critical else "pon_omci"), True, "增强 10G XG-PON/10G-EPON 认证兼容、光校准与稳定性"

    if any(k in sub_low for k in ("sqm", "npu-qos", "plcr", "zoaf", "hqos")):
        return "qos_sqm", True, "优化 NPU Smart SQM 硬件流控"

    if any(k in sub_low for k in ("iptv", "omcproxy", "msd")):
        return "iptv", True, "优化 IPTV 桥接 / 组播代理 / 组播转单播"

    if any(k in sub_low for k in ("npu", "zfp", "fnoffload", "bttl", "sec", "npu-tun", "direct-ge", "rtl8221", "zte-core")):
        return ("critical_fix" if is_critical else "network_npu"), True, "优化 NPU 硬件转发、2.5G 网口或 BTTL 加密引擎"

    if any(k in sub_low for k in ("fwupdate", "design", "argon")):
        return "theme_ui", True, "更新界面主题或在线升级工具"

    if any(k in sub_low for k in ("unishare", "webdav2", "samba")):
        return "storage", True, "更新 UniShare / WebDAV 文件共享体验"

    if is_critical:
        return "critical_fix", True, "关键稳定性与故障修复"

    return "network_npu", True, "上游常规功能更新或问题修复"


def format_version_changes(prev_pkgs, curr_pkgs):
    rows = []
    for label, pkg_name in KEY_PACKAGES:
        curr_v = curr_pkgs.get(pkg_name)
        prev_v = prev_pkgs.get(pkg_name)
        if pkg_name == "kernel":
            curr_v = clean_kernel_version(curr_v)
            prev_v = clean_kernel_version(prev_v)
        if not curr_v:
            continue
        if prev_v and prev_v != curr_v:
            rows.append((label, pkg_name, prev_v, curr_v, "升级"))
        elif not prev_v and prev_pkgs:
            rows.append((label, pkg_name, "—", curr_v, "新增"))
    return rows


def generate_changelog_section(target_repo, current_tag, curr_meta, token):
    prev_rel = find_previous_release(target_repo, current_tag, token)
    if not prev_rel:
        return (
            "### 🚀 本次更新收益\n\n"
            "- 首次发布 F7005MV3 固件，已集成当前最新 ZWRT `next` 分支代码与完整功能套件。\n"
        )

    prev_tag = prev_rel.get("tag_name") or "上一版"
    prev_url = prev_rel.get("html_url") or ""
    prev_meta = extract_build_meta(prev_rel.get("body"))
    if not prev_meta:
        return (
            f"### 🚀 本次更新收益（对比上一版 [{prev_tag}]({prev_url})）\n\n"
            "- 上一版缺少元数据块，本版起将自动输出精确提交与包版本对比。\n"
        )

    prev_repos = prev_meta.get("repos", {})
    prev_vers = prev_meta.get("versions", {})
    prev_pkgs = prev_meta.get("packages", {})

    watched_repos = [
        ("zwrt", "fxfall/ZWRT", "ZWRT 上游"),
        ("openwrt_momo", "nikkinikki-org/OpenWrt-momo", "Momo 代理"),
        ("self", target_repo, "本编译仓库"),
    ]

    repo_diffs = []
    classified_items = []

    for rkey, rslug, rname in watched_repos:
        curr_sha = curr_meta["repos"].get(rkey, "")
        prev_sha = prev_repos.get(rkey, "")
        if not curr_sha or not prev_sha:
            continue
        try:
            commits, cmp_url = fetch_commits_between(rslug, prev_sha, curr_sha, token)
        except Exception as exc:
            print(f"::warning::Failed to fetch commits for {rslug}: {exc}", file=sys.stderr)
            continue

        if commits:
            repo_diffs.append((rslug, rname, prev_sha, curr_sha, cmp_url, commits))
            for c in commits:
                msg = c.get("commit", {}).get("message", "")
                subject = msg.splitlines()[0].strip() if msg else ""
                sha8 = c.get("sha", "")[:8]
                html_url = c.get("html_url") or f"https://github.com/{rslug}/commit/{sha8}"
                cat, affects, hint = classify_commit(rkey, subject, msg)
                classified_items.append(
                    {
                        "repo_name": rname,
                        "sha": sha8,
                        "url": html_url,
                        "subject": subject,
                        "category": cat,
                        "affects": affects,
                        "hint": hint,
                    }
                )

    curr_kv = curr_meta["versions"].get("kernel", "")
    prev_kv = prev_vers.get("kernel", "")
    if curr_kv and prev_kv and curr_kv != prev_kv:
        classified_items.append(
            {
                "repo_name": "Linux 内核",
                "sha": f"v{curr_kv}",
                "url": f"https://github.com/fxfall/ZWRT/commit/{curr_meta['repos'].get('zwrt', '')[:8]}",
                "subject": f"Linux 内核升级：`{prev_kv}` → `{curr_kv}`",
                "category": "network_npu",
                "affects": True,
                "hint": "同步上游最新稳定版 Linux 内核安全修复与驱动改进",
            }
        )

    curr_sb = curr_meta["versions"].get("sing_box", "")
    prev_sb = prev_vers.get("sing_box", "")
    if curr_sb and prev_sb and curr_sb != prev_sb:
        classified_items.append(
            {
                "repo_name": "SagerNet/sing-box",
                "sha": f"v{curr_sb}",
                "url": f"https://github.com/SagerNet/sing-box/releases/tag/v{curr_sb}",
                "subject": f"sing-box 核心升级：`v{prev_sb}` → `v{curr_sb}`",
                "category": "proxy",
                "affects": True,
                "hint": "透明代理核心升级至原作者最新 Beta 测试版（完整 full 协议支持）",
            }
        )

    pkg_changes = format_version_changes(prev_pkgs, curr_meta["packages"])
    affecting = [it for it in classified_items if it["affects"]]
    non_affecting = [it for it in classified_items if not it["affects"]]

    if any(it["category"] == "critical_fix" for it in affecting):
        rec = "**🔥 强烈建议升级** — 本版包含影响 F7005MV3 的关键稳定性/故障修复。"
    elif any(it["category"] != "ci_maint" for it in affecting) or pkg_changes:
        rec = "**✨ 推荐升级** — 本版包含面向 F7005MV3 的性能、功能或核心组件升级。"
    elif affecting or non_affecting:
        rec = "**ℹ️ 可选升级** — 本轮变更主要面向其他机型或构建维护，若现版运行稳定可暂不刷机。"
    else:
        rec = "**🔄 同源码重编** — 相比上一版上游提交无新增变化（配置微调或手动重编）。"

    prev_ref_md = f"[{prev_tag}]({prev_url})" if prev_url else f"`{prev_tag}`"
    lines = [
        f"### 🚀 本次更新收益（对比上一版 {prev_ref_md}）",
        "",
        f"> **升级建议**：{rec}",
        "",
    ]

    if affecting:
        grouped = {}
        for it in affecting:
            grouped.setdefault(it["category"], []).append(it)
        sorted_cats = sorted(grouped.keys(), key=lambda c: CATEGORY_META.get(c, ("", 99))[1])
        lines.append("#### 对 F7005MV3 生效的核心更新")
        for cat in sorted_cats:
            cat_title = CATEGORY_META.get(cat, (cat, 99))[0]
            lines.append(f"- **{cat_title}**")
            for it in grouped[cat]:
                lines.append(
                    f"  - [{it['sha']}]({it['url']})（{it['repo_name']}）：{it['subject']}  \n"
                    f"    *收益*：{it['hint']}"
                )
        lines.append("")

    if pkg_changes:
        lines.extend(
            [
                "#### 关键组件版本变化",
                "| 组件 | 包名 | 上一版 | 本次版本 | 变更 |",
                "| :--- | :--- | :--- | :--- | :--- |",
            ]
        )
        for label, pkg_name, old_v, new_v, kind in pkg_changes:
            lines.append(f"| {label} | `{pkg_name}` | `{old_v}` | `{new_v}` | {kind} |")
        lines.append("")

    if non_affecting:
        lines.append("#### 其他变动（对 F7005MV3 无直接影响）")
        for it in non_affecting:
            lines.append(
                f"- [{it['sha']}]({it['url']})（{it['repo_name']}）：{it['subject']} — *{it['hint']}*"
            )
        lines.append("")

    if repo_diffs:
        lines.append("<details>")
        lines.append("<summary>📋 查看各上游仓库完整对比链接与提交记录</summary>")
        lines.append("")
        for rslug, rname, prev_sha, curr_sha, cmp_url, commits in repo_diffs:
            lines.append(
                f"- **{rname}** (`{rslug}`)：[`{prev_sha[:8]}...{curr_sha[:8]}`]({cmp_url})（共 {len(commits)} 条提交）"
            )
            for c in commits:
                sha8 = c.get("sha", "")[:8]
                sub = (c.get("commit", {}).get("message") or "").splitlines()[0].strip()
                curl = c.get("html_url") or f"https://github.com/{rslug}/commit/{sha8}"
                lines.append(f"  - [`{sha8}`]({curl}) {sub}")
        lines.append("")
        lines.append("</details>")
        lines.append("")

    return "\n".join(lines)


def build_static_section():
    return """### 内置核心功能
- **ZWRT 原生光猫与 NPU 加速**：`kmod-zte-npu` + `kmod-npu-tun` + `kmod-zte-fnoffload` + `kmod-zte-direct-ge` + `kmod-zte-npu-pon` + `zte-pon-tools` + `luci-app-zte-pon` + `npu-qos` + `sqm-npu-policy` + `luci-app-zte-sqm` + `zx-sec-ctl` + `kmod-tcp-bbr` + `cpufreq`
- **IPTV**：`luci-app-zte-iptv`（`zte-iptv-omcproxy` + `zte-iptv-msd`，支持专网拨号 / 纯二层及混合口桥接 / fw4 组播代理 / 组播转单播）
- **透明代理**：`momo` + `luci-app-momo` + `sing-box`（`full` 全 Go 原生协议，含 SIGCHLD 并发与上传路径兜底修复）
- **USB 存储与统一文件共享**：`automount` + `block-mount` + `ntfs3-mount`（ext4/exFAT/NTFS3/vfat + 中文编码）+ `luci-app-unishare`（Samba4 + WebDAV2）+ `luci-app-hd-idle`
- **在线升级**：`fwupdate` + `luci-app-fwupdate`（默认检测本仓库 Releases，支持模型与修订号自动匹配）
- **异地组网与 DDNS**：`zerotier` + `luci-app-zerotier`、`ddns-scripts` + `luci-app-ddns`（原生支持花生壳 `oray.com`，已移除 WireGuard 内核/工具/协议）
- **常用工具**：`luci-app-watchcat`、`luci-app-autoreboot`、`luci-app-ttyd`、`luci-app-upnp`、`ethtool-full`、`iperf3`、`htop`、`openssh-sftp-server`
- **主题**：仅保留 `luci-theme-argon`（jerrykuku 最新版，关在线壁纸 + 悬停防闪烁，已移除 ZWRT 默认 Design / Bootstrap 主题）

### 产物文件说明
- `*-squashfs-sysupgrade-*.bin`：249 MiB 大分区正式持久化固件（文件名带 `-r<rev>-<hash>.bin` 供 `fwupdate` 自动识别）
- `*-initramfs-*.itb`：TFTP 内存引导测试 / 救砖包
- `SHA256SUMS.txt` / `diffconfig.seed` / `config.buildinfo` / `*.manifest`：校验值与编译配置快照

### 刷机与升级提醒
> 首次刷机务必参考 ZWRT 官方教程：[`docs/flashing/ttl-flash-f7005mv3.md`](https://github.com/fxfall/ZWRT/blob/next/docs/flashing/ttl-flash-f7005mv3.md)

1. 首次从原厂刷入需通过 3.3V TTL（不接 VCC）先 TFTP 引导 `initramfs.itb`，备份 `mtd0`/`mtd1`/`mtd2` 后再刷写 `squashfs-sysupgrade.bin` 并更新保存 U-Boot `249 MiB` 分区环境变量。
2. **旧版小分区（`8M + 145M`）严禁直接 `sysupgrade` 升级到当前 249 MiB 版本**。
3. 已运行 249 MiB 方案后，可在 LuCI **系统 → 备份与升级** 直接上传 `.bin`，或通过 `luci-app-fwupdate` 一键在线检测升级。"""


def main():
    parser = argparse.ArgumentParser(description="Generate Release notes for ZWRT F7005MV3.")
    parser.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", DEFAULT_REPO))
    parser.add_argument("--zwrt-dir", default="zwrt")
    parser.add_argument("--assets-dir", default="release_assets")
    parser.add_argument("--current-tag", default="")
    parser.add_argument("--output", required=True)
    parser.add_argument("--zwrt-sha", default=os.environ.get("UPSTREAM_FULL_SHA", ""))
    parser.add_argument("--momo-sha", default=os.environ.get("FEED_MOMO_SHA", ""))
    parser.add_argument("--self-sha", default=os.environ.get("GITHUB_SHA", ""))
    args = parser.parse_args()

    token = resolve_token()
    zwrt_sha = args.zwrt_sha or git_rev(args.zwrt_dir)
    momo_sha = args.momo_sha or git_rev(os.path.join(args.zwrt_dir, "feeds/momo"))
    self_sha = args.self_sha or git_rev(".")

    manifest_pkgs = read_manifest_packages(args.assets_dir)
    tracked_pkgs = {pname: manifest_pkgs[pname] for _, pname in KEY_PACKAGES if pname in manifest_pkgs}

    build_date = os.environ.get("BUILD_DATE", datetime.datetime.now().strftime("%Y%m%d-%H%M"))
    fw_rev = os.environ.get("FW_REV", "")
    upstream_short = os.environ.get("UPSTREAM_SHA") or zwrt_sha[:8]
    upstream_msg = os.environ.get("UPSTREAM_COMMIT_MSG", "")
    upstream_date = os.environ.get("UPSTREAM_COMMIT_DATE", "")
    lan_ip = os.environ.get("LAN_IP", "192.168.1.1")
    hostname = os.environ.get("HOSTNAME", "F7005MV3")
    singbox_ver = os.environ.get("SINGBOX_RESOLVED_VERSION") or (
        manifest_pkgs.get("sing-box", "").split("-", 1)[0] or "unknown"
    )
    argon_ver = os.environ.get("ARGON_RESOLVED_VERSION") or (
        manifest_pkgs.get("luci-theme-argon", "").split("-", 1)[0] or "unknown"
    )
    singbox_naive = os.environ.get("SINGBOX_WITH_NAIVE", "false")
    enable_iptv = os.environ.get("ENABLE_IPTV", "true")
    kernel_ver, kernel_pkg = detect_kernel_info(args.zwrt_dir, manifest_pkgs)
    kernel_display = kernel_ver or "7.3"

    if kernel_ver and os.environ.get("GITHUB_ENV"):
        with open(os.environ["GITHUB_ENV"], "a", encoding="utf-8") as fh:
            fh.write(f"KERNEL_VERSION={kernel_ver}\n")

    curr_meta = {
        "board": "zte_f7005mv3",
        "build_date": build_date,
        "fw_rev": fw_rev,
        "repos": {
            "zwrt": zwrt_sha,
            "openwrt_momo": momo_sha,
            "self": self_sha,
        },
        "versions": {
            "kernel": kernel_ver,
            "kernel_pkg": kernel_pkg,
            "sing_box": singbox_ver,
            "argon": argon_ver,
        },
        "packages": tracked_pkgs,
    }

    try:
        changelog_md = generate_changelog_section(args.repo, args.current_tag, curr_meta, token)
    except Exception as exc:
        print(f"::warning::Release changelog generation failed (continuing safely): {exc}", file=sys.stderr)
        changelog_md = (
            "### 🚀 本次更新收益\n\n"
            "- （本次生成更新对比时 GitHub API 暂不可用，请直接查看上方上游提交记录。）\n"
        )

    sha_file = pathlib.Path(args.assets_dir) / "SHA256SUMS.txt"
    sha_text = (
        sha_file.read_text(encoding="utf-8", errors="replace").strip()
        if sha_file.is_file()
        else "(SHA256SUMS.txt unavailable)"
    )

    kernel_line = (
        f"- **Linux 内核版本**：`{kernel_display}`（`kernel {kernel_pkg}`）\n"
        if kernel_pkg
        else f"- **Linux 内核版本**：`{kernel_display}`\n"
    )
    rev_line = f"- **固件修订号（fwupdate）**：`{fw_rev}`\n" if fw_rev else ""

    header = (
        f"## ZTE ZXHN F7005MV3 — ZWRT (Linux {kernel_display})\n\n"
        f"- **构建时间**：`{build_date}` (Asia/Shanghai)\n"
        f"- **目标机型**：中兴 ZXHN F7005MV3（移动版 HW V3.0，`zte_f7005mv3`，`249 MiB nand-ubi`）\n"
        f"{kernel_line}"
        f"{rev_line}"
        f"- **上游源码**：[fxfall/ZWRT](https://github.com/fxfall/ZWRT) `next` (`{upstream_short}`)\n"
        f"- **上游最新提交**：{upstream_msg} (`{upstream_date}`)\n"
        f"- **默认管理地址**：`http://{lan_ip}`（用户名 `root`，初始无密码，默认中文 + Argon 主题）\n"
        f"- **默认主机名**：`{hostname}`\n"
        f"- **sing-box 版本**：`v{singbox_ver}` (`full`, NaiveProxy/libcronet=`{singbox_naive}`)\n"
        f"- **Argon 主题版本**：`v{argon_ver}`（唯一主题）\n"
        f"- **IPTV 套件 (`luci-app-zte-iptv`)**：`{enable_iptv}`\n\n"
    )

    meta_json = json.dumps(curr_meta, ensure_ascii=False, separators=(",", ":"))
    full_md = (
        f"{header}"
        f"{changelog_md}\n"
        f"{build_static_section()}\n\n"
        f"### SHA256 校验值\n"
        f"```text\n"
        f"{sha_text}\n"
        f"```\n\n"
        f"<!-- BUILD_META {meta_json} -->\n"
    )

    out_path = pathlib.Path(args.output)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(full_md, encoding="utf-8")
    print(f">>> Generated Release notes at {out_path} ({len(full_md)} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
