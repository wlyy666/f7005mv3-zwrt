#!/usr/bin/env python3
"""Monitor upstream repositories and trigger ZTE ZXHN F7005MV3 ZWRT builds.

Features:
- Watches fxfall/ZWRT (next), Momo, sing-box, Argon, and UniShare paths.
- Skips dispatch if the build workflow is currently queued or in progress.
- Applies a configurable quiet window (debounce) so paired commits coalesce.
- Only updates state after workflow_dispatch succeeds.
"""

import argparse
import datetime
import json
import os
import pathlib
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request

DEFAULT_TARGET_REPO = "pangyuanyang-sketch/f7005mv3-zwrt"
DEFAULT_TARGET_REF = "main"
CST_TZ = datetime.timezone(datetime.timedelta(hours=8), name="Asia/Shanghai")

WORKFLOWS = [
    ("ZTE ZXHN F7005MV3", "build-f7005mv3.yml"),
]

UPSTREAMS = [
    {
        "key": "zwrt",
        "label": "fxfall/ZWRT (next)",
        "type": "branch",
        "repo": "fxfall/ZWRT",
        "ref": "next",
    },
    {
        "key": "openwrt_momo",
        "label": "nikkinikki-org/OpenWrt-momo (main)",
        "type": "branch",
        "repo": "nikkinikki-org/OpenWrt-momo",
        "ref": "main",
    },
    {
        "key": "sing_box",
        "label": "SagerNet/sing-box (latest beta)",
        "type": "beta_release",
        "repo": "SagerNet/sing-box",
    },
    {
        "key": "luci_theme_argon",
        "label": "jerrykuku/luci-theme-argon (latest release)",
        "type": "release",
        "repo": "jerrykuku/luci-theme-argon",
    },
    {
        "key": "unishare",
        "label": "linkease/nas-packages (unishare)",
        "type": "path_commit",
        "repo": "linkease/nas-packages",
        "ref": "master",
        "path": "network/services/unishare",
    },
    {
        "key": "webdav2",
        "label": "linkease/nas-packages (webdav2)",
        "type": "path_commit",
        "repo": "linkease/nas-packages",
        "ref": "master",
        "path": "network/services/webdav2",
    },
    {
        "key": "luci_app_unishare",
        "label": "linkease/nas-packages-luci (luci-app-unishare)",
        "type": "path_commit",
        "repo": "linkease/nas-packages-luci",
        "ref": "main",
        "path": "luci/luci-app-unishare",
    },
]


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


def github_request(url, token=None, method="GET", payload=None):
    headers = {
        "User-Agent": "f7005mv3-zwrt-upstream-watcher",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"

    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=25) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return resp.status, (json.loads(body) if body.strip() else None)
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"GitHub API {method} {url} failed ({e.code}): {err_body}") from e


def parse_iso_utc(ts):
    if not ts:
        return None
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    return datetime.datetime.fromisoformat(ts).astimezone(datetime.timezone.utc)


def parse_blackout_window(spec):
    """Parse hour blackout window like '2-9' (02:00 inclusive to 09:00 exclusive).

    Returns (start_hour, end_hour) or None when disabled ('none' / '').
    """
    raw = (spec or "").strip().lower()
    if not raw or raw in ("none", "off", "false", "0"):
        return None
    if "-" not in raw:
        raise ValueError(f"Invalid --blackout-window '{spec}', expected START-END (e.g. 2-9) or none")
    start_s, end_s = raw.split("-", 1)
    start_h, end_h = int(start_s), int(end_s)
    if not (0 <= start_h <= 23 and 0 <= end_h <= 23) or start_h == end_h:
        raise ValueError(f"Invalid --blackout-window hours '{spec}', expected distinct integers in 0..23")
    return start_h, end_h


def is_in_blackout(now_utc, window):
    """Return True if now_utc falls inside [start_hour:00, end_hour:00) in Asia/Shanghai."""
    if not window:
        return False
    start_h, end_h = window
    hour = now_utc.astimezone(CST_TZ).hour
    if start_h < end_h:
        return start_h <= hour < end_h
    return hour >= start_h or hour < end_h


def fetch_upstream_item(item, token):
    kind = item["type"]
    repo = item["repo"]

    if kind == "branch":
        ref = urllib.parse.quote(item["ref"], safe="")
        _, data = github_request(f"https://api.github.com/repos/{repo}/commits/{ref}", token)
        sha = data["sha"]
        msg = (data["commit"].get("message") or "").splitlines()[0].strip()
        ts = data["commit"]["committer"]["date"]
        return {"id": sha, "short": sha[:8], "timestamp": ts, "summary": msg}

    if kind == "path_commit":
        q = urllib.parse.urlencode({"sha": item["ref"], "path": item["path"], "per_page": 1})
        _, data = github_request(f"https://api.github.com/repos/{repo}/commits?{q}", token)
        if not data:
            raise RuntimeError(f"No commits found for {repo}:{item['path']}")
        c = data[0]
        sha = c["sha"]
        msg = (c["commit"].get("message") or "").splitlines()[0].strip()
        ts = c["commit"]["committer"]["date"]
        return {"id": sha, "short": sha[:8], "timestamp": ts, "summary": msg}

    if kind == "release":
        _, data = github_request(f"https://api.github.com/repos/{repo}/releases/latest", token)
        tag = data["tag_name"]
        ts = data.get("published_at") or data.get("created_at") or ""
        name = (data.get("name") or tag).strip()
        return {"id": tag, "short": tag, "timestamp": ts, "summary": name}

    if kind == "beta_release":
        _, releases = github_request(f"https://api.github.com/repos/{repo}/releases?per_page=30", token)
        if not releases:
            raise RuntimeError(f"No releases found for {repo}")
        chosen = next(
            (r for r in releases if r.get("prerelease") and "beta" in (r.get("tag_name") or "").lower()),
            None,
        )
        if not chosen:
            chosen = next((r for r in releases if r.get("prerelease")), releases[0])
        tag = chosen["tag_name"]
        ts = chosen.get("published_at") or chosen.get("created_at") or ""
        name = (chosen.get("name") or tag).strip()
        return {"id": tag, "short": tag, "timestamp": ts, "summary": name}

    raise ValueError(f"Unsupported upstream type: {kind}")


def find_active_runs(target_repo, token):
    active = []
    for label, wf_file in WORKFLOWS:
        for status in ("in_progress", "queued"):
            q = urllib.parse.urlencode({"status": status, "per_page": 5})
            url = (
                f"https://api.github.com/repos/{target_repo}/actions/workflows/"
                f"{wf_file}/runs?{q}"
            )
            _, data = github_request(url, token)
            for run in data.get("workflow_runs", []):
                active.append(
                    {
                        "workflow": label,
                        "file": wf_file,
                        "id": run["id"],
                        "status": run["status"],
                        "url": run["html_url"],
                    }
                )
    return active


def dispatch_workflow(target_repo, target_ref, wf_file, inputs, token):
    if not token:
        raise RuntimeError("Missing GITHUB_TOKEN / GH_TOKEN; cannot dispatch workflows.")
    url = (
        f"https://api.github.com/repos/{target_repo}/actions/workflows/"
        f"{wf_file}/dispatches"
    )
    status, _ = github_request(
        url,
        token=token,
        method="POST",
        payload={"ref": target_ref, "inputs": inputs},
    )
    if status != 204:
        raise RuntimeError(f"Unexpected HTTP {status} dispatching {wf_file}")


def set_github_output(name, value):
    out_path = os.environ.get("GITHUB_OUTPUT")
    if out_path:
        with open(out_path, "a", encoding="utf-8") as fh:
            fh.write(f"{name}={value}\n")


def write_step_summary(markdown_text):
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY")
    if summary_path:
        with open(summary_path, "a", encoding="utf-8") as fh:
            fh.write(markdown_text + "\n")


def build_summary_md(decision, current_items, prev_items, changes):
    lines = [
        "## Upstream Watch Summary",
        "",
        f"- **Decision**: {decision}",
        "",
        "| Upstream | Previous | Latest | Status | Summary |",
        "| :--- | :--- | :--- | :--- | :--- |",
    ]
    changed_keys = {c["key"] for c in changes}
    for spec in UPSTREAMS:
        key = spec["key"]
        cur = current_items[key]
        prev = prev_items.get(key)
        prev_short = f"`{prev['short']}`" if prev else "`(none)`"
        cur_short = f"`{cur['short']}`"
        badge = "UPDATED" if key in changed_keys else "unchanged"
        safe_summary = cur["summary"].replace("|", "\\|")[:80]
        lines.append(f"| {spec['label']} | {prev_short} | {cur_short} | {badge} | {safe_summary} |")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description="Watch upstream repos and dispatch F7005MV3 builds.")
    parser.add_argument("--state-file", required=True)
    parser.add_argument("--target-repo", default=os.environ.get("GITHUB_REPOSITORY", DEFAULT_TARGET_REPO))
    parser.add_argument("--target-ref", default=DEFAULT_TARGET_REF)
    parser.add_argument("--quiet-minutes", type=float, default=10.0)
    parser.add_argument(
        "--blackout-window",
        default="2-9",
        help="Asia/Shanghai hour window to defer auto-builds, e.g. '2-9' for [02:00, 09:00), or 'none'.",
    )
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--init-state", action="store_true")
    args = parser.parse_args()

    token = resolve_token()
    state_path = pathlib.Path(args.state_file)
    prev_state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.is_file() else {}
    prev_items = prev_state.get("upstreams", {})

    print(f">>> Checking {len(UPSTREAMS)} upstream sources for {args.target_repo}...")
    current_items = {}
    for spec in UPSTREAMS:
        info = fetch_upstream_item(spec, token)
        current_items[spec["key"]] = info
        print(f"  - {spec['label']}: {info['short']} ({info['timestamp']}) {info['summary']}")

    changes = []
    for spec in UPSTREAMS:
        key = spec["key"]
        prev = prev_items.get(key)
        cur = current_items[key]
        if not prev or prev.get("id") != cur["id"]:
            changes.append(
                {
                    "key": key,
                    "label": spec["label"],
                    "from": prev.get("short") if prev else None,
                    "to": cur["short"],
                    "timestamp": cur["timestamp"],
                    "summary": cur["summary"],
                }
            )

    now_utc = datetime.datetime.now(datetime.timezone.utc)
    now_cst = now_utc.astimezone(CST_TZ)
    blackout_window = parse_blackout_window(args.blackout_window)
    new_state_payload = {
        "updated_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "upstreams": current_items,
    }

    def save_state(extra=None):
        payload = dict(new_state_payload)
        if extra:
            payload.update(extra)
        state_path.parent.mkdir(parents=True, exist_ok=True)
        state_path.write_text(
            json.dumps(payload, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )

    if args.init_state:
        if not args.dry_run:
            save_state({"note": "baseline initialized without dispatching builds"})
            set_github_output("state_changed", "true")
        else:
            set_github_output("state_changed", "false")
        set_github_output("dispatched", "false")
        decision = "Initialized upstream baseline (no builds dispatched)."
        print(f">>> {decision}")
        write_step_summary(build_summary_md(decision, current_items, prev_items, changes))
        return 0

    if not prev_items and not args.force:
        if not args.dry_run:
            save_state({"note": "auto-initialized baseline on first run"})
            set_github_output("state_changed", "true")
        else:
            set_github_output("state_changed", "false")
        set_github_output("dispatched", "false")
        decision = "No prior state found; saved initial upstream baseline without triggering builds."
        print(f">>> {decision}")
        write_step_summary(build_summary_md(decision, current_items, prev_items, changes))
        return 0

    if not changes and not args.force:
        set_github_output("state_changed", "false")
        set_github_output("dispatched", "false")
        decision = "All monitored upstreams are unchanged; no builds triggered."
        print(f">>> {decision}")
        write_step_summary(build_summary_md(decision, current_items, prev_items, changes))
        return 0

    print(f">>> Detected {len(changes)} upstream update(s):")
    for c in changes:
        print(f"  * {c['label']}: {c['from']} -> {c['to']} ({c['summary']})")

    if not args.force and is_in_blackout(now_utc, blackout_window):
        start_h, end_h = blackout_window
        set_github_output("state_changed", "false")
        set_github_output("dispatched", "false")
        decision = (
            f"Deferred: current time {now_cst.strftime('%H:%M')} Asia/Shanghai is inside "
            f"auto-build blackout window ({start_h:02d}:00-{end_h:02d}:00); "
            f"pending update(s) will be built at {end_h:02d}:00."
        )
        print(f">>> {decision}")
        write_step_summary(build_summary_md(decision, current_items, prev_items, changes))
        return 0

    if not args.force:
        active = find_active_runs(args.target_repo, token)
        if active:
            set_github_output("state_changed", "false")
            set_github_output("dispatched", "false")
            details = ", ".join(f"{a['workflow']} #{a['id']} ({a['status']})" for a in active)
            decision = f"Deferred: build already active ({details}); state kept pending for next check."
            print(f">>> {decision}")
            write_step_summary(build_summary_md(decision, current_items, prev_items, changes))
            return 0

    if changes and not args.force and args.quiet_minutes > 0:
        parsed_times = [parse_iso_utc(c["timestamp"]) for c in changes if c.get("timestamp")]
        parsed_times = [t for t in parsed_times if t is not None]
        if parsed_times:
            newest = max(parsed_times)
            age_min = (now_utc - newest).total_seconds() / 60.0
            if 0.0 <= age_min < args.quiet_minutes:
                set_github_output("state_changed", "false")
                set_github_output("dispatched", "false")
                decision = (
                    f"Deferred: newest upstream change is {age_min:.1f} min old "
                    f"(< {args.quiet_minutes:g} min quiet window); waiting for paired commits."
                )
                print(f">>> {decision}")
                write_step_summary(build_summary_md(decision, current_items, prev_items, changes))
                return 0

    dispatch_inputs = {
        "publish_release": "true",
    }

    if args.dry_run:
        set_github_output("state_changed", "false")
        set_github_output("dispatched", "false")
        decision = f"Dry run: would dispatch F7005MV3 build with inputs={json.dumps(dispatch_inputs)}."
        print(f">>> {decision}")
        write_step_summary(build_summary_md(decision, current_items, prev_items, changes))
        return 0

    for label, wf_file in WORKFLOWS:
        print(f">>> Dispatching {label} ({wf_file}) on ref={args.target_ref}...")
        dispatch_workflow(args.target_repo, args.target_ref, wf_file, dispatch_inputs, token)
        print(f"    OK: {wf_file} dispatched.")

    save_state(
        {
            "last_dispatched_at": now_utc.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "last_dispatched_workflows": [wf for _, wf in WORKFLOWS],
            "last_changes": changes,
        }
    )
    set_github_output("state_changed", "true")
    set_github_output("dispatched", "true")
    decision = (
        f"Dispatched F7005MV3 build for {len(changes)} upstream update(s)."
    )
    print(f">>> {decision}")
    write_step_summary(build_summary_md(decision, current_items, prev_items, changes))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"::error::{exc}", file=sys.stderr)
        sys.exit(1)
