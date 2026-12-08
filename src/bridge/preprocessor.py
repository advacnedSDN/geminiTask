"""Zero-token local preprocessors: git diff summary & source code bundler."""

from __future__ import annotations

import shutil
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from bridge.sanitizer import Sanitizer, SecretFinding

EXT_TO_LANG: dict[str, str] = {
    ".py": "python",
    ".ts": "typescript",
    ".tsx": "tsx",
    ".js": "javascript",
    ".jsx": "jsx",
    ".go": "go",
    ".rs": "rust",
    ".c": "c",
    ".cc": "cpp",
    ".cpp": "cpp",
    ".h": "c",
    ".hpp": "cpp",
    ".java": "java",
    ".md": "markdown",
    ".yaml": "yaml",
    ".yml": "yaml",
    ".toml": "toml",
    ".json": "json",
    ".sql": "sql",
    ".proto": "protobuf",
    ".sh": "bash",
}


class PreprocessSecurityError(RuntimeError):
    """Raised when sensitive secrets are detected during preprocessing."""

    def __init__(self, findings: list[SecretFinding]) -> None:
        self.findings = findings
        lines = [
            f"  - {f.file_path}:{f.line_no} [{f.rule_name}]"
            for f in findings
        ]
        super().__init__(
            "预处理阶段检测到疑似敏感凭据，已阻断写入 01_inbox：\n" + "\n".join(lines)
        )


def _run_git(repo_path: Path, args: list[str]) -> str:
    proc = subprocess.run(
        ["git", "-C", str(repo_path), *args],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"git {' '.join(args)} 失败: {proc.stderr.strip()}")
    return proc.stdout


def generate_git_diff_summary(
    repo_path: Path,
    output_file: Path,
    sanitizer: Sanitizer,
    commit_count: int = 10,
    base_ref: str | None = None,
    max_diff_chars: int = 120_000,
) -> Path:
    """Extract git log + diff into 01_inbox/RECENT_CHANGES.md (0 token)."""
    repo = repo_path.resolve()
    if not (repo / ".git").exists():
        # Also support bare/worktree repos via git rev-parse
        _run_git(repo, ["rev-parse", "--is-inside-work-tree"])

    branch = _run_git(repo, ["rev-parse", "--abbrev-ref", "HEAD"]).strip()
    head_sha = _run_git(repo, ["rev-parse", "--short", "HEAD"]).strip()
    log_out = _run_git(
        repo,
        [
            "log",
            f"-n{commit_count}",
            "--pretty=format:- `%h` (%ad) %an: %s",
            "--date=short",
        ],
    ).strip()

    if base_ref:
        diff_range = f"{base_ref}...HEAD"
        diff_stat = _run_git(repo, ["diff", "--stat", diff_range]).strip()
        diff_body = _run_git(repo, ["diff", diff_range])
    else:
        # Compare working tree + staged changes first; fallback to HEAD~1..HEAD
        working_diff = _run_git(repo, ["diff", "HEAD"])
        if working_diff.strip():
            diff_range = "Working Tree vs HEAD"
            diff_stat = _run_git(repo, ["diff", "--stat", "HEAD"]).strip()
            diff_body = working_diff
        else:
            parent_check = subprocess.run(
                ["git", "-C", str(repo), "rev-parse", "--verify", "HEAD~1"],
                capture_output=True,
                text=True,
                check=False,
            )
            if parent_check.returncode == 0:
                diff_range = "HEAD~1..HEAD"
                diff_stat = _run_git(repo, ["diff", "--stat", "HEAD~1..HEAD"]).strip()
                diff_body = _run_git(repo, ["diff", "HEAD~1..HEAD"])
            else:
                diff_range = "Initial Commit (HEAD)"
                diff_stat = _run_git(repo, ["show", "--stat", "--format=", "HEAD"]).strip()
                diff_body = _run_git(repo, ["show", "--format=", "HEAD"])

    truncated = False
    if len(diff_body) > max_diff_chars:
        diff_body = diff_body[:max_diff_chars]
        truncated = True

    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    parts = [
        "# RECENT_CHANGES.md — Git 变更摘要",
        "",
        f"- 仓库路径：`{repo.name}`",
        f"- 当前分支：`{branch}` (`{head_sha}`)",
        f"- Diff 对比范围：`{diff_range}`",
        f"- 生成时间：{generated_at}",
        "",
        f"## 最近 {commit_count} 条提交记录",
        "",
        log_out or "（无提交记录）",
        "",
        "## 变更文件统计（diff --stat）",
        "",
        "```text",
        diff_stat or "（无文件变更）",
        "```",
        "",
        "## 详细 Diff",
        "",
        "```diff",
        diff_body.rstrip(),
        "```",
    ]
    if truncated:
        parts.extend(
            [
                "",
                f"> [提示] Diff 超过字符上限 ({max_diff_chars}) 已截断，请按需指定更细粒度的 `--base` 范围或改用源码分模块打包。",
            ]
        )

    output_file.parent.mkdir(parents=True, exist_ok=True)
    tmp_file = output_file.with_suffix(".md.tmp")
    tmp_file.write_text("\n".join(parts) + "\n", encoding="utf-8")

    findings = sanitizer.scan_file_for_secrets(tmp_file)
    if findings:
        tmp_file.unlink(missing_ok=True)
        raise PreprocessSecurityError(findings)

    tmp_file.replace(output_file)
    return output_file


def bundle_source_directory(
    source_dir: Path,
    output_dir: Path,
    bundle_name: str,
    sanitizer: Sanitizer,
    allowed_extensions: list[str] | None = None,
    max_bundle_chars: int = 180_000,
) -> tuple[list[Path], int, int]:
    """Merge fragmented source/design files into context-friendly Markdown bundles.

    Returns (written_bundle_paths, included_file_count, skipped_file_count).
    """
    src = source_dir.resolve()
    if not src.is_dir():
        raise FileNotFoundError(f"源目录不存在: {src}")

    ext_set = {e.lower() for e in (allowed_extensions or list(EXT_TO_LANG.keys()))}
    safe_files, skipped = sanitizer.collect_safe_files(src)

    selected: list[Path] = []
    skipped_count = len(skipped)
    for f in safe_files:
        if f.suffix.lower() not in ext_set:
            skipped_count += 1
            continue
        selected.append(f)

    # Audit secrets BEFORE writing anything into 01_inbox
    findings = sanitizer.audit_files(selected)
    if findings:
        raise PreprocessSecurityError(findings)

    output_dir.mkdir(parents=True, exist_ok=True)
    generated_at = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")

    bundles: list[list[str]] = []
    current_chunks: list[str] = []
    current_len = 0

    for f in selected:
        rel = f.relative_to(src).as_posix()
        try:
            text = f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            skipped_count += 1
            continue

        lang = EXT_TO_LANG.get(f.suffix.lower(), "")
        section = f"## File: `{rel}`\n\n```{lang}\n{text.rstrip()}\n```\n\n"
        if current_chunks and current_len + len(section) > max_bundle_chars:
            bundles.append(current_chunks)
            current_chunks = []
            current_len = 0

        current_chunks.append(section)
        current_len += len(section)

    if current_chunks:
        bundles.append(current_chunks)

    written: list[Path] = []
    safe_name = "".join(c if c.isalnum() or c in ("-", "_") else "_" for c in bundle_name)
    total_parts = len(bundles)
    for idx, chunks in enumerate(bundles, start=1):
        suffix = f"_part{idx:02d}" if total_parts > 1 else ""
        out_path = output_dir / f"{safe_name}{suffix}.md"
        header = (
            f"# Source Bundle: {bundle_name} ({idx}/{total_parts})\n\n"
            f"- 源目录：`{src.name}`\n"
            f"- 生成时间：{generated_at}\n"
            f"- 本包包含文件数：{len(chunks)}\n\n---\n\n"
        )
        out_path.write_text(header + "".join(chunks), encoding="utf-8")
        written.append(out_path)

    return written, len(selected), skipped_count


def load_samples_to_inbox(samples_dir: Path, inbox_dir: Path) -> list[Path]:
    """Copy Phase 0 verification samples into workspace/01_inbox."""
    if not samples_dir.is_dir():
        raise FileNotFoundError(f"未找到样本目录: {samples_dir}")
    inbox_dir.mkdir(parents=True, exist_ok=True)
    copied: list[Path] = []
    for item in sorted(samples_dir.iterdir()):
        if item.is_file() and not item.name.startswith("."):
            dest = inbox_dir / item.name
            shutil.copy2(item, dest)
            copied.append(dest)
    return copied
