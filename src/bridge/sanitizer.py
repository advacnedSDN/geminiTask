"""Security filtering and secret leak prevention before any cloud upload."""

from __future__ import annotations

import fnmatch
import re
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class SecretFinding:
    file_path: Path
    line_no: int
    rule_name: str


SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Private Key Header", re.compile(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----")),
    ("GitHub Classic PAT", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("GitHub Fine-Grained PAT", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b")),
    ("AWS Access Key ID", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b")),
    ("Google API Key", re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b")),
    ("Google OAuth Refresh Token", re.compile(r"\b1//[0-9A-Za-z\-_]{30,}\b")),
    (
        "Hardcoded Secret Assignment",
        re.compile(
            r"(?i)\b(?:api[_-]?key|secret[_-]?key|access[_-]?token|refresh[_-]?token|password|passwd|github[_-]?token)\s*[:=]\s*['\"][^'\"\s]{12,}['\"]"
        ),
    ),
    ("Bearer Token Literal", re.compile(r"\bBearer\s+[A-Za-z0-9\-._~+/]{24,}={0,2}\b")),
)


class Sanitizer:
    """Enforces path blacklist (.bridgeignore), size limits, and secret scanning."""

    def __init__(
        self,
        ignore_patterns: list[str],
        blocked_filenames: list[str] | None = None,
        max_file_size_bytes: int = 15 * 1024 * 1024,
        scan_secrets: bool = True,
    ) -> None:
        self.dir_patterns: list[str] = []
        self.file_patterns: list[str] = []
        for raw in ignore_patterns:
            pat = raw.strip()
            if not pat or pat.startswith("#"):
                continue
            if pat.endswith("/"):
                self.dir_patterns.append(pat.rstrip("/"))
            else:
                self.file_patterns.append(pat)
        self.blocked_filenames = {name.lower() for name in (blocked_filenames or [])}
        self.max_file_size_bytes = max_file_size_bytes
        self.scan_secrets = scan_secrets

    @classmethod
    def from_ignore_file(
        cls,
        ignore_file: Path,
        blocked_filenames: list[str] | None = None,
        max_file_size_bytes: int = 15 * 1024 * 1024,
        scan_secrets: bool = True,
    ) -> "Sanitizer":
        patterns: list[str] = []
        if ignore_file.is_file():
            patterns = ignore_file.read_text(encoding="utf-8").splitlines()
        return cls(
            ignore_patterns=patterns,
            blocked_filenames=blocked_filenames,
            max_file_size_bytes=max_file_size_bytes,
            scan_secrets=scan_secrets,
        )

    def is_ignored(self, rel_path: Path) -> bool:
        """Check whether a relative path violates blacklist rules."""
        parts = rel_path.parts
        name = rel_path.name
        name_lower = name.lower()

        # Always skip .gitkeep placeholders
        if name == ".gitkeep":
            return True

        # Hard-coded non-negotiable security guardrails
        if ".git" in parts:
            return True
        if name_lower in self.blocked_filenames or name_lower == ".env" or name_lower.startswith(".env."):
            return True

        # Directory patterns
        for part in parts[:-1]:
            for pat in self.dir_patterns:
                if fnmatch.fnmatch(part, pat) or fnmatch.fnmatch(part.lower(), pat.lower()):
                    return True

        # File patterns against filename and posix relative path
        rel_posix = rel_path.as_posix()
        for pat in self.file_patterns:
            if (
                fnmatch.fnmatch(name, pat)
                or fnmatch.fnmatch(name_lower, pat.lower())
                or fnmatch.fnmatch(rel_posix, pat)
            ):
                return True

        return False

    def check_size(self, file_path: Path) -> bool:
        return file_path.stat().st_size <= self.max_file_size_bytes

    def scan_file_for_secrets(self, file_path: Path) -> list[SecretFinding]:
        """Scan a text file for sensitive credential patterns without logging values."""
        if not self.scan_secrets or not file_path.is_file():
            return []
        try:
            content = file_path.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            return []

        findings: list[SecretFinding] = []
        for idx, line in enumerate(content.splitlines(), start=1):
            for rule_name, pattern in SECRET_PATTERNS:
                if pattern.search(line):
                    findings.append(SecretFinding(file_path=file_path, line_no=idx, rule_name=rule_name))
        return findings

    def collect_safe_files(self, base_dir: Path) -> tuple[list[Path], list[tuple[Path, str]]]:
        """Return (uploadable_files, skipped_with_reason) under base_dir."""
        safe: list[Path] = []
        skipped: list[tuple[Path, str]] = []
        if not base_dir.exists():
            return safe, skipped

        for path in sorted(base_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(base_dir)
            if self.is_ignored(rel):
                if path.name != ".gitkeep":
                    skipped.append((path, "命中安全黑名单/忽略规则"))
                continue
            if not self.check_size(path):
                skipped.append((path, f"超过单文件大小上限 ({self.max_file_size_bytes // (1024 * 1024)}MB)"))
                continue
            safe.append(path)
        return safe, skipped

    def audit_files(self, files: list[Path]) -> list[SecretFinding]:
        findings: list[SecretFinding] = []
        for f in files:
            findings.extend(self.scan_file_for_secrets(f))
        return findings
