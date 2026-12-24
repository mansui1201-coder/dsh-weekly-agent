#!/usr/bin/env python3
"""Per-project entry point used by the installed DSH Weekly Agent button.

The older collect_evidence.py is single-project and configured by
config/agent.json. This wrapper reuses its tested snapshot/diff/finalize
implementation while keeping an independent baseline and pending report for
each directory the user selects from the DSH interface.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import sys
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import collect_evidence as core  # noqa: E402


BASE = Path(__file__).resolve().parent.parent
RULES_PATH = BASE / "config" / "rules.json"
PROJECTS_DIR = BASE / "runtime" / "projects"
REPORTS_DIR = BASE / "reports"


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temp.replace(path)


def safe_slug(name: str) -> str:
    slug = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name).strip(" .")
    return (slug or "project")[:48]


def project_key(root: Path) -> str:
    normalized = os.path.normcase(str(root))
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:12]


@contextmanager
def project_lock(state_dir: Path):
    """Serialize prepare/finalize/reset for one project across processes.

    A byte-range lock is owned by the OS and disappears automatically if a
    process crashes, so a failed Agent session cannot leave the project stuck.
    """
    lock_path = state_dir / "operation.lock"
    handle = lock_path.open("a+b")
    locked = False
    try:
        handle.seek(0, os.SEEK_END)
        if handle.tell() == 0:
            handle.write(b" ")
            handle.flush()
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise ValueError("这个目录已有周报任务正在生成或收尾，请等待原会话完成后再试。")
        locked = True
        yield
    finally:
        if locked:
            try:
                handle.seek(0)
                if os.name == "nt":
                    import msvcrt
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
        handle.close()


def write_project_files(root: Path, state_dir: Path):
    """Write per-project metadata only while holding the project lock."""
    rules = json.loads(RULES_PATH.read_text(encoding="utf-8-sig"))
    excluded = {str(x).lower() for x in rules.get("excluded_names", [])} | {"runtime"}
    # If someone selects the workspace containing this plugin itself, never
    # feed generated reports or local baselines back into a report.
    if root == BASE or root in BASE.parents:
        excluded |= {"reports", "state", "runtime"}
    excluded_names = sorted(excluded)
    excluded_suffixes = sorted(
        {str(x).lower() for x in rules.get("excluded_suffixes", [])}
    )
    meta_path = state_dir / "project.json"
    if not meta_path.exists():
        write_json(
            meta_path,
            {"project_root": root.as_posix(), "display_name": root.name or root.as_posix()},
        )

    # core.load_config() reads this per-project copy. It includes the root in
    # the scope fingerprint, so two folders can never share a baseline.
    scope_config = {
        "project_name": root.name or root.as_posix(),
        "project_root": root.as_posix(),
        "included_paths": ["."],
        "excluded_names": excluded_names,
        "excluded_suffixes": excluded_suffixes,
    }
    write_json(state_dir / "scope.json", scope_config)


def use_project(raw_root: str):
    """Validate the chosen directory, configure core paths, return its state."""
    if not raw_root or not str(raw_root).strip():
        raise ValueError("没有收到要总结的目录。")
    chosen = Path(raw_root.strip().strip('"')).expanduser()
    if not chosen.is_absolute():
        raise ValueError("界面传入的项目目录必须是绝对路径。")
    try:
        root = chosen.resolve(strict=True)
    except OSError:
        raise ValueError(f"所选目录不存在或无法访问：{chosen}")
    if not root.is_dir():
        raise ValueError(f"所选路径不是文件夹：{root}")
    if root == Path(root.anchor):
        raise ValueError("为了安全，请不要选择整个磁盘根目录。请选择具体项目文件夹。")

    key = project_key(root)
    state_dir = PROJECTS_DIR / key
    state_dir.mkdir(parents=True, exist_ok=True)
    core.CONFIG_PATH = state_dir / "scope.json"
    core.STATE_DIR = state_dir
    core.BASELINE_PATH = state_dir / "content-baseline.json"
    core.PENDING_PATH = state_dir / "pending.json"
    core.EVIDENCE_PATH = state_dir / "pending-evidence.md"
    core.LAST_RUN_PATH = state_dir / "last-run.json"
    core.REPORTS_DIR = REPORTS_DIR

    report_dir = REPORTS_DIR / f"{safe_slug(root.name or root.as_posix())}-{key[:8]}"
    return root, state_dir, report_dir


def suggested_report(report_dir: Path):
    report_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(core.TZ).strftime("%Y-%m-%d-%H%M%S")
    candidate = report_dir / f"{stamp}.md"
    number = 2
    while candidate.exists():
        candidate = report_dir / f"{stamp}-{number}.md"
        number += 1
    return candidate


def command_prepare(args):
    root, state_dir, report_dir = use_project(args.project_root)
    with project_lock(state_dir):
        write_project_files(root, state_dir)
        if core.PENDING_PATH.exists():
            raise ValueError(
                "这个目录已经有一份周报待收尾（尚未 finalize）。"
                "请等待已打开的那份周报完成；如果上次会话失败，可运行 "
                f'python "{Path(__file__).resolve()}" reset --project-root "{root}" 丢弃未完成的待处理证据。'
            )

        first = not core.BASELINE_PATH.exists()
        if first:
            core.command_init(argparse.Namespace(reset=False))

        core.command_prepare(argparse.Namespace())
        report = suggested_report(report_dir)
        print(f"项目：{root.as_posix()}")
        print(f"首次选择：{'是，已先建立初始内容基线' if first else '否，使用该目录上次成功基线'}")
        print(f"证据文件：{core.EVIDENCE_PATH}")
        print(f"建议报告路径：{report}")
        print(f"证据已准备完成。写报告后执行 finalize --project-root \"{root}\" --report \"{report}\"。")


def command_finalize(args):
    root, state_dir, report_dir = use_project(args.project_root)
    with project_lock(state_dir):
        if not core.PENDING_PATH.exists():
            raise ValueError("这个目录没有待收尾的周报证据，请先运行 prepare。")
        core.command_finalize(args)
        print(f"项目：{root.as_posix()}")
        print(f"该项目状态目录：{state_dir}")


def command_status(args):
    root, state_dir, _ = use_project(args.project_root)
    with project_lock(state_dir):
        write_project_files(root, state_dir)
        core.command_status(argparse.Namespace())
        if core.PENDING_PATH.exists():
            evidence = core.EVIDENCE_PATH.read_text(encoding="utf-8", errors="replace").splitlines()
            for line in evidence[:12]:
                if line.startswith("- 报告期间：") or line.startswith("- 周编号："):
                    print(line[2:])
        print(f"项目：{root.as_posix()}")


def command_reset(args):
    root, state_dir, _ = use_project(args.project_root)
    with project_lock(state_dir):
        write_project_files(root, state_dir)
        for path in (core.PENDING_PATH, core.EVIDENCE_PATH):
            if path.exists():
                path.unlink()
        if args.baseline:
            if core.BASELINE_PATH.exists():
                core.BASELINE_PATH.unlink()
            if core.LAST_RUN_PATH.exists():
                core.LAST_RUN_PATH.unlink()
            print("已清除这个目录的待处理证据和成功基线；下一次 prepare 会重新建立基线。")
        else:
            print("已丢弃这个目录未完成的待处理证据；成功基线保持不变。")
        print(f"项目：{root.as_posix()}")


def build_parser():
    parser = argparse.ArgumentParser(description="DSH 周报 Agent 的按目录即时工作流")
    sub = parser.add_subparsers(dest="command", required=True)
    prep = sub.add_parser("prepare", help="为所选目录生成证据（首次自动建立基线）")
    prep.add_argument("--project-root", required=True)
    fin = sub.add_parser("finalize", help="报告成功后更新所选目录的基线")
    fin.add_argument("--project-root", required=True)
    fin.add_argument("--report", required=True)
    stat = sub.add_parser("status", help="查看所选目录的基线与待处理状态")
    stat.add_argument("--project-root", required=True)
    reset = sub.add_parser("reset", help="清理所选目录的待处理证据，可选清除基线")
    reset.add_argument("--project-root", required=True)
    reset.add_argument("--baseline", action="store_true")
    return parser


def main():
    args = build_parser().parse_args()
    {
        "prepare": command_prepare,
        "finalize": command_finalize,
        "status": command_status,
        "reset": command_reset,
    }[args.command](args)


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
