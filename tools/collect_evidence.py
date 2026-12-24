"""周报 Agent 的本地证据工作流：init / prepare / finalize / status。"""

from __future__ import annotations

import argparse
import difflib
import hashlib
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path


BASE = Path(__file__).resolve().parent.parent
CONFIG_PATH = BASE / "config" / "agent.json"
STATE_DIR = BASE / "state"
BASELINE_PATH = STATE_DIR / "content-baseline.json"
PENDING_PATH = STATE_DIR / "pending.json"
EVIDENCE_PATH = STATE_DIR / "pending-evidence.md"
LAST_RUN_PATH = STATE_DIR / "last-run.json"
REPORTS_DIR = BASE / "reports"
TZ = timezone(timedelta(hours=8))
MAX_TEXT_BYTES = 300_000
MAX_FILES = 20_000
MAX_DIFF_CHARS = 12_000
MAX_TOTAL_DIFF_CHARS = 80_000


def now_text():
    return datetime.now(TZ).isoformat(timespec="seconds")


def write_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    temp.replace(path)


def load_config():
    config = json.loads(CONFIG_PATH.read_text(encoding="utf-8-sig"))
    raw_root = Path(config["project_root"]).expanduser()
    if not raw_root.is_absolute():
        raise ValueError("project_root 必须是绝对路径。")
    root = raw_root.resolve()
    if not root.is_dir():
        raise ValueError(f"project_root 不存在或不是目录：{root}")
    included = [x.strip().strip("/").replace("\\", "/") for x in config.get("included_paths", ["."])]
    if not included:
        raise ValueError("included_paths 不能为空。")
    excluded_names = sorted({x.lower() for x in config.get("excluded_names", [])})
    excluded_suffixes = sorted({x.lower() for x in config.get("excluded_suffixes", [])})
    fingerprint_data = json.dumps(
        {"project_root": root.as_posix(), "included": sorted(included), "excluded_names": excluded_names, "excluded_suffixes": excluded_suffixes},
        sort_keys=True,
    )
    fingerprint = hashlib.sha256(fingerprint_data.encode("utf-8")).hexdigest()
    return config, root, included, excluded_names, excluded_suffixes, fingerprint


def in_scope(rel, included):
    return any(item == "." or rel == item or rel.startswith(item + "/") for item in included)


def iter_project_files(root, included, excluded_names, excluded_suffixes):
    for current, dirnames, filenames in os.walk(root, followlinks=False):
        dirnames[:] = sorted(
            name for name in dirnames
            if name.lower() not in excluded_names and not (Path(current) / name).is_symlink()
        )
        for name in sorted(filenames):
            path = Path(current) / name
            if path.is_symlink():
                continue
            rel = path.relative_to(root).as_posix()
            lowered = name.lower()
            if not in_scope(rel, included):
                continue
            if lowered in excluded_names or lowered.startswith(".env.") or Path(lowered).suffix in excluded_suffixes:
                continue
            yield rel, path


def hash_file(path):
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def read_file_state(path):
    stat = path.stat()
    meta = {"sha256": None, "size": stat.st_size, "mtime_ns": stat.st_mtime_ns, "kind": "binary", "text": None, "lines": None}
    if stat.st_size > MAX_TEXT_BYTES:
        meta.update(sha256=hash_file(path), kind="too_large")
        return meta
    raw = path.read_bytes()
    meta["sha256"] = hashlib.sha256(raw).hexdigest()
    if b"\x00" in raw[:8192]:
        return meta
    text = None
    for encoding in ("utf-8-sig", "gb18030"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        return meta
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    meta.update(kind="text", text=text, lines=len(text.splitlines()))
    return meta


def take_snapshot():
    _, root, included, excluded_names, excluded_suffixes, fingerprint = load_config()
    files = {}
    for rel, path in iter_project_files(root, included, excluded_names, excluded_suffixes):
        if len(files) >= MAX_FILES:
            raise ValueError(
                f"范围内文件超过 {MAX_FILES} 个，已停止扫描。请选择更具体的项目目录，或调整 config/agent.json 的排除规则。"
            )
        try:
            files[rel] = read_file_state(path)
        except OSError as exc:
            raise ValueError(f"无法读取范围内文件 `{rel}`：{exc}。本次停止，不更新基线。")
    return files, fingerprint


def line_numbers(diff_text):
    added = removed = 0
    for line in diff_text.splitlines()[2:]:
        if line.startswith("+"):
            added += 1
        elif line.startswith("-"):
            removed += 1
    return added, removed


def build_changes(old_files, new_files):
    changes = []
    remaining = MAX_TOTAL_DIFF_CHARS
    for path in sorted(set(old_files) | set(new_files)):
        old = old_files.get(path)
        new = new_files.get(path)
        if old is None:
            status = "新增"
        elif new is None:
            status = "删除"
        elif old.get("sha256") != new.get("sha256"):
            status = "修改"
        else:
            continue
        change = {"path": path, "status": status, "diff": None, "added_lines": None, "removed_lines": None,
                  "note": None, "truncated": False}
        old_is_text = old is None or old.get("kind") == "text"
        new_is_text = new is None or new.get("kind") == "text"
        if not (old_is_text and new_is_text):
            change["note"] = "二进制文件或超过文本上限，只记录元数据变化，未提供内容 diff"
            changes.append(change)
            continue
        if remaining <= 0:
            change["note"] = "本次证据的 diff 总字数预算已用完，未提供此文件内容 diff"
            changes.append(change)
            continue
        old_text = old.get("text", "") if old else ""
        new_text = new.get("text", "") if new else ""
        full = "".join(difflib.unified_diff(old_text.splitlines(keepends=True), new_text.splitlines(keepends=True),
                                            fromfile=f"a/{path}" if old else "/dev/null",
                                            tofile=f"b/{path}" if new else "/dev/null", n=3))
        change["added_lines"], change["removed_lines"] = line_numbers(full) if full else (0, 0)
        allowance = min(MAX_DIFF_CHARS, remaining)
        if len(full) > allowance:
            change["diff"] = full[:allowance]
            change["note"] = "diff 超过单文件或总预算，已截断；未显示部分不得猜测"
            change["truncated"] = True
        else:
            change["diff"] = full
        remaining -= len(change["diff"])
        changes.append(change)
    return changes


def period_info(baseline):
    end = datetime.now(TZ)
    start = datetime.fromisoformat(baseline["saved_at"]).astimezone(TZ)
    year, week, _ = end.isocalendar()
    return {
        "week_id": f"{year}-W{week:02d}",
        "start": start.isoformat(timespec="seconds"),
        "end": end.isoformat(timespec="seconds"),
        "label": f"{start:%Y-%m-%d %H:%M} 至 {end:%Y-%m-%d %H:%M}",
    }


def render_evidence(config, baseline, changes, period, stats):
    lines = [
        "# 本周自动证据包（v1：内容快照）",
        "",
        "> 证据来自与上次成功基线的 SHA-256 内容比较。它说明文件层面的变化，不等于业务验收、上线或测试通过。",
        "",
        "## 运行信息",
        "",
        f"- 周编号：{period['week_id']}",
        f"- 报告期间：{period['label']}（Asia/Shanghai）",
        f"- 项目：{config.get('project_name', '未命名项目')}",
        f"- 生成时间：{now_text()}",
        f"- 上次成功基线：{baseline.get('saved_at')}",
        f"- 当前范围内文件数：{stats['current_files']}",
        "",
        "## 自动统计",
        "",
        f"- 新增 {stats['新增']}，修改 {stats['修改']}，删除 {stats['删除']}，内容未变 {stats['unchanged']}。",
        "",
        "## 变更详情",
        "",
    ]
    if not changes:
        lines.extend(["与上次成功基线相比，本期没有检测到范围内文件内容变化。", ""])
    for item in changes:
        path = item["path"]
        counts = ""
        if item["added_lines"] is not None:
            counts = f"（+{item['added_lines']} / -{item['removed_lines']}）"
        lines.append(f"### {item['status']} `{path}` {counts}")
        lines.append("")
        if item["diff"]:
            ticks = "```"
            while ticks in item["diff"]:
                ticks += "`"
            lines.extend([ticks + "diff", item["diff"].rstrip("\n"), ticks, ""])
        if item["note"]:
            lines.append("> " + item["note"])
            lines.append("")
        if not item["diff"] and not item["note"]:
            lines.append("（无可显示的文本行差异。）")
            lines.append("")
    lines.extend([
        "## 使用限制",
        "",
        "- 只比较文件内容；没有运行项目、测试或构建，也没有查看需求验收、线上指标或 Git 提交意图。",
        "- “新增/修改/删除”描述文件层面的事实，不等于需求已经完成；“新增文件”也可能是复制或导入的旧内容。",
        "- diff 被截断、仅二进制/超大文件或没有 diff 的条目，只能说明检测到了变化，具体影响待确认。",
        "- 报告必须写明本次依据内容快照增量，并保留上述限制；不得编造未观察到的结果。",
        "",
    ])
    return "\n".join(lines)


def command_init(args):
    if BASELINE_PATH.exists() and not args.reset:
        raise ValueError("正式基线已经存在。若确实要用当前状态重建，请运行 init --reset。")
    files, fingerprint = take_snapshot()
    baseline = {"version": 1, "scope_fingerprint": fingerprint, "saved_at": now_text(), "files": files}
    write_json(BASELINE_PATH, baseline)
    for pending in (PENDING_PATH, EVIDENCE_PATH):
        if pending.exists():
            pending.unlink()
    print(f"已建立正式初始基线：{len(files)} 个范围内文件。")
    print(f"基线文件：{BASELINE_PATH}")
    print("初始基线不生成周报；等文件变化后再运行 prepare。")


def load_baseline():
    if not BASELINE_PATH.exists():
        raise ValueError("还没有正式基线，请先运行 init。")
    try:
        data = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"无法读取正式基线：{exc}")
    if data.get("version") != 1 or not isinstance(data.get("files"), dict):
        raise ValueError("正式基线格式异常，请检查 state\\content-baseline.json。")
    return data


def command_prepare(_args):
    config, _, _, _, _, fingerprint = load_config()
    baseline = load_baseline()
    if baseline.get("scope_fingerprint") != fingerprint:
        raise ValueError("范围配置与上次成功基线不同。请确认范围后运行 init --reset 重建基线，再继续。")
    new_files, fingerprint = take_snapshot()
    old_files = baseline["files"]
    changes = build_changes(old_files, new_files)
    stats = {"新增": 0, "修改": 0, "删除": 0}
    for item in changes:
        stats[item["status"]] += 1
    stats["current_files"] = len(new_files)
    stats["unchanged"] = len(set(old_files) & set(new_files)) - stats["修改"]
    period = period_info(baseline)
    pending = {"snapshot": {"version": 1, "scope_fingerprint": fingerprint, "saved_at": now_text(), "files": new_files},
               "period": period, "stats": stats, "created_at": now_text()}
    EVIDENCE_PATH.parent.mkdir(parents=True, exist_ok=True)
    write_json(PENDING_PATH, pending)
    EVIDENCE_PATH.write_text(render_evidence(config, baseline, changes, period, stats), encoding="utf-8")
    print(f"已生成待写报告的证据包：{EVIDENCE_PATH}")
    print(f"报告期间：{period['label']}；周编号：{period['week_id']}")
    print(f"新增 {stats['新增']}，修改 {stats['修改']}，删除 {stats['删除']}，内容未变 {stats['unchanged']}。")
    print("尚未更新基线。等报告保存成功后运行 finalize --report <报告路径>。")


def command_finalize(args):
    if not PENDING_PATH.exists() or not EVIDENCE_PATH.exists():
        raise ValueError("没有待处理的证据，请先运行 prepare。")
    pending = json.loads(PENDING_PATH.read_text(encoding="utf-8"))
    snapshot = pending["snapshot"]
    _, _, _, _, _, fingerprint = load_config()
    if snapshot.get("scope_fingerprint") != fingerprint:
        raise ValueError("prepare 之后范围配置发生变化，请重新运行 prepare，不能提交旧证据。")
    REPORTS_DIR.mkdir(parents=True, exist_ok=True)
    raw_report = Path(args.report)
    candidates = [raw_report] if raw_report.is_absolute() else [Path.cwd() / raw_report, BASE / raw_report]
    report = next((candidate.resolve() for candidate in candidates if candidate.exists()), None)
    if report is None:
        raise ValueError(f"找不到报告文件：{args.report}")
    if not report.is_relative_to(REPORTS_DIR.resolve()) or report == REPORTS_DIR.resolve():
        raise ValueError(f"报告必须保存在 {REPORTS_DIR} 内，当前路径是：{report}")
    if not report.is_file() or report.suffix.lower() != ".md":
        raise ValueError("报告必须是 Markdown（.md）文件。")
    try:
        text = report.read_text(encoding="utf-8-sig")
    except (OSError, UnicodeError) as exc:
        raise ValueError(f"报告无法按 UTF-8 读取：{exc}")
    if not text.strip():
        raise ValueError("报告是空文件，不能更新基线。")
    if "{{" in text or "}}" in text:
        raise ValueError("报告中仍有 {{...}} 模板占位符，请补全后再 finalize。")

    baseline = {"version": 1, "scope_fingerprint": snapshot["scope_fingerprint"], "saved_at": snapshot["saved_at"], "files": snapshot["files"]}
    write_json(BASELINE_PATH, baseline)
    report_rel = report.relative_to(BASE).as_posix()
    write_json(LAST_RUN_PATH, {"last_success_at": pending["created_at"], "last_report": report_rel, "period": pending["period"], "stats": pending["stats"]})
    for pending_file in (PENDING_PATH, EVIDENCE_PATH):
        try:
            pending_file.unlink()
        except OSError:
            pass
    print("已更新成功基线并记录报告：")
    print(f"  报告：{report}")
    print(f"  周编号：{pending['period']['week_id']}；纳入下一次比较的文件数：{len(snapshot['files'])}")
    print("  待处理证据已清理；下一次 prepare 只需比较这份新基线。")


def command_status(_args):
    if BASELINE_PATH.exists():
        baseline = json.loads(BASELINE_PATH.read_text(encoding="utf-8"))
        print(f"正式基线：{len(baseline.get('files', {}))} 个文件，保存于 {baseline.get('saved_at')}")
    else:
        print("尚未建立正式基线，请运行 init。")
    print("待处理证据：" + ("存在（尚未 finalize）" if PENDING_PATH.exists() else "无"))
    if LAST_RUN_PATH.exists():
        last = json.loads(LAST_RUN_PATH.read_text(encoding="utf-8"))
        print(f"上次成功报告：{last.get('last_report')}")


def build_parser():
    parser = argparse.ArgumentParser(description="周报 Agent 的本地证据工作流")
    sub = parser.add_subparsers(dest="command", required=True)
    init_parser = sub.add_parser("init", help="建立正式内容基线")
    init_parser.add_argument("--reset", action="store_true", help="用当前文件状态重建基线")
    sub.add_parser("prepare", help="比较当前文件与基线，生成待写证据包")
    finalizer = sub.add_parser("finalize", help="报告成功后更新基线")
    finalizer.add_argument("--report", required=True)
    sub.add_parser("status", help="查看基线和待处理状态")
    return parser


def main():
    args = build_parser().parse_args()
    {"init": command_init, "prepare": command_prepare, "finalize": command_finalize, "status": command_status}[args.command](args)


if __name__ == "__main__":
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    try:
        main()
    except (ValueError, KeyError, OSError, json.JSONDecodeError) as exc:
        print(f"错误：{exc}", file=sys.stderr)
        raise SystemExit(2)
