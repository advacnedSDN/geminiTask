"""Google Drive API v3 Upsert uploader and Outbox exporter (0 token)."""

from __future__ import annotations

import hashlib
import io
import json
import mimetypes
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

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

                # Skip transient in-progress claim locks (they are cleaned up on collect/clean)
                if name.startswith("LOCK_"):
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
