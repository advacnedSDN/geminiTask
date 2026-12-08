"""Parser and validator for 00_control/TASK.md (supports both minimal and full YAML modes)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

VALID_STATUSES = {"PAUSED", "ACTIVE_ONCE", "ACTIVE_RECURRING"}
VALID_SCAN_MODES = {"auto", "incremental", "full", "specific", "none"}
TASK_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{1,63}$")
PLAIN_KV_PATTERN = re.compile(r"^(task_id|status|scan_mode)\s*:\s*(.+)$")


@dataclass
class TaskConfig:
    task_id: str
    status: str
    scan_mode: str
    lookback_days: int
    target_files: list[str]
    exclude_keywords: list[str]
    outputs: dict[str, Any]
    skill_ref: str
    body: str


class TaskValidationError(ValueError):
    """Raised when TASK.md fails schema or safety validation."""


def _parse_plain_header(raw_text: str) -> tuple[dict[str, Any], str]:
    """Support minimal header format:
    task_id: T20261208_SVG_01
    status: ACTIVE_ONCE

    <free-form prompt body>
    """
    lines = raw_text.splitlines()
    meta: dict[str, Any] = {}
    idx = 0
    while idx < len(lines):
        stripped = lines[idx].strip()
        if not stripped:
            idx += 1
            if meta:
                break
            continue
        m = PLAIN_KV_PATTERN.match(stripped)
        if m:
            key, val = m.group(1), m.group(2).strip().strip('"').strip("'")
            meta[key] = val
            idx += 1
        else:
            break
    body = "\n".join(lines[idx:])
    return meta, body


def parse_task_file(task_path: Path) -> TaskConfig:
    if not task_path.is_file():
        raise TaskValidationError(f"未找到控制文件: {task_path}")

    raw_text = task_path.read_text(encoding="utf-8")
    if raw_text.startswith("---"):
        parts = raw_text.split("---", 2)
        if len(parts) < 3:
            raise TaskValidationError("TASK.md YAML Frontmatter 缺少闭合分隔线 `---`。")
        _, yaml_block, body = parts
        try:
            meta: Any = yaml.safe_load(yaml_block)
        except yaml.YAMLError as exc:
            raise TaskValidationError(f"TASK.md YAML 解析失败: {exc}") from exc
        if not isinstance(meta, dict):
            raise TaskValidationError("TASK.md Frontmatter 必须是键值对映射。")
    else:
        meta, body = _parse_plain_header(raw_text)
        if not meta:
            raise TaskValidationError(
                "TASK.md 顶部需包含 `task_id` 与 `status`（支持 YAML `---` 或直接写 `task_id: ...` / `status: ...`）。"
            )

    errors: list[str] = []

    task_id = str(meta.get("task_id", "")).strip()
    if not TASK_ID_PATTERN.match(task_id):
        errors.append("`task_id` 必须为 2~64 位字母/数字/下划线/连字符组合（如 T20261208_SVG_01）。")

    status = str(meta.get("status", "ACTIVE_ONCE")).strip()
    if status not in VALID_STATUSES:
        errors.append(f"`status` 必须为 {sorted(VALID_STATUSES)} 之一，当前值: {status!r}")

    # Optional fields — default gracefully so minimal free-form prompts work out of the box
    scan_mode = str(meta.get("scan_mode", "auto")).strip()
    if scan_mode not in VALID_SCAN_MODES:
        errors.append(f"`scan_mode` 必须为 {sorted(VALID_SCAN_MODES)} 之一，当前值: {scan_mode!r}")

    lookback_days = meta.get("lookback_days", 3)
    if not isinstance(lookback_days, int) or lookback_days <= 0:
        errors.append("`lookback_days` 必须为正整数。")

    target_files = meta.get("target_files") or []
    if not isinstance(target_files, list) or not all(isinstance(x, str) for x in target_files):
        errors.append("`target_files` 必须为字符串列表。")
    elif scan_mode == "specific" and len(target_files) == 0:
        errors.append("当 `scan_mode` 为 `specific` 时，`target_files` 不能为空。")

    exclude_keywords = meta.get("exclude_keywords") or []
    if not isinstance(exclude_keywords, list) or not all(isinstance(x, str) for x in exclude_keywords):
        errors.append("`exclude_keywords` 必须为字符串列表。")

    outputs_raw = meta.get("outputs")
    if outputs_raw is None:
        outputs: dict[str, Any] = {
            "google_doc": True,
            "google_sheet": False,
            "raw_files": [],
            "doc_suffix": "",
            "sheet_suffix": "",
        }
    elif not isinstance(outputs_raw, dict):
        errors.append("`outputs` 必须为字典，包含 `google_doc`、`google_sheet` 或 `raw_files` 配置。")
        outputs = {}
    else:
        raw_files = outputs_raw.get("raw_files") or []
        if not isinstance(raw_files, list) or not all(isinstance(x, str) for x in raw_files):
            errors.append("`outputs.raw_files` 必须为文件名字符串列表（如 `[\"animation.svg\"]`）。")
            raw_files = []
        outputs = {
            "google_doc": bool(outputs_raw.get("google_doc", False)),
            "google_sheet": bool(outputs_raw.get("google_sheet", False)),
            "raw_files": raw_files,
            "doc_suffix": str(outputs_raw.get("doc_suffix", "") or "").strip(),
            "sheet_suffix": str(outputs_raw.get("sheet_suffix", "") or "").strip(),
        }
        has_any_output = outputs["google_doc"] or outputs["google_sheet"] or len(raw_files) > 0
        if status != "PAUSED" and not has_any_output:
            errors.append(
                "非 PAUSED 状态下，`outputs.google_doc`、`outputs.google_sheet` 或 `outputs.raw_files` 至少启用一项。"
            )

    skill_ref = str(meta.get("skill_ref", "") or "").strip()

    body_clean = body.strip()
    if not body_clean:
        errors.append("TASK.md 正文任务指令不能为空。")

    if errors:
        raise TaskValidationError("TASK.md 校验未通过:\n- " + "\n- ".join(errors))

    return TaskConfig(
        task_id=task_id,
        status=status,
        scan_mode=scan_mode,
        lookback_days=lookback_days,
        target_files=target_files,
        exclude_keywords=exclude_keywords,
        outputs=outputs,
        skill_ref=skill_ref,
        body=body_clean,
    )
