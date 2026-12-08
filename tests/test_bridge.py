"""Unit and integration tests for Gemini_Bridge zero-token engine."""

from __future__ import annotations

import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from bridge.config import load_config
from bridge.drive_sync import (
    DriveBridgeSyncer,
    SyncSecurityError,
    clean_local_inbox,
    safe_local_filename,
)
from bridge.preprocessor import (
    PreprocessSecurityError,
    bundle_source_directory,
    generate_git_diff_summary,
)
from bridge.sanitizer import Sanitizer
from bridge.task_parser import TaskValidationError, parse_task_file


class _FakeExecute:
    def __init__(self, payload: Any) -> None:
        self._payload = payload

    def execute(self) -> Any:
        return self._payload


class _FakeFilesResource:
    """In-memory mock of Google Drive API v3 files() resource."""

    def __init__(self) -> None:
        self.items: dict[str, dict[str, Any]] = {
            "root": {"id": "root", "name": "My Drive", "mimeType": "application/vnd.google-apps.folder", "parents": []},
            "ctrl_id": {"id": "ctrl_id", "name": "00_control", "mimeType": "application/vnd.google-apps.folder", "parents": ["bridge_root"]},
            "in_id": {"id": "in_id", "name": "01_inbox", "mimeType": "application/vnd.google-apps.folder", "parents": ["bridge_root"]},
            "out_id": {"id": "out_id", "name": "02_outbox", "mimeType": "application/vnd.google-apps.folder", "parents": ["bridge_root"]},
            "bridge_root": {"id": "bridge_root", "name": "Gemini_Bridge", "mimeType": "application/vnd.google-apps.folder", "parents": ["root"]},
        }
        self.created_calls: list[dict[str, Any]] = []
        self.updated_calls: list[dict[str, Any]] = []
        self.exported_calls: list[tuple[str, str]] = []
        self._seq = 100

    def get(self, fileId: str, fields: str = "") -> _FakeExecute:
        return _FakeExecute(self.items[fileId])

    def list(self, q: str = "", **_kwargs: Any) -> _FakeExecute:
        matched = []
        for item in self.items.values():
            if item.get("trashed"):
                continue
            # Match parent clause: '<id>' in parents
            parent_ok = True
            if " in parents" in q:
                parent_id = q.split("' in parents")[0].split("'")[-1]
                parent_ok = parent_id in item.get("parents", [])
            name_ok = True
            if "name = '" in q:
                expected_name = q.split("name = '", 1)[1].split("'", 1)[0]
                name_ok = item["name"] == expected_name
            mime_ok = True
            if "mimeType = '" in q:
                expected_mime = q.split("mimeType = '", 1)[1].split("'", 1)[0]
                mime_ok = item.get("mimeType") == expected_mime
            if parent_ok and name_ok and mime_ok:
                matched.append(item)
        return _FakeExecute({"files": matched})

    def create(self, body: dict[str, Any], media_body: Any = None, fields: str = "") -> _FakeExecute:
        self._seq += 1
        fid = f"f_{self._seq}"
        entry = {
            "id": fid,
            "name": body["name"],
            "mimeType": body.get("mimeType", "text/plain"),
            "parents": list(body.get("parents", [])),
            "modifiedTime": "2026-12-07T10:00:00Z",
        }
        self.items[fid] = entry
        self.created_calls.append(entry)
        return _FakeExecute(entry)

    def update(
        self,
        fileId: str,
        body: dict[str, Any] | None = None,
        media_body: Any = None,
        fields: str = "",
    ) -> _FakeExecute:
        entry = self.items[fileId]
        if body and body.get("trashed"):
            entry["trashed"] = True
        entry["modifiedTime"] = "2026-12-07T11:00:00Z"
        self.updated_calls.append(entry)
        return _FakeExecute(entry)

    def export_media(self, fileId: str, mimeType: str) -> bytes:
        self.exported_calls.append((fileId, mimeType))
        return f"EXPORTED:{fileId}:{mimeType}".encode("utf-8")

    def get_media(self, fileId: str) -> bytes:
        return f"RAW:{fileId}".encode("utf-8")


class _FakeDriveService:
    def __init__(self) -> None:
        self.files_res = _FakeFilesResource()

    def files(self) -> _FakeFilesResource:
        return self.files_res


class TestGeminiBridge(unittest.TestCase):
    def setUp(self) -> None:
        self.project_root = Path(__file__).resolve().parent.parent
        self.cfg = load_config(self.project_root / "config" / "bridge.yaml")

    def test_parse_valid_workspace_task(self) -> None:
        task = parse_task_file(self.cfg.control_dir / "TASK.example.md")
        self.assertEqual(task.status, "ACTIVE_ONCE")
        self.assertEqual(task.scan_mode, "full")
        self.assertTrue(task.outputs["google_doc"])
        self.assertTrue(task.outputs["google_sheet"])

    def test_parse_creative_none_scan_mode_and_raw_files(self) -> None:
        tpl = self.project_root / "prompts" / "task_templates" / "creative_svg_TASK.md"
        task = parse_task_file(tpl)
        self.assertEqual(task.scan_mode, "none")
        self.assertEqual(task.outputs["raw_files"], ["bridge_workflow.svg"])

    def test_parse_minimal_plain_header_task(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "TASK.md"
            p.write_text(
                "task_id: T20261208_QUICK_01\nstatus: ACTIVE_ONCE\n\n帮我创建一个科技风 SVG 动画并输出到 02_outbox。\n",
                encoding="utf-8",
            )
            task = parse_task_file(p)
            self.assertEqual(task.task_id, "T20261208_QUICK_01")
            self.assertEqual(task.status, "ACTIVE_ONCE")
            self.assertEqual(task.scan_mode, "auto")
            self.assertIn("SVG 动画", task.body)

    def test_parse_invalid_specific_without_targets(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "TASK.md"
            p.write_text(
                "---\ntask_id: T1\nstatus: ACTIVE_ONCE\nscan_mode: specific\ntarget_files: []\noutputs:\n  google_doc: true\n---\nReview\n",
                encoding="utf-8",
            )
            with self.assertRaises(TaskValidationError):
                parse_task_file(p)

    def test_sanitizer_blocks_paths_and_secrets(self) -> None:
        sanitizer = Sanitizer.from_ignore_file(
            self.cfg.ignore_file,
            blocked_filenames=self.cfg.blocked_filenames,
        )
        self.assertTrue(sanitizer.is_ignored(Path(".git/config")))
        self.assertTrue(sanitizer.is_ignored(Path(".env")))
        self.assertTrue(sanitizer.is_ignored(Path("sub/.env.production")))
        self.assertTrue(sanitizer.is_ignored(Path("certs/server.pem")))
        self.assertTrue(sanitizer.is_ignored(Path("old_archive_notes.md")))
        self.assertFalse(sanitizer.is_ignored(Path("docs/01_api_design.md")))

        with tempfile.TemporaryDirectory() as tmp:
            leaked = Path(tmp) / "bad_doc.md"
            # Construct fake PAT pattern dynamically to test detector
            fake_pat = "ghp_" + "A1b2C3d4E5f6G7h8I9j0K1l2"
            leaked.write_text(f"token = {fake_pat}\n", encoding="utf-8")
            findings = sanitizer.scan_file_for_secrets(leaked)
            self.assertEqual(len(findings), 1)
            self.assertEqual(findings[0].rule_name, "GitHub Classic PAT")

    def test_preprocessor_git_diff_and_bundler(self) -> None:
        sanitizer = Sanitizer.from_ignore_file(self.cfg.ignore_file)
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "demo_repo"
            repo.mkdir()
            subprocess.run(["git", "-C", str(repo), "init"], check=True, capture_output=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.email", "test@example.com"], check=True)
            subprocess.run(["git", "-C", str(repo), "config", "user.name", "Tester"], check=True)

            (repo / "app.py").write_text("def hello():\n    return 'v1'\n", encoding="utf-8")
            (repo / ".env").write_text("SECRET=should_never_bundle\n", encoding="utf-8")
            subprocess.run(["git", "-C", str(repo), "add", "app.py"], check=True)
            subprocess.run(["git", "-C", str(repo), "commit", "-m", "init"], check=True, capture_output=True)

            (repo / "app.py").write_text("def hello():\n    return 'v2'\n", encoding="utf-8")
            out_diff = Path(tmp) / "RECENT_CHANGES.md"
            generate_git_diff_summary(repo, out_diff, sanitizer, commit_count=5)
            diff_text = out_diff.read_text(encoding="utf-8")
            self.assertIn("RECENT_CHANGES.md", diff_text)
            self.assertIn("return 'v2'", diff_text)

            bundles, included, skipped = bundle_source_directory(
                source_dir=repo,
                output_dir=Path(tmp) / "bundles",
                bundle_name="demo",
                sanitizer=sanitizer,
            )
            self.assertEqual(len(bundles), 1)
            self.assertEqual(included, 1)
            self.assertGreaterEqual(skipped, 1)
            bundled_text = bundles[0].read_text(encoding="utf-8")
            self.assertIn("app.py", bundled_text)
            self.assertNotIn("should_never_bundle", bundled_text)

    def test_preprocessor_blocks_secret_in_code_bundle(self) -> None:
        sanitizer = Sanitizer.from_ignore_file(self.cfg.ignore_file)
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            (src / "leak.py").write_text(
                "KEY = '-----BEGIN RSA PRIVATE KEY-----'\n",
                encoding="utf-8",
            )
            with self.assertRaises(PreprocessSecurityError):
                bundle_source_directory(src, Path(tmp) / "out", "leak", sanitizer)

    def test_drive_sync_upsert_and_export_mock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_copy = load_config(self.project_root / "config" / "bridge.yaml")
            cfg_copy.root_dir = root
            cfg_copy.raw["drive"]["folders"]["inbox"]["id"] = "in_id"
            cfg_copy.raw["drive"]["folders"]["outbox"]["id"] = "out_id"

            inbox = cfg_copy.inbox_dir
            inbox.mkdir(parents=True)
            doc = inbox / "design.md"
            doc.write_text("# Design v1\n", encoding="utf-8")

            fake_service = _FakeDriveService()
            syncer = DriveBridgeSyncer(fake_service, cfg_copy)
            syncer._build_media_upload = lambda path: f"MEDIA:{path.name}"  # type: ignore[method-assign]
            syncer._download_request_to_file = lambda req, dest: (  # type: ignore[method-assign]
                dest.parent.mkdir(parents=True, exist_ok=True),
                dest.write_bytes(req),
            )

            sanitizer = Sanitizer.from_ignore_file(self.project_root / "config" / ".bridgeignore")

            # 1st push -> CREATE
            r1 = syncer.push_directory(inbox, "in_id", "01_inbox", sanitizer)
            self.assertEqual(r1.created, ["01_inbox/design.md"])
            self.assertEqual(r1.updated, [])

            # 2nd push unchanged -> SKIP (preserves Drive modifiedTime for incremental scan!)
            r2 = syncer.push_directory(inbox, "in_id", "01_inbox", sanitizer)
            self.assertEqual(r2.created, [])
            self.assertEqual(r2.updated, [])
            self.assertEqual(r2.skipped_unchanged, ["01_inbox/design.md"])

            # 3rd push after edit -> UPDATE in-place (Upsert)
            doc.write_text("# Design v2\n", encoding="utf-8")
            r3 = syncer.push_directory(inbox, "in_id", "01_inbox", sanitizer)
            self.assertEqual(r3.created, [])
            self.assertEqual(r3.updated, ["01_inbox/design.md"])

            # Push blocks if secret introduced
            (inbox / "bad.md").write_text("AKIA" + "IOSFODNN7EXAMPLE\n", encoding="utf-8")
            with self.assertRaises(SyncSecurityError):
                syncer.push_directory(inbox, "in_id", "01_inbox", sanitizer)

            # Pull 02_outbox exports Google Doc -> .md and Sheet -> .csv
            fake_service.files_res.items["doc_out"] = {
                "id": "doc_out",
                "name": "OUT_T1_2026-12-07_Report",
                "mimeType": "application/vnd.google-apps.document",
                "parents": ["out_id"],
                "modifiedTime": "2026-12-07T12:00:00Z",
            }
            fake_service.files_res.items["sheet_out"] = {
                "id": "sheet_out",
                "name": "OUT_T1_2026-12-07_Issues",
                "mimeType": "application/vnd.google-apps.spreadsheet",
                "parents": ["out_id"],
                "modifiedTime": "2026-12-07T12:00:00Z",
            }
            pull_rep = syncer.pull_outbox("out_id", cfg_copy.outbox_dir)
            self.assertIn("OUT_T1_2026-12-07_Report.md", pull_rep.downloaded)
            self.assertIn("OUT_T1_2026-12-07_Issues.csv", pull_rep.downloaded)
            self.assertTrue((cfg_copy.outbox_dir / "OUT_T1_2026-12-07_Report.md").is_file())
            self.assertTrue((cfg_copy.outbox_dir / "OUT_T1_2026-12-07_Issues.csv").is_file())

    def test_safe_local_filename(self) -> None:
        self.assertEqual(safe_local_filename("OUT_T1/2026:Report"), "OUT_T1_2026_Report")

    def test_three_step_clean_submit_collect_lifecycle(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_copy = load_config(self.project_root / "config" / "bridge.yaml")
            cfg_copy.root_dir = root
            cfg_copy.raw["drive"]["folders"]["control"]["id"] = "ctrl_id"
            cfg_copy.raw["drive"]["folders"]["inbox"]["id"] = "in_id"
            cfg_copy.raw["drive"]["folders"]["outbox"]["id"] = "out_id"

            cfg_copy.control_dir.mkdir(parents=True)
            cfg_copy.inbox_dir.mkdir(parents=True)
            (cfg_copy.inbox_dir / ".gitkeep").write_text("", encoding="utf-8")
            (cfg_copy.control_dir / "TASK.md").write_text(
                "task_id: T_LIFE_01\nstatus: ACTIVE_ONCE\n\n生成一个 SVG 动画。\n",
                encoding="utf-8",
            )
            (cfg_copy.inbox_dir / "input.md").write_text("参考说明\n", encoding="utf-8")

            fake_service = _FakeDriveService()
            # Seed stale garbage files in all 3 remote zones
            fake_service.files_res.items["old_ctl"] = {
                "id": "old_ctl",
                "name": "OLD_TASK.md",
                "mimeType": "text/markdown",
                "parents": ["ctrl_id"],
                "modifiedTime": "2026-12-06T00:00:00Z",
            }
            fake_service.files_res.items["old_in"] = {
                "id": "old_in",
                "name": "garbage.md",
                "mimeType": "text/markdown",
                "parents": ["in_id"],
                "modifiedTime": "2026-12-06T00:00:00Z",
            }
            fake_service.files_res.items["old_out"] = {
                "id": "old_out",
                "name": "OUT_OLD_Report",
                "mimeType": "application/vnd.google-apps.document",
                "parents": ["out_id"],
                "modifiedTime": "2026-12-06T00:00:00Z",
            }

            syncer = DriveBridgeSyncer(fake_service, cfg_copy)
            syncer._build_media_upload = lambda path: f"MEDIA:{path.name}"  # type: ignore[method-assign]
            syncer._download_request_to_file = lambda req, dest: (  # type: ignore[method-assign]
                dest.parent.mkdir(parents=True, exist_ok=True),
                dest.write_bytes(req),
            )
            sanitizer = Sanitizer.from_ignore_file(self.project_root / "config" / ".bridgeignore")

            # Step 1: Clean all 3 remote zones (trash old garbage)
            clean1 = syncer.clean_all_remote_zones()
            self.assertEqual(clean1["00_control"].trashed, ["00_control/OLD_TASK.md"])
            self.assertEqual(clean1["01_inbox"].trashed, ["01_inbox/garbage.md"])
            self.assertEqual(clean1["02_outbox"].trashed, ["02_outbox/OUT_OLD_Report"])
            self.assertEqual(syncer.list_folder("ctrl_id"), [])
            self.assertEqual(syncer.list_folder("in_id"), [])
            self.assertEqual(syncer.list_folder("out_id"), [])

            # Step 2: Upload fresh TASK.md & input.md
            r_ctl = syncer.push_directory(cfg_copy.control_dir, "ctrl_id", "00_control", sanitizer)
            r_in = syncer.push_directory(cfg_copy.inbox_dir, "in_id", "01_inbox", sanitizer)
            self.assertEqual(r_ctl.created, ["00_control/TASK.md"])
            self.assertEqual(r_in.created, ["01_inbox/input.md"])

            # Simulate Gemini Web creating LOCK marker + writing deliverable into 02_outbox
            fake_service.files_res.items["lock_out"] = {
                "id": "lock_out",
                "name": "LOCK_T_LIFE_01_RUNNING",
                "mimeType": "application/vnd.google-apps.document",
                "parents": ["out_id"],
                "modifiedTime": "2026-12-07T17:55:00Z",
            }
            fake_service.files_res.items["new_out"] = {
                "id": "new_out",
                "name": "OUT_T_LIFE_01_2026-12-07_SvgSpec",
                "mimeType": "application/vnd.google-apps.document",
                "parents": ["out_id"],
                "modifiedTime": "2026-12-07T18:00:00Z",
            }

            # Step 3: Pull outbox (must skip LOCK_*) + clean all 3 remote zones (must trash LOCK_*)
            pull_rep = syncer.pull_outbox("out_id", cfg_copy.outbox_dir)
            self.assertEqual(pull_rep.downloaded, ["OUT_T_LIFE_01_2026-12-07_SvgSpec.md"])
            self.assertTrue((cfg_copy.outbox_dir / "OUT_T_LIFE_01_2026-12-07_SvgSpec.md").is_file())
            self.assertFalse((cfg_copy.outbox_dir / "LOCK_T_LIFE_01_RUNNING.md").exists())

            clean2 = syncer.clean_all_remote_zones()
            self.assertEqual(clean2["00_control"].trashed, ["00_control/TASK.md"])
            self.assertEqual(clean2["01_inbox"].trashed, ["01_inbox/input.md"])
            self.assertCountEqual(
                clean2["02_outbox"].trashed,
                ["02_outbox/LOCK_T_LIFE_01_RUNNING", "02_outbox/OUT_T_LIFE_01_2026-12-07_SvgSpec"],
            )
            # State cache must be cleared so re-uploading the same filename later creates cleanly
            self.assertEqual(syncer.state.data["uploaded"], {})
            self.assertEqual(syncer.state.data["downloaded"], {})

            # Clean on empty outbox still works cleanly (no empty-outbox block)
            empty_pull = syncer.pull_outbox("out_id", cfg_copy.outbox_dir)
            self.assertEqual(empty_pull.downloaded, [])
            clean3 = syncer.clean_all_remote_zones()
            self.assertEqual(sum(len(r.trashed) for r in clean3.values()), 0)

            # Local inbox cleanup preserves .gitkeep
            removed = clean_local_inbox(cfg_copy.inbox_dir)
            self.assertEqual(removed, ["input.md"])
            self.assertTrue((cfg_copy.inbox_dir / ".gitkeep").is_file())
            self.assertFalse((cfg_copy.inbox_dir / "input.md").exists())

    def test_watch_state_machine_pending_running_done_and_skip_markers(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_copy = load_config(self.project_root / "config" / "bridge.yaml")
            cfg_copy.root_dir = root
            cfg_copy.raw["drive"]["folders"]["control"]["id"] = "ctrl_id"
            cfg_copy.raw["drive"]["folders"]["inbox"]["id"] = "in_id"
            cfg_copy.raw["drive"]["folders"]["outbox"]["id"] = "out_id"

            fake_service = _FakeDriveService()
            fake_service.files_res.items["ctl_task"] = {
                "id": "ctl_task",
                "name": "TASK.md",
                "mimeType": "text/markdown",
                "parents": ["ctrl_id"],
                "modifiedTime": "2026-12-08T10:00:00Z",
            }
            syncer = DriveBridgeSyncer(fake_service, cfg_copy)
            syncer._download_request_to_file = lambda req, dest: (  # type: ignore[method-assign]
                dest.parent.mkdir(parents=True, exist_ok=True),
                dest.write_bytes(req),
            )

            clock = {"t": 0.0, "step": 0}
            logs: list[str] = []

            def fake_sleep(sec: float) -> None:
                clock["t"] += sec
                clock["step"] += 1
                step = clock["step"]
                if step == 1:
                    # Poll 2: Gemini starts and writes LOCK only -> RUNNING
                    fake_service.files_res.items["lk"] = {
                        "id": "lk",
                        "name": "LOCK_T_WATCH_01_RUNNING",
                        "mimeType": "application/vnd.google-apps.document",
                        "parents": ["out_id"],
                        "modifiedTime": "2026-12-08T10:05:00Z",
                    }
                elif step == 2:
                    # Poll 3: Halfway written (only 1 OUT, no DONE yet) -> must NOT collect yet
                    fake_service.files_res.items["o1"] = {
                        "id": "o1",
                        "name": "OUT_T_WATCH_01_2026-12-08_Report",
                        "mimeType": "application/vnd.google-apps.document",
                        "parents": ["out_id"],
                        "modifiedTime": "2026-12-08T10:06:00Z",
                    }
                elif step == 3:
                    # Poll 4: Second deliverable + DONE sentinel -> collect immediately!
                    fake_service.files_res.items["o2"] = {
                        "id": "o2",
                        "name": "OUT_T_WATCH_01_2026-12-08_Issues",
                        "mimeType": "application/vnd.google-apps.spreadsheet",
                        "parents": ["out_id"],
                        "modifiedTime": "2026-12-08T10:07:00Z",
                    }
                    fake_service.files_res.items["dn"] = {
                        "id": "dn",
                        "name": "DONE_T_WATCH_01",
                        "mimeType": "application/vnd.google-apps.document",
                        "parents": ["out_id"],
                        "modifiedTime": "2026-12-08T10:07:05Z",
                    }

            res = syncer.watch_and_collect(
                task_id="T_WATCH_01",
                interval_sec=60,
                timeout_sec=3600,
                stable_polls=3,
                sleep_fn=fake_sleep,
                monotonic_fn=lambda: clock["t"],
                log_fn=logs.append,
            )
            self.assertEqual(res.status, "COLLECTED")
            self.assertEqual(res.polls, 4)
            assert res.pull_report is not None
            self.assertCountEqual(
                res.pull_report.downloaded,
                [
                    "OUT_T_WATCH_01_2026-12-08_Report.md",
                    "OUT_T_WATCH_01_2026-12-08_Issues.csv",
                ],
            )
            # LOCK_ and DONE_ must never be downloaded locally, but MUST be trashed remotely
            self.assertFalse((cfg_copy.outbox_dir / "LOCK_T_WATCH_01_RUNNING.md").exists())
            self.assertFalse((cfg_copy.outbox_dir / "DONE_T_WATCH_01.md").exists())
            self.assertEqual(syncer.list_folder("out_id"), [])
            self.assertEqual(syncer.list_folder("ctrl_id"), [])

    def test_watch_stable_fallback_without_done_sentinel(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_copy = load_config(self.project_root / "config" / "bridge.yaml")
            cfg_copy.root_dir = root
            cfg_copy.raw["drive"]["folders"]["control"]["id"] = "ctrl_id"
            cfg_copy.raw["drive"]["folders"]["inbox"]["id"] = "in_id"
            cfg_copy.raw["drive"]["folders"]["outbox"]["id"] = "out_id"

            fake_service = _FakeDriveService()
            fake_service.files_res.items["o1"] = {
                "id": "o1",
                "name": "OUT_T_FALLBACK_2026-12-08_Report",
                "mimeType": "application/vnd.google-apps.document",
                "parents": ["out_id"],
                "modifiedTime": "2026-12-08T10:10:00Z",
            }
            syncer = DriveBridgeSyncer(fake_service, cfg_copy)
            syncer._download_request_to_file = lambda req, dest: (  # type: ignore[method-assign]
                dest.parent.mkdir(parents=True, exist_ok=True),
                dest.write_bytes(req),
            )
            clock = {"t": 0.0}
            res = syncer.watch_and_collect(
                task_id="T_FALLBACK",
                interval_sec=60,
                timeout_sec=3600,
                stable_polls=3,
                require_done=False,
                sleep_fn=lambda s: clock.__setitem__("t", clock["t"] + s),
                monotonic_fn=lambda: clock["t"],
                log_fn=lambda _m: None,
            )
            self.assertEqual(res.status, "COLLECTED")
            self.assertEqual(res.polls, 3)

    def test_watch_timeout_and_network_error_never_clean_cloud(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cfg_copy = load_config(self.project_root / "config" / "bridge.yaml")
            cfg_copy.root_dir = root
            cfg_copy.raw["drive"]["folders"]["control"]["id"] = "ctrl_id"
            cfg_copy.raw["drive"]["folders"]["inbox"]["id"] = "in_id"
            cfg_copy.raw["drive"]["folders"]["outbox"]["id"] = "out_id"

            fake_service = _FakeDriveService()
            fake_service.files_res.items["ctl_task"] = {
                "id": "ctl_task",
                "name": "TASK.md",
                "mimeType": "text/markdown",
                "parents": ["ctrl_id"],
                "modifiedTime": "2026-12-08T10:00:00Z",
            }
            syncer = DriveBridgeSyncer(fake_service, cfg_copy)

            # Timeout case
            clock = {"t": 0.0}
            res_to = syncer.watch_and_collect(
                task_id="T_NEVER",
                interval_sec=60,
                timeout_sec=120,
                sleep_fn=lambda s: clock.__setitem__("t", clock["t"] + s),
                monotonic_fn=lambda: clock["t"],
                log_fn=lambda _m: None,
            )
            self.assertEqual(res_to.status, "TIMEOUT")
            self.assertEqual(len(syncer.list_folder("ctrl_id")), 1)

            # Consecutive network errors case
            def always_fail(_fid: str) -> list[dict[str, Any]]:
                raise ConnectionError("TLS disconnected")

            syncer.list_folder = always_fail  # type: ignore[method-assign]
            res_err = syncer.watch_and_collect(
                task_id="T_NET",
                interval_sec=10,
                timeout_sec=3600,
                max_consecutive_errors=3,
                sleep_fn=lambda _s: None,
                monotonic_fn=lambda: 0.0,
                log_fn=lambda _m: None,
            )
            self.assertEqual(res_err.status, "NETWORK_ERROR")
            self.assertEqual(res_err.polls, 3)
            # Cloud TASK.md untouched
            self.assertFalse(fake_service.files_res.items["ctl_task"].get("trashed", False))


if __name__ == "__main__":
    unittest.main()
