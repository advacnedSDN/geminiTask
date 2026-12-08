"""Zero-token CLI entrypoint for Gemini_Bridge."""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
from pathlib import Path

from bridge.auth import AuthConfigError, build_drive_service
from bridge.config import BridgeConfig, load_config
from bridge.drive_sync import DriveBridgeSyncer, SyncSecurityError, clean_local_inbox
from bridge.preprocessor import (
    PreprocessSecurityError,
    bundle_source_directory,
    generate_git_diff_summary,
    load_samples_to_inbox,
)
from bridge.sanitizer import Sanitizer
from bridge.task_parser import TaskValidationError, parse_task_file


def _make_sanitizer(cfg: BridgeConfig) -> Sanitizer:
    return Sanitizer.from_ignore_file(
        ignore_file=cfg.ignore_file,
        blocked_filenames=cfg.blocked_filenames,
        max_file_size_bytes=cfg.max_file_size_bytes,
        scan_secrets=cfg.scan_secrets_before_upload,
    )


def cmd_check(cfg: BridgeConfig, _args: argparse.Namespace) -> int:
    """Validate TASK.md and run offline security scan on 00_control & 01_inbox."""
    sanitizer = _make_sanitizer(cfg)
    task_file = cfg.control_dir / "TASK.md"

    task = parse_task_file(task_file)
    print(f"[OK] TASK.md 校验通过: task_id={task.task_id}, status={task.status}, scan_mode={task.scan_mode}")
    print(f"     outputs={task.outputs}, exclude_keywords={task.exclude_keywords}")

    control_files, control_skipped = sanitizer.collect_safe_files(cfg.control_dir)
    inbox_files, inbox_skipped = sanitizer.collect_safe_files(cfg.inbox_dir)

    findings = sanitizer.audit_files(control_files + inbox_files)
    if findings:
        print("[FAIL] 检测到疑似敏感凭据，禁止上传：", file=sys.stderr)
        for f in findings:
            print(f"  - {f.file_path}:{f.line_no} [{f.rule_name}]", file=sys.stderr)
        return 2

    print(f"[OK] 00_control 待同步安全文件: {len(control_files)} 个（已跳过 {len(control_skipped)} 个）")
    print(f"[OK] 01_inbox   待同步安全文件: {len(inbox_files)} 个（已跳过 {len(inbox_skipped)} 个）")
    for path, reason in control_skipped + inbox_skipped:
        print(f"     [SKIP] {path.name}: {reason}")
    return 0


def cmd_prep_git_diff(cfg: BridgeConfig, args: argparse.Namespace) -> int:
    sanitizer = _make_sanitizer(cfg)
    prep = cfg.preprocess_cfg
    out_file = cfg.inbox_dir / prep.get("recent_changes_filename", "RECENT_CHANGES.md")
    result = generate_git_diff_summary(
        repo_path=Path(args.repo),
        output_file=out_file,
        sanitizer=sanitizer,
        commit_count=args.commits or int(prep.get("default_git_commit_count", 10)),
        base_ref=args.base,
        max_diff_chars=int(prep.get("max_diff_chars", 120_000)),
    )
    print(f"[OK] 已生成 Git 变更摘要: {result}")
    return 0


def cmd_prep_bundle(cfg: BridgeConfig, args: argparse.Namespace) -> int:
    sanitizer = _make_sanitizer(cfg)
    prep = cfg.preprocess_cfg
    out_dir = cfg.inbox_dir / prep.get("bundle_subdir", "src_bundles")
    src = Path(args.source)
    bundle_name = args.name or src.resolve().name
    written, included, skipped = bundle_source_directory(
        source_dir=src,
        output_dir=out_dir,
        bundle_name=bundle_name,
        sanitizer=sanitizer,
        allowed_extensions=prep.get("allowed_code_extensions"),
        max_bundle_chars=int(prep.get("max_bundle_chars", 180_000)),
    )
    print(f"[OK] 源码聚合完成: 收录 {included} 个文件（跳过 {skipped} 个），生成 {len(written)} 个分包：")
    for p in written:
        print(f"  - {p}")
    return 0


def cmd_prep_load_samples(cfg: BridgeConfig, _args: argparse.Namespace) -> int:
    copied = load_samples_to_inbox(cfg.root_dir / "samples", cfg.inbox_dir)
    print(f"[OK] 已拷贝 {len(copied)} 个 Phase 0 验证样本到 {cfg.inbox_dir}:")
    for p in copied:
        print(f"  - {p.name}")
    return 0


def cmd_init(cfg: BridgeConfig, args: argparse.Namespace) -> int:
    service = build_drive_service(cfg, interactive=not args.non_interactive)
    syncer = DriveBridgeSyncer(service, cfg)
    ids = syncer.ensure_bridge_folders(create_dedicated=args.create_dedicated)
    print("[OK] Google Drive OAuth 鉴权与三区目录校验通过：")
    print(f"  - Gemini_Bridge : {ids['root']}")
    print(f"  - 00_control    : {ids['control']}")
    print(f"  - 01_inbox      : {ids['inbox']}")
    print(f"  - 02_outbox     : {ids['outbox']}")
    return 0


def _print_push_summary(zone: str, report: object, dry_run: bool) -> None:
    prefix = "[DRY-RUN] " if dry_run else ""
    print(
        f"{prefix}[{zone}] 新建={len(report.created)} 原地更新={len(report.updated)} "
        f"未变更跳过={len(report.skipped_unchanged)} 过滤跳过={len(report.skipped_filtered)}"
    )
    for item in report.created:
        print(f"  + CREATE {item}")
    for item in report.updated:
        print(f"  ~ UPDATE {item}")


def cmd_push(cfg: BridgeConfig, args: argparse.Namespace) -> int:
    # Always validate TASK.md before pushing control
    if not args.inbox_only:
        parse_task_file(cfg.control_dir / "TASK.md")

    sanitizer = _make_sanitizer(cfg)
    service = build_drive_service(cfg, interactive=not args.non_interactive)
    syncer = DriveBridgeSyncer(service, cfg)

    if not args.inbox_only:
        rep_ctl = syncer.push_directory(
            local_dir=cfg.control_dir,
            remote_folder_id=cfg.control_folder_id,
            zone_name="00_control",
            sanitizer=sanitizer,
            dry_run=args.dry_run,
            force=args.force,
        )
        _print_push_summary("00_control", rep_ctl, args.dry_run)

    if not args.control_only:
        rep_in = syncer.push_directory(
            local_dir=cfg.inbox_dir,
            remote_folder_id=cfg.inbox_folder_id,
            zone_name="01_inbox",
            sanitizer=sanitizer,
            dry_run=args.dry_run,
            force=args.force,
        )
        _print_push_summary("01_inbox", rep_in, args.dry_run)

    return 0


def cmd_pull(cfg: BridgeConfig, args: argparse.Namespace) -> int:
    service = build_drive_service(cfg, interactive=not args.non_interactive)
    syncer = DriveBridgeSyncer(service, cfg)
    rep = syncer.pull_outbox(
        remote_outbox_id=cfg.outbox_folder_id,
        local_outbox_dir=cfg.outbox_dir,
        dry_run=args.dry_run,
        force=args.force,
    )
    prefix = "[DRY-RUN] " if args.dry_run else ""
    print(f"{prefix}[02_outbox] 拉取/导出={len(rep.downloaded)} 未变更跳过={len(rep.skipped_unchanged)}")
    for item in rep.downloaded:
        print(f"  ↓ {item}")
    return 0


def cmd_sync(cfg: BridgeConfig, args: argparse.Namespace) -> int:
    args.control_only = False
    args.inbox_only = False
    rc = cmd_push(cfg, args)
    if rc != 0:
        return rc
    return cmd_pull(cfg, args)


def _print_clean_summary(results: dict[str, object], dry_run: bool) -> None:
    prefix = "[DRY-RUN] " if dry_run else ""
    total = sum(len(rep.trashed) for rep in results.values())
    print(f"{prefix}[CLEAN] 云端三区移入回收站完成，共清理 {total} 项：")
    for zone, rep in results.items():
        print(f"  - {zone}: {len(rep.trashed)} 项")
        for item in rep.trashed:
            print(f"      x TRASH {item}")


def cmd_clean(cfg: BridgeConfig, args: argparse.Namespace) -> int:
    """Step 1: Trash contents of all three remote zones for a clean task environment."""
    service = build_drive_service(cfg, interactive=not args.non_interactive)
    syncer = DriveBridgeSyncer(service, cfg)
    results = syncer.clean_all_remote_zones(dry_run=args.dry_run)
    _print_clean_summary(results, args.dry_run)

    if args.include_local_inbox:
        removed = clean_local_inbox(cfg.inbox_dir, dry_run=args.dry_run)
        prefix = "[DRY-RUN] " if args.dry_run else ""
        print(f"{prefix}[LOCAL] 清理本地 01_inbox: {len(removed)} 项")
    return 0


def _notify_desktop(title: str, body: str) -> None:
    """Best-effort non-blocking Linux desktop notification (silently skipped on headless hosts)."""
    if shutil.which("notify-send"):
        try:
            subprocess.run(
                ["notify-send", title, body],
                check=False,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=3,
            )
        except Exception:
            pass


def _is_pid_running(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


def _spawn_watch_daemon(cfg: BridgeConfig, task_id: str, args: argparse.Namespace) -> int:
    """Spawn a detached zero-token background Python watcher for task_id."""
    logs_dir = cfg.root_dir / "workspace" / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    pid_file = cfg.root_dir / f".bridge_watch_{task_id}.pid"
    log_file = logs_dir / f"watch_{task_id}.log"

    if pid_file.is_file():
        try:
            existing_pid = int(pid_file.read_text(encoding="utf-8").strip())
            if _is_pid_running(existing_pid):
                print(
                    f"[INFO] task_id={task_id} 已有后台轮询进程运行中 (PID={existing_pid})，日志: {log_file}"
                )
                return 0
        except ValueError:
            pass

    cmd = [
        sys.executable,
        "-m",
        "bridge",
        "--config",
        str(cfg.config_path),
        "--non-interactive",
        "watch",
        "--task-id",
        task_id,
        "--interval",
        str(getattr(args, "interval", 60)),
        "--timeout",
        str(getattr(args, "timeout", 7200)),
        "--stable-polls",
        str(getattr(args, "stable_polls", 3)),
    ]
    if getattr(args, "require_done", False):
        cmd.append("--require-done")
    if getattr(args, "out_dir", None):
        cmd.extend(["--out-dir", str(Path(args.out_dir).resolve())])
    if getattr(args, "no_clean", False):
        cmd.append("--no-clean")
    if getattr(args, "include_local_inbox", False):
        cmd.append("--include-local-inbox")
    if getattr(args, "force", False):
        cmd.append("--force")

    env = os.environ.copy()
    src_dir = str(cfg.root_dir / "src")
    existing_pp = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{src_dir}:{existing_pp}" if existing_pp else src_dir

    with log_file.open("a", encoding="utf-8") as log_fh:
        proc = subprocess.Popen(
            cmd,
            cwd=str(cfg.root_dir),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )
    pid_file.write_text(f"{proc.pid}\n", encoding="utf-8")
    print(f"[OK] 已启动后台 0 Token 轮询进程 (PID={proc.pid}, task_id={task_id})")
    print(f"     实时日志: {log_file}")
    print(f"     查看进度: tail -f {log_file}")
    return 0


def cmd_watch(cfg: BridgeConfig, args: argparse.Namespace) -> int:
    """Zero-token background/foreground poller watching 02_outbox LOCK_/DONE_ markers."""
    task_id = args.task_id
    if not task_id:
        task = parse_task_file(cfg.control_dir / "TASK.md")
        task_id = task.task_id

    if args.daemon:
        return _spawn_watch_daemon(cfg, task_id, args)

    pid_file = cfg.root_dir / f".bridge_watch_{task_id}.pid"
    pid_file.write_text(f"{os.getpid()}\n", encoding="utf-8")
    try:
        service = build_drive_service(cfg, interactive=not args.non_interactive)
        syncer = DriveBridgeSyncer(service, cfg)
        out_dir = Path(args.out_dir).resolve() if args.out_dir else cfg.outbox_dir

        def _flush_print(msg: str) -> None:
            print(msg, flush=True)

        result = syncer.watch_and_collect(
            task_id=task_id,
            interval_sec=float(args.interval),
            timeout_sec=float(args.timeout),
            stable_polls=int(args.stable_polls),
            require_done=bool(args.require_done),
            out_dir=out_dir,
            auto_clean=not bool(args.no_clean),
            include_local_inbox=bool(args.include_local_inbox),
            force=bool(args.force),
            log_fn=_flush_print,
        )
        if result.status == "COLLECTED":
            files = result.pull_report.downloaded if result.pull_report else []
            print(f"[DONE] 任务 {task_id} 已自动回收完成（{result.reason}）：", flush=True)
            for rel in files:
                print(f"  ↓ {out_dir / rel}", flush=True)
            _notify_desktop(
                f"Gemini_Bridge 完成: {task_id}",
                f"已自动拉回 {len(files)} 份结果至 {out_dir}",
            )
            return 0
        if result.status == "TIMEOUT":
            print(f"[TIMEOUT] {result.reason}", file=sys.stderr, flush=True)
            return 3
        print(f"[ERROR] {result.reason}", file=sys.stderr, flush=True)
        return 4
    finally:
        if pid_file.is_file():
            try:
                if int(pid_file.read_text(encoding="utf-8").strip()) == os.getpid():
                    pid_file.unlink(missing_ok=True)
            except (OSError, ValueError):
                pass


def cmd_submit(cfg: BridgeConfig, args: argparse.Namespace) -> int:
    """Step 2: Optional clean-first, then validate & push TASK.md + 01_inbox materials."""
    # Always validate TASK.md BEFORE touching any remote folder!
    task = parse_task_file(cfg.control_dir / "TASK.md")

    sanitizer = _make_sanitizer(cfg)
    # Fail fast on secret audit BEFORE cleaning remote zones!
    ctl_files, _ = sanitizer.collect_safe_files(cfg.control_dir)
    in_files, _ = sanitizer.collect_safe_files(cfg.inbox_dir)
    findings = sanitizer.audit_files(ctl_files + in_files)
    if findings:
        raise SyncSecurityError(findings)

    service = build_drive_service(cfg, interactive=not args.non_interactive)
    syncer = DriveBridgeSyncer(service, cfg)

    if args.clean_first:
        clean_res = syncer.clean_all_remote_zones(dry_run=args.dry_run)
        _print_clean_summary(clean_res, args.dry_run)

    rep_ctl = syncer.push_directory(
        local_dir=cfg.control_dir,
        remote_folder_id=cfg.control_folder_id,
        zone_name="00_control",
        sanitizer=sanitizer,
        dry_run=args.dry_run,
        force=args.force or args.clean_first,
    )
    _print_push_summary("00_control", rep_ctl, args.dry_run)

    rep_in = syncer.push_directory(
        local_dir=cfg.inbox_dir,
        remote_folder_id=cfg.inbox_folder_id,
        zone_name="01_inbox",
        sanitizer=sanitizer,
        dry_run=args.dry_run,
        force=args.force or args.clean_first,
    )
    _print_push_summary("01_inbox", rep_in, args.dry_run)

    if not args.dry_run and (args.watch or args.watch_daemon):
        watch_args = argparse.Namespace(
            task_id=task.task_id,
            interval=args.interval,
            timeout=args.timeout,
            stable_polls=args.stable_polls,
            require_done=args.require_done,
            out_dir=args.out_dir,
            no_clean=args.no_clean,
            include_local_inbox=args.include_local_inbox,
            force=args.force,
            daemon=args.watch_daemon,
            non_interactive=args.non_interactive,
        )
        return cmd_watch(cfg, watch_args)
    return 0


def cmd_collect(cfg: BridgeConfig, args: argparse.Namespace) -> int:
    """Step 3: Download all available 02_outbox results, then trash all three remote zones."""
    service = build_drive_service(cfg, interactive=not args.non_interactive)
    syncer = DriveBridgeSyncer(service, cfg)

    # Pull first — if any download error raises an exception, remote cleanup will NOT run
    rep = syncer.pull_outbox(
        remote_outbox_id=cfg.outbox_folder_id,
        local_outbox_dir=cfg.outbox_dir,
        dry_run=args.dry_run,
        force=args.force,
    )
    prefix = "[DRY-RUN] " if args.dry_run else ""
    print(f"{prefix}[02_outbox] 拉取/导出={len(rep.downloaded)} 未变更跳过={len(rep.skipped_unchanged)}")
    for item in rep.downloaded:
        print(f"  ↓ {item}")

    # Clean all 3 cloud zones regardless of whether outbox was empty (per confirmed spec)
    clean_res = syncer.clean_all_remote_zones(dry_run=args.dry_run)
    _print_clean_summary(clean_res, args.dry_run)

    if args.include_local_inbox:
        removed = clean_local_inbox(cfg.inbox_dir, dry_run=args.dry_run)
        print(f"{prefix}[LOCAL] 清理本地 01_inbox: {len(removed)} 项")
    return 0


def cmd_status(cfg: BridgeConfig, args: argparse.Namespace) -> int:
    service = build_drive_service(cfg, interactive=not args.non_interactive)
    syncer = DriveBridgeSyncer(service, cfg)
    zones = [
        ("00_control", cfg.control_folder_id),
        ("01_inbox", cfg.inbox_folder_id),
        ("02_outbox", cfg.outbox_folder_id),
    ]
    for name, fid in zones:
        items = syncer.list_folder(fid)
        print(f"=== {name} ({fid}) — {len(items)} 项 ===")
        for item in items:
            print(f"  - {item['name']} | {item.get('modifiedTime', '')} | {item.get('mimeType', '')}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="gemini-bridge",
        description="Gemini_Bridge 零 Token 本地预处理与 Google Drive 三区同步 CLI",
    )
    parser.add_argument("--config", default=None, help="自定义 bridge.yaml 路径")
    parser.add_argument(
        "--non-interactive",
        action="store_true",
        help="非交互模式（CI / cron 专用，无有效 Token 时直接报错不弹窗）",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    p_check = sub.add_parser("check", help="离线校验 TASK.md 与本地安全防泄漏扫描")
    p_check.set_defaults(func=cmd_check)

    p_prep = sub.add_parser("prep", help="零 Token 材料预处理工具集")
    prep_sub = p_prep.add_subparsers(dest="prep_cmd", required=True)

    p_diff = prep_sub.add_parser("git-diff", help="提取 Git 变更摘要写入 01_inbox/RECENT_CHANGES.md")
    p_diff.add_argument("--repo", default=".", help="目标 Git 仓库路径（默认当前目录）")
    p_diff.add_argument("--commits", type=int, default=None, help="包含的最近提交数")
    p_diff.add_argument("--base", default=None, help="可选基线 ref（如 origin/main 或 HEAD~3）")
    p_diff.set_defaults(func=cmd_prep_git_diff)

    p_bundle = prep_sub.add_parser("bundle", help="过滤并合并目录源码/文档至 01_inbox/src_bundles/")
    p_bundle.add_argument("--source", required=True, help="待打包源码或设计文档目录")
    p_bundle.add_argument("--name", default=None, help="输出分包前缀名")
    p_bundle.set_defaults(func=cmd_prep_bundle)

    p_samples = prep_sub.add_parser("load-samples", help="加载 Phase 0 最小验证样本至 01_inbox")
    p_samples.set_defaults(func=cmd_prep_load_samples)

    p_init = sub.add_parser("init", help="首次 OAuth 授权并校验/绑定云端三区目录")
    p_init.add_argument(
        "--create-dedicated",
        action="store_true",
        help="强制以当前 OAuth Client 新建专属 Gemini_Bridge 三区目录并回写 bridge.yaml",
    )
    p_init.set_defaults(func=cmd_init)

    p_push = sub.add_parser("push", help="推送 00_control 与 01_inbox 到云端（Upsert 原地覆盖）")
    p_push.add_argument("--dry-run", action="store_true", help="仅预演不实际写入云端")
    p_push.add_argument("--force", action="store_true", help="忽略本地哈希缓存强制覆盖更新")
    p_push.add_argument("--control-only", action="store_true", help="仅同步 00_control")
    p_push.add_argument("--inbox-only", action="store_true", help="仅同步 01_inbox")
    p_push.set_defaults(func=cmd_push)

    p_pull = sub.add_parser("pull", help="拉取云端 02_outbox 交付物并自动导出为 .md/.csv")
    p_pull.add_argument("--dry-run", action="store_true", help="仅预演不实际下载")
    p_pull.add_argument("--force", action="store_true", help="强制重新导出全部交付物")
    p_pull.set_defaults(func=cmd_pull)

    p_sync = sub.add_parser("sync", help="执行完整双向隔离同步（先 push 上行，再 pull 下行）")
    p_sync.add_argument("--dry-run", action="store_true", help="仅预演")
    p_sync.add_argument("--force", action="store_true", help="强制覆盖")
    p_sync.set_defaults(func=cmd_sync)

    p_clean = sub.add_parser("clean", help="Step 1：将云端三区旧文件移入回收站，保持干净环境")
    p_clean.add_argument("--dry-run", action="store_true", help="仅预演不实际移入回收站")
    p_clean.add_argument("--include-local-inbox", action="store_true", help="同时清空本地 workspace/01_inbox")
    p_clean.set_defaults(func=cmd_clean)

    p_submit = sub.add_parser("submit", help="Step 2：校验安全并上传 TASK.md 与 01_inbox（支持 --clean-first / --watch-daemon）")
    p_submit.add_argument("--clean-first", action="store_true", help="上传前先将云端三区移入回收站")
    p_submit.add_argument("--dry-run", action="store_true", help="仅预演")
    p_submit.add_argument("--force", action="store_true", help="忽略本地哈希缓存强制上传")
    p_submit.add_argument("--watch", action="store_true", help="上传后在前台持续轮询 02_outbox 直到自动回收")
    p_submit.add_argument("--watch-daemon", action="store_true", help="上传后拉起后台 0 Token 轮询进程自动回收并立即返回")
    p_submit.add_argument("--interval", type=int, default=60, help="轮询间隔秒数（默认 60）")
    p_submit.add_argument("--timeout", type=int, default=7200, help="轮询总超时秒数（默认 7200）")
    p_submit.add_argument("--stable-polls", type=int, default=3, help="无 DONE_ 时 OUT_ 稳定兜底轮数（默认 3）")
    p_submit.add_argument("--require-done", action="store_true", help="严格等待 DONE_{task_id} 哨兵")
    p_submit.add_argument("--out-dir", default=None, help="自定义结果落盘目录（默认 workspace/02_outbox）")
    p_submit.add_argument("--no-clean", action="store_true", help="轮询拉回后不清理云端三区")
    p_submit.add_argument("--include-local-inbox", action="store_true", help="自动回收后顺带清空本地 workspace/01_inbox")
    p_submit.set_defaults(func=cmd_submit)

    p_watch = sub.add_parser("watch", help="0 Token 每分钟轮询 02_outbox 的 LOCK_/DONE_ 标记，完成后自动拉回并清场")
    p_watch.add_argument("--task-id", default=None, help="要监听的 task_id（省略时自动读取 workspace/00_control/TASK.md）")
    p_watch.add_argument("--interval", type=int, default=60, help="轮询间隔秒数（默认 60）")
    p_watch.add_argument("--timeout", type=int, default=7200, help="总超时秒数（默认 7200 = 2 小时）")
    p_watch.add_argument("--stable-polls", type=int, default=3, help="无 DONE_ 哨兵时 OUT_ 稳定兜底轮数（默认 3）")
    p_watch.add_argument("--require-done", action="store_true", help="严格等待 DONE_{task_id}，禁用稳定窗口兜底")
    p_watch.add_argument("--out-dir", default=None, help="自定义结果落盘目录（默认 workspace/02_outbox）")
    p_watch.add_argument("--no-clean", action="store_true", help="只拉回结果，不清理云端三区")
    p_watch.add_argument("--include-local-inbox", action="store_true", help="回收后顺带清空本地 workspace/01_inbox")
    p_watch.add_argument("--force", action="store_true", help="强制重新导出全部交付物")
    p_watch.add_argument("--daemon", action="store_true", help="后台守护运行并立即返回 PID 与日志路径")
    p_watch.set_defaults(func=cmd_watch)

    p_collect = sub.add_parser("collect", help="Step 3：拉取 02_outbox 结果到本地，随后清空云端三区（移入回收站）")
    p_collect.add_argument("--dry-run", action="store_true", help="仅预演")
    p_collect.add_argument("--force", action="store_true", help="强制重新导出全部交付物")
    p_collect.add_argument("--include-local-inbox", action="store_true", help="清理云端时顺带清空本地 workspace/01_inbox")
    p_collect.set_defaults(func=cmd_collect)

    p_status = sub.add_parser("status", help="查看云端 Gemini_Bridge 三区文件列表")
    p_status.set_defaults(func=cmd_status)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        cfg = load_config(args.config)
        return int(args.func(cfg, args))
    except (
        TaskValidationError,
        PreprocessSecurityError,
        SyncSecurityError,
        AuthConfigError,
        FileNotFoundError,
        ValueError,
        RuntimeError,
    ) as exc:
        print(f"[ERROR] {exc}", file=sys.stderr)
        return 1
