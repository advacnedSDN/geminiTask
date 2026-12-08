#!/usr/bin/env python3
"""Zero-token cross-repo staging helper for the gemini-bridge Skill.

Extracts recent Git commit diffs and complete module source bundles directly via
`git show` / `git ls-tree` (never mutating the target repo's working tree), writes
Markdown bundles into Gemini_Bridge's `workspace/01_inbox/`, and runs the mandatory
Sanitizer secret audit before exiting.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

BRIDGE_ROOT = Path("/home/administrator/project/geminiTask")
sys.path.insert(0, str(BRIDGE_ROOT / "src"))

from bridge.config import load_config  # noqa: E402
from bridge.sanitizer import Sanitizer  # noqa: E402

EXT_LANG = {
    ".c": "c",
    ".h": "cpp",
    ".hpp": "cpp",
    ".cpp": "cpp",
    ".cc": "cpp",
    ".py": "python",
    ".go": "go",
    ".rs": "rust",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "jsx",
    ".java": "java",
    ".sh": "bash",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".json": "json",
    ".sql": "sql",
    ".proto": "protobuf",
    ".md": "markdown",
    ".html": "html",
    ".svg": "xml",
}


def run_git(repo: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} failed: {proc.stderr.strip()}")
    return proc.stdout


def lang_for(path_str: str) -> str:
    p = Path(path_str)
    if p.name == "CMakeLists.txt":
        return "cmake"
    return EXT_LANG.get(p.suffix.lower(), "")


def clean_inbox(inbox: Path) -> None:
    inbox.mkdir(parents=True, exist_ok=True)
    for item in inbox.iterdir():
        if item.name == ".gitkeep":
            continue
        if item.is_dir():
            shutil.rmtree(item)
        else:
            item.unlink()


def write_bundle(
    repo: Path,
    ref: str,
    out_file: Path,
    title: str,
    file_paths: list[str],
    sanitizer: Sanitizer,
) -> tuple[int, int]:
    kept: list[str] = []
    skipped = 0
    for fp in file_paths:
        if sanitizer.is_ignored(Path(fp)):
            skipped += 1
            continue
        kept.append(fp)

    parts = [
        f"# {title}",
        "",
        f"- 仓库：`{repo.name}` @ `{ref}`",
        f"- 收录文件数：{len(kept)}（跳过：{skipped}）",
        "",
        "## 文件目录",
        "",
        *[f"- `{fp}`" for fp in kept],
        "",
        "---",
        "",
    ]

    for fp in kept:
        content = run_git(repo, "show", f"{ref}:{fp}")
        lines = content.splitlines()
        lang = lang_for(fp)
        parts.extend(
            [
                f"## File: `{fp}` ({len(lines)} lines)",
                "",
                f"```{lang}",
                content.rstrip(),
                "```",
                "",
            ]
        )

    out_file.write_text("\n".join(parts), encoding="utf-8")
    return len(kept), skipped


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Stage Git commit diffs and module source bundles into Gemini_Bridge 01_inbox (0 token)."
    )
    parser.add_argument("--repo", default=".", help="Target Git repository path (default: cwd)")
    parser.add_argument("--ref", default="HEAD", help="Branch, tag, or commit SHA (default: HEAD)")
    parser.add_argument("--commits", type=int, default=1, help="Number of latest commits to diff (default: 1)")
    parser.add_argument(
        "--bundle-dirs",
        nargs="*",
        default=[],
        help="Repository-relative directories to pack into module Markdown bundles",
    )
    parser.add_argument(
        "--extra-files",
        nargs="*",
        default=[],
        help="Extra repository-relative files (e.g., unit tests) to pack into an extra bundle",
    )
    parser.add_argument(
        "--out-inbox",
        default=str(BRIDGE_ROOT / "workspace" / "01_inbox"),
        help="Target 01_inbox directory",
    )
    parser.add_argument(
        "--keep-existing",
        action="store_true",
        help="Do not clean existing files in 01_inbox before staging",
    )
    args = parser.parse_args(argv)

    repo = Path(args.repo).resolve()
    inbox = Path(args.out_inbox).resolve()
    cfg = load_config(BRIDGE_ROOT / "config" / "bridge.yaml")
    sanitizer = Sanitizer.from_ignore_file(
        cfg.ignore_file,
        blocked_filenames=cfg.blocked_filenames,
        max_file_size_bytes=cfg.max_file_size_bytes,
        scan_secrets=cfg.scan_secrets_before_upload,
    )

    if not args.keep_existing:
        clean_inbox(inbox)
    else:
        inbox.mkdir(parents=True, exist_ok=True)

    shas = run_git(repo, "rev-list", "--reverse", f"-n{args.commits}", args.ref).splitlines()
    if not shas:
        raise RuntimeError(f"未找到提交记录: repo={repo}, ref={args.ref}")

    first_parent_check = subprocess.run(
        ["git", "-C", str(repo), "rev-parse", "--verify", f"{shas[0]}~1"],
        capture_output=True,
        text=True,
        check=False,
    )
    if first_parent_check.returncode == 0:
        stat_range = f"{shas[0]}~1..{shas[-1]}"
        overview = run_git(repo, "log", "--stat", "--reverse", stat_range)
    else:
        overview = run_git(repo, "log", "--stat", "--reverse", f"-n{args.commits}", args.ref)

    diff_parts = [
        f"# `{repo.name}` (`{args.ref}`) 最近 {len(shas)} 次提交 Diff 汇总",
        "",
        "## 总览统计（按提交时间正序）",
        "",
        "```text",
        overview.strip(),
        "```",
        "",
    ]
    for idx, sha in enumerate(shas, start=1):
        subj = run_git(repo, "show", "-s", "--format=%s", sha).strip()
        full_diff = run_git(repo, "show", "--format=fuller", sha)
        diff_parts.extend(
            [
                f"## Commit {idx}：`{sha[:8]}` — {subj}",
                "",
                "```diff",
                full_diff.rstrip(),
                "```",
                "",
            ]
        )

    diff_name = f"00_COMMITS_{len(shas)}X_DIFF.md"
    (inbox / diff_name).write_text("\n".join(diff_parts), encoding="utf-8")

    seq = 1
    for rel_dir in args.bundle_dirs:
        norm = rel_dir.strip("/")
        files = sorted(
            line for line in run_git(repo, "ls-tree", "-r", "--name-only", args.ref, norm).splitlines() if line.strip()
        )
        safe_slug = norm.replace("/", "_")
        out_name = f"{seq:02d}_SRC_{safe_slug}.md"
        write_bundle(repo, args.ref, inbox / out_name, f"Module Source Bundle: `{norm}/`", files, sanitizer)
        seq += 1

    if args.extra_files:
        out_name = f"{seq:02d}_EXTRA_FILES.md"
        write_bundle(repo, args.ref, inbox / out_name, "Extra Context & Test Files Bundle", list(args.extra_files), sanitizer)

    staged, skipped = sanitizer.collect_safe_files(inbox)
    findings = sanitizer.audit_files(staged)
    if findings:
        print("[FAIL] 打包产物中检测到疑似敏感凭据，已终止！", file=sys.stderr)
        for f in findings:
            print(f"  - {f.file_path}:{f.line_no} [{f.rule_name}]", file=sys.stderr)
        return 2

    total_bytes = sum(p.stat().st_size for p in staged)
    print(f"[OK] 已离线安全打包 {len(staged)} 个文件到 {inbox}（共 {total_bytes} bytes，跳过 {len(skipped)}）：")
    for p in staged:
        print(f"  - {p.name} ({p.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
