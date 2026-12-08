"""Google Drive API v3 Upsert uploader and Outbox exporter (0 token)."""

from __future__ import annotations

import hashlib
import io
import json
import mimetypes
import re
import shutil
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

from bridge.config import BridgeConfig
from bridge.sanitizer import Sanitizer, SecretFinding

FOLDER_MIME = "application/vnd.google-apps.folder"


class SyncSecurityError(RuntimeError):
    """Raised when secret audit fails before upload."""

    def __init__(self, findings: list[SecretFinding]) -> None:
        self.findings = findings
        details = "\n".join(f"  - {f.file_path}:{f.line_no} [{f.rule_name}]" for f in findings)
        super().__init__(f"上传前安全扫描发现疑似敏感凭据，已阻断全部上传：\n{details}")


@dataclass
class SyncReport:
    created: list[str] = field(default_factory=list)
    updated: list[str] = field(default_factory=list)
    skipped_unchanged: list[str] = field(default_factory=list)
    skipped_filtered: list[tuple[str, str]] = field(default_factory=list)
    downloaded: list[str] = field(default_factory=list)
    trashed: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class TaskOutboxSnapshot:
    task_id: str
    state: str  # "PENDING" | "RUNNING" | "DONE"
    lock_files: list[str]
    done_files: list[str]
    out_files: list[dict[str, Any]]
    fingerprint: tuple[tuple[str, str, str, str], ...]


@dataclass
class WatchResult:
    status: str  # "COLLECTED" | "TIMEOUT" | "NETWORK_ERROR"
    reason: str
    polls: int
    pull_report: SyncReport | None = None
    clean_results: dict[str, SyncReport] | None = None
    local_inbox_removed: list[str] = field(default_factory=list)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def safe_local_filename(name: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\x00-\x1f]+', "_", name).strip().strip(".")
    return cleaned or "unnamed_file"


def _escape_query(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


class SyncState:
    """Tracks local file hashes and remote export timestamps in .bridge_state.json."""

    def __init__(self, state_file: Path) -> None:
        self.state_file = state_file
        self.data: dict[str, dict[str, Any]] = {"uploaded": {}, "downloaded": {}}
        if state_file.is_file():
            try:
                loaded = json.loads(state_file.read_text(encoding="utf-8"))
                if isinstance(loaded, dict):
                    self.data["uploaded"] = dict(loaded.get("uploaded", {}))
                    self.data["downloaded"] = dict(loaded.get("downloaded", {}))
            except (OSError, json.JSONDecodeError):
                pass

    def save(self) -> None:
        self.state_file.parent.mkdir(parents=True, exist_ok=True)
        self.state_file.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )


class DriveBridgeSyncer:
    """Zero-token Drive syncer with in-place Upsert and Workspace-to-Markdown/CSV export."""

    def __init__(self, service: Any, cfg: BridgeConfig) -> None:
        self.service = service
        self.cfg = cfg
        self.state = SyncState(cfg.state_file)

    def _find_child(self, parent_id: str, name: str, mime_type: str | None = None) -> dict[str, Any] | None:
        clauses = [
            f"name = '{_escape_query(name)}'",
            f"'{_escape_query(parent_id)}' in parents",
            "trashed = false",
        ]
        if mime_type:
            clauses.append(f"mimeType = '{_escape_query(mime_type)}'")
        resp = (
            self.service.files()
            .list(
                q=" and ".join(clauses),
                spaces="drive",
                fields="files(id, name, mimeType, modifiedTime)",
                pageSize=5,
            )
            .execute()
        )
        files = resp.get("files", [])
        return files[0] if files else None

    def _folder_accessible(self, folder_id: str) -> bool:
        if not folder_id:
            return False
        try:
            meta = self.service.files().get(fileId=folder_id, fields="id, trashed, mimeType").execute()
            return meta.get("mimeType") == FOLDER_MIME and not meta.get("trashed", False)
        except Exception:
            return False

    def _create_folder(self, name: str, parent_id: str = "root") -> str:
        body = {
            "name": name,
            "mimeType": FOLDER_MIME,
            "parents": [parent_id],
        }
        created = self.service.files().create(body=body, fields="id").execute()
        return str(created["id"])

    def _ensure_child_folder(self, parent_id: str, name: str) -> str:
        existing = self._find_child(parent_id, name, mime_type=FOLDER_MIME)
        if existing:
            return str(existing["id"])
        return self._create_folder(name=name, parent_id=parent_id)

    def ensure_bridge_folders(self, create_dedicated: bool = False) -> dict[str, str]:
        """Verify or initialize My Drive/Gemini_Bridge/{00_control,01_inbox,02_outbox}."""
        if (
            not create_dedicated
            and self._folder_accessible(self.cfg.drive_root_id)
            and self._folder_accessible(self.cfg.control_folder_id)
            and self._folder_accessible(self.cfg.inbox_folder_id)
            and self._folder_accessible(self.cfg.outbox_folder_id)
        ):
            return {
                "root": self.cfg.drive_root_id,
                "control": self.cfg.control_folder_id,
                "inbox": self.cfg.inbox_folder_id,
                "outbox": self.cfg.outbox_folder_id,
            }

        root_id = self._ensure_child_folder("root", self.cfg.drive_root_name)
        control_id = self._ensure_child_folder(root_id, "00_control")
        inbox_id = self._ensure_child_folder(root_id, "01_inbox")
        outbox_id = self._ensure_child_folder(root_id, "02_outbox")
        self.cfg.save_folder_ids(root_id, control_id, inbox_id, outbox_id)
        return {
            "root": root_id,
            "control": control_id,
            "inbox": inbox_id,
            "outbox": outbox_id,
        }

    def list_folder(self, folder_id: str) -> list[dict[str, Any]]:
        results: list[dict[str, Any]] = []
        page_token: str | None = None
        while True:
            resp = (
                self.service.files()
                .list(
                    q=f"'{_escape_query(folder_id)}' in parents and trashed = false",
                    spaces="drive",
                    fields="nextPageToken, files(id, name, mimeType, modifiedTime, size)",
                    orderBy="modifiedTime desc",
                    pageSize=100,
                    pageToken=page_token,
                )
                .execute()
            )
            results.extend(resp.get("files", []))
            page_token = resp.get("nextPageToken")
            if not page_token:
                break
        return results

    def _build_media_upload(self, file_path: Path) -> Any:
        from googleapiclient.http import MediaFileUpload

        mime_type, _ = mimetypes.guess_type(str(file_path))
        return MediaFileUpload(
            str(file_path),
            mimetype=mime_type or "application/octet-stream",
            resumable=file_path.stat().st_size > 2 * 1024 * 1024,
        )

    def push_directory(
        self,
        local_dir: Path,
        remote_folder_id: str,
        zone_name: str,
        sanitizer: Sanitizer,
        dry_run: bool = False,
        force: bool = False,
    ) -> SyncReport:
        """Upsert safe local files to Drive (files.update in-place to preserve timestamps)."""
        report = SyncReport()
        safe_files, skipped = sanitizer.collect_safe_files(local_dir)
        for skipped_path, reason in skipped:
            report.skipped_filtered.append((str(skipped_path.relative_to(local_dir)), reason))

        # Hard security gate before any API write
        findings = sanitizer.audit_files(safe_files)
        if findings:
            raise SyncSecurityError(findings)

        folder_cache: dict[tuple[str, ...], str] = {(): remote_folder_id}

        for local_file in safe_files:
            rel = local_file.relative_to(local_dir)
            state_key = f"{zone_name}/{rel.as_posix()}"
            digest = sha256_file(local_file)

            # Resolve parent subfolder chain
            parent_parts = rel.parts[:-1]
            parent_id = remote_folder_id
            if parent_parts:
                accum: list[str] = []
                for part in parent_parts:
                    accum.append(part)
                    key = tuple(accum)
                    if key not in folder_cache:
                        if dry_run:
                            existing_dir = self._find_child(parent_id, part, mime_type=FOLDER_MIME)
                            folder_cache[key] = existing_dir["id"] if existing_dir else f"<NEW_DIR:{part}>"
                        else:
                            folder_cache[key] = self._ensure_child_folder(parent_id, part)
                    parent_id = folder_cache[key]

            prev = self.state.data["uploaded"].get(state_key)
            existing = None if parent_id.startswith("<NEW_DIR:") else self._find_child(parent_id, local_file.name)

            if not force and prev and existing and prev.get("sha256") == digest and prev.get("file_id") == existing["id"]:
                report.skipped_unchanged.append(state_key)
                continue

            if existing:
                if not dry_run:
                    media = self._build_media_upload(local_file)
                    updated = (
                        self.service.files()
                        .update(fileId=existing["id"], media_body=media, fields="id, modifiedTime")
                        .execute()
                    )
                    self.state.data["uploaded"][state_key] = {
                        "file_id": updated["id"],
                        "sha256": digest,
                        "modified_time": updated.get("modifiedTime"),
                    }
                report.updated.append(state_key)
            else:
                if not dry_run:
                    media = self._build_media_upload(local_file)
                    created = (
                        self.service.files()
                        .create(
                            body={"name": local_file.name, "parents": [parent_id]},
                            media_body=media,
                            fields="id, modifiedTime",
                        )
                        .execute()
                    )
                    self.state.data["uploaded"][state_key] = {
                        "file_id": created["id"],
                        "sha256": digest,
                        "modified_time": created.get("modifiedTime"),
                    }
                report.created.append(state_key)

        if not dry_run:
            self.state.save()
        return report

    def _download_request_to_file(self, request: Any, dest: Path) -> None:
        from googleapiclient.http import MediaIoBaseDownload

        dest.parent.mkdir(parents=True, exist_ok=True)
        buf = io.BytesIO()
        downloader = MediaIoBaseDownload(buf, request)
        done = False
        while not done:
            _, done = downloader.next_chunk()
        dest.write_bytes(buf.getvalue())

    def pull_outbox(
        self,
        remote_outbox_id: str,
        local_outbox_dir: Path,
        dry_run: bool = False,
        force: bool = False,
    ) -> SyncReport:
        """Download 02_outbox deliverables; export Google Docs/Sheets to .md/.csv."""
        report = SyncReport()
        local_outbox_dir.mkdir(parents=True, exist_ok=True)
        export_map = self.cfg.export_formats

        def _walk(folder_id: str, target_dir: Path) -> None:
            for item in self.list_folder(folder_id):
                file_id = str(item["id"])
                name = str(item["name"])
                mime = str(item.get("mimeType", ""))
                mod_time = str(item.get("modifiedTime", ""))

                if mime == FOLDER_MIME:
                    _walk(file_id, target_dir / safe_local_filename(name))
                    continue

                # Skip transient in-progress claim locks & completion sentinels
                # (they are cleaned up together on collect/clean)
                if name.startswith("LOCK_") or name.startswith("DONE_"):
                    continue

                export_rule = export_map.get(mime)
                safe_name = safe_local_filename(name)
                if export_rule:
                    ext = export_rule["extension"]
                    filename = safe_name if safe_name.lower().endswith(ext) else f"{safe_name}{ext}"
                else:
                    filename = safe_name

                dest = target_dir / filename
                prev = self.state.data["downloaded"].get(file_id)
                if not force and prev and prev.get("modified_time") == mod_time and dest.is_file():
                    report.skipped_unchanged.append(str(dest.relative_to(local_outbox_dir)))
                    continue

                if not dry_run:
                    if export_rule:
                        req = self.service.files().export_media(
                            fileId=file_id,
                            mimeType=export_rule["mime_type"],
                        )
                    else:
                        req = self.service.files().get_media(fileId=file_id)
                    self._download_request_to_file(req, dest)
                    self.state.data["downloaded"][file_id] = {
                        "name": name,
                        "modified_time": mod_time,
                        "local_path": str(dest.relative_to(local_outbox_dir)),
                    }
                report.downloaded.append(str(dest.relative_to(local_outbox_dir)))

        _walk(remote_outbox_id, local_outbox_dir)
        if not dry_run:
            self.state.save()
        return report

    def trash_folder_contents(
        self,
        folder_id: str,
        zone_name: str,
        dry_run: bool = False,
    ) -> SyncReport:
        """Move all direct items in a remote Drive zone to Google Drive Trash (recoverable 30d)."""
        report = SyncReport()
        items = self.list_folder(folder_id)
        for item in items:
            file_id = str(item["id"])
            name = str(item["name"])
            if not dry_run:
                self.service.files().update(
                    fileId=file_id,
                    body={"trashed": True},
                    fields="id, trashed",
                ).execute()
            report.trashed.append(f"{zone_name}/{name}")

        if not dry_run:
            if zone_name in ("00_control", "01_inbox"):
                prefix = f"{zone_name}/"
                self.state.data["uploaded"] = {
                    k: v
                    for k, v in self.state.data["uploaded"].items()
                    if not k.startswith(prefix)
                }
            elif zone_name == "02_outbox":
                self.state.data["downloaded"] = {}
            self.state.save()
        return report

    def clean_all_remote_zones(self, dry_run: bool = False) -> dict[str, SyncReport]:
        """Step 1 / Step 3 helper: trash contents of 00_control, 01_inbox, and 02_outbox."""
        zones = [
            ("00_control", self.cfg.control_folder_id),
            ("01_inbox", self.cfg.inbox_folder_id),
            ("02_outbox", self.cfg.outbox_folder_id),
        ]
        results: dict[str, SyncReport] = {}
        for zone_name, folder_id in zones:
            results[zone_name] = self.trash_folder_contents(
                folder_id=folder_id,
                zone_name=zone_name,
                dry_run=dry_run,
            )
        return results

    def inspect_task_outbox_state(self, task_id: str) -> TaskOutboxSnapshot:
        """Inspect 02_outbox for LOCK_{task_id}*, OUT_{task_id}*, and DONE_{task_id}* markers."""
        items = self.list_folder(self.cfg.outbox_folder_id)
        lock_prefix = f"LOCK_{task_id}"
        done_prefix = f"DONE_{task_id}"
        out_prefix = f"OUT_{task_id}"

        lock_files: list[str] = []
        done_files: list[str] = []
        out_files: list[dict[str, Any]] = []

        for item in items:
            name = str(item.get("name", ""))
            if name.startswith(lock_prefix):
                lock_files.append(name)
            elif name.startswith(done_prefix):
                done_files.append(name)
            elif name.startswith(out_prefix):
                out_files.append(item)

        fp = tuple(
            sorted(
                (
                    str(it.get("id", "")),
                    str(it.get("name", "")),
                    str(it.get("modifiedTime", "")),
                    str(it.get("size", "")),
                )
                for it in out_files
            )
        )
        if done_files:
            state = "DONE"
        elif lock_files or out_files:
            state = "RUNNING"
        else:
            state = "PENDING"

        return TaskOutboxSnapshot(
            task_id=task_id,
            state=state,
            lock_files=sorted(lock_files),
            done_files=sorted(done_files),
            out_files=out_files,
            fingerprint=fp,
        )

    def watch_and_collect(
        self,
        task_id: str,
        interval_sec: float = 60.0,
        timeout_sec: float = 7200.0,
        stable_polls: int = 3,
        require_done: bool = False,
        out_dir: Path | None = None,
        auto_clean: bool = True,
        include_local_inbox: bool = False,
        force: bool = False,
        max_consecutive_errors: int = 10,
        sleep_fn: Callable[[float], None] = time.sleep,
        monotonic_fn: Callable[[], float] = time.monotonic,
        log_fn: Callable[[str], None] = print,
    ) -> WatchResult:
        """Zero-token polling loop watching 02_outbox LOCK_/DONE_/OUT_ markers and auto-collecting."""
        target_out_dir = out_dir or self.cfg.outbox_dir
        start_ts = monotonic_fn()
        polls = 0
        consecutive_errors = 0
        last_fp: tuple[tuple[str, str, str, str], ...] | None = None
        stable_count = 0

        def _log(msg: str) -> None:
            ts = datetime.now().strftime("%H:%M:%S")
            log_fn(f"[{ts}] {msg}")

        _log(
            f"[WATCH] 启动轮询 task_id={task_id} (interval={int(interval_sec)}s, "
            f"timeout={int(timeout_sec)}s, require_done={require_done}, stable_polls={stable_polls})"
        )

        while True:
            polls += 1
            elapsed = monotonic_fn() - start_ts

            try:
                snap = self.inspect_task_outbox_state(task_id)
                consecutive_errors = 0
            except Exception as exc:
                consecutive_errors += 1
                _log(
                    f"[WARN] 第 {polls} 次轮询异常 ({consecutive_errors}/{max_consecutive_errors}): {exc}"
                )
                if consecutive_errors >= max_consecutive_errors:
                    return WatchResult(
                        status="NETWORK_ERROR",
                        reason=f"连续 {consecutive_errors} 次轮询失败，已中止（未清理云端）: {exc}",
                        polls=polls,
                    )
                if elapsed >= timeout_sec:
                    return WatchResult(
                        status="TIMEOUT",
                        reason=f"等待超过 {int(timeout_sec)}s 仍未完成（未清理云端）",
                        polls=polls,
                    )
                sleep_fn(interval_sec)
                continue

            ready_reason: str | None = None
            if snap.state == "DONE":
                ready_reason = f"检测到完成哨兵 {snap.done_files[0]}"
            elif not require_done and snap.out_files:
                if snap.fingerprint == last_fp:
                    stable_count += 1
                else:
                    last_fp = snap.fingerprint
                    stable_count = 1
                if stable_count >= max(1, stable_polls):
                    ready_reason = f"未见 DONE_ 哨兵，但 OUT_ 交付物已连续 {stable_count} 轮稳定无变化（兜底触发）"
            else:
                last_fp = None
                stable_count = 0

            if ready_reason:
                _log(f"[READY] {ready_reason}，开始拉取交付物至 {target_out_dir} ...")
                pull_rep = self.pull_outbox(
                    remote_outbox_id=self.cfg.outbox_folder_id,
                    local_outbox_dir=target_out_dir,
                    dry_run=False,
                    force=force,
                )
                _log(
                    f"[PULL] 拉取/导出 {len(pull_rep.downloaded)} 项，未变更跳过 {len(pull_rep.skipped_unchanged)} 项"
                )
                clean_res: dict[str, SyncReport] | None = None
                removed_local: list[str] = []
                if auto_clean:
                    clean_res = self.clean_all_remote_zones(dry_run=False)
                    trashed_total = sum(len(r.trashed) for r in clean_res.values())
                    _log(f"[CLEAN] 已将云端三区共 {trashed_total} 项移入 Google Drive 回收站")
                if include_local_inbox:
                    removed_local = clean_local_inbox(self.cfg.inbox_dir, dry_run=False)
                    _log(f"[LOCAL] 已清理本地 01_inbox 共 {len(removed_local)} 项")

                return WatchResult(
                    status="COLLECTED",
                    reason=ready_reason,
                    polls=polls,
                    pull_report=pull_rep,
                    clean_results=clean_res,
                    local_inbox_removed=removed_local,
                )

            if snap.state == "PENDING":
                _log(f"[PENDING] task_id={task_id} 等待云端触发 (poll={polls}, elapsed={int(elapsed)}s)")
            else:
                _log(
                    f"[RUNNING] task_id={task_id} 云端执行中 "
                    f"(lock={len(snap.lock_files)}, out={len(snap.out_files)}, "
                    f"stable={stable_count}/{stable_polls}, elapsed={int(elapsed)}s)"
                )

            if elapsed >= timeout_sec:
                return WatchResult(
                    status="TIMEOUT",
                    reason=f"等待超过 {int(timeout_sec)}s 仍未完成（未清理云端）",
                    polls=polls,
                )
            sleep_fn(interval_sec)


def clean_local_inbox(inbox_dir: Path, dry_run: bool = False) -> list[str]:
    """Remove local files/subfolders under workspace/01_inbox (preserving .gitkeep)."""
    removed: list[str] = []
    if not inbox_dir.is_dir():
        return removed
    for item in sorted(inbox_dir.iterdir()):
        if item.name == ".gitkeep":
            continue
        removed.append(item.name)
        if not dry_run:
            if item.is_dir():
                shutil.rmtree(item)
            else:
                item.unlink()
    return removed
