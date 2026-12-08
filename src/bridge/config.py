"""Configuration loader for Gemini_Bridge."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml


def _load_dotenv(env_path: Path) -> None:
    """Lightweight .env loader without extra dependencies."""
    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass
class BridgeConfig:
    root_dir: Path
    config_path: Path
    raw: dict[str, Any]

    @property
    def control_dir(self) -> Path:
        return self.root_dir / self.raw["local"]["control_dir"]

    @property
    def inbox_dir(self) -> Path:
        return self.root_dir / self.raw["local"]["inbox_dir"]

    @property
    def outbox_dir(self) -> Path:
        return self.root_dir / self.raw["local"]["outbox_dir"]

    @property
    def ignore_file(self) -> Path:
        return self.root_dir / self.raw["local"]["ignore_file"]

    @property
    def state_file(self) -> Path:
        return self.root_dir / self.raw["local"]["state_file"]

    @property
    def drive_root_name(self) -> str:
        return self.raw["drive"]["root_folder_name"]

    @property
    def drive_root_id(self) -> str:
        return self.raw["drive"].get("root_folder_id", "")

    @property
    def control_folder_id(self) -> str:
        return self.raw["drive"]["folders"]["control"].get("id", "")

    @property
    def inbox_folder_id(self) -> str:
        return self.raw["drive"]["folders"]["inbox"].get("id", "")

    @property
    def outbox_folder_id(self) -> str:
        return self.raw["drive"]["folders"]["outbox"].get("id", "")

    @property
    def auth_scopes(self) -> list[str]:
        return list(self.raw["auth"]["scopes"])

    @property
    def client_secrets_file(self) -> Path:
        override = os.environ.get("BRIDGE_CLIENT_SECRETS_FILE")
        rel_or_abs = override or self.raw["auth"]["client_secrets_file"]
        p = Path(rel_or_abs)
        return p if p.is_absolute() else self.root_dir / p

    @property
    def token_file(self) -> Path:
        override = os.environ.get("BRIDGE_TOKEN_FILE")
        rel_or_abs = override or self.raw["auth"]["token_file"]
        p = Path(rel_or_abs)
        return p if p.is_absolute() else self.root_dir / p

    @property
    def max_file_size_bytes(self) -> int:
        mb = float(self.raw.get("sync", {}).get("max_file_size_mb", 15))
        return int(mb * 1024 * 1024)

    @property
    def export_formats(self) -> dict[str, dict[str, str]]:
        return dict(self.raw.get("sync", {}).get("export_formats", {}))

    @property
    def scan_secrets_before_upload(self) -> bool:
        return bool(self.raw.get("security", {}).get("scan_secrets_before_upload", True))

    @property
    def blocked_filenames(self) -> list[str]:
        return list(self.raw.get("security", {}).get("blocked_filenames", []))

    @property
    def preprocess_cfg(self) -> dict[str, Any]:
        return dict(self.raw.get("preprocess", {}))

    def save_folder_ids(
        self,
        root_id: str,
        control_id: str,
        inbox_id: str,
        outbox_id: str,
    ) -> None:
        self.raw["drive"]["root_folder_id"] = root_id
        self.raw["drive"]["folders"]["control"]["id"] = control_id
        self.raw["drive"]["folders"]["inbox"]["id"] = inbox_id
        self.raw["drive"]["folders"]["outbox"]["id"] = outbox_id
        self.config_path.write_text(
            yaml.safe_dump(self.raw, allow_unicode=True, sort_keys=False),
            encoding="utf-8",
        )


def find_project_root(start: Path | None = None) -> Path:
    """Walk upward from start (or cwd) to locate config/bridge.yaml."""
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / "config" / "bridge.yaml").is_file():
            return candidate
    raise FileNotFoundError(
        "未找到 config/bridge.yaml，请在项目根目录运行或通过 --config 指定配置文件路径。"
    )


def load_config(config_path: str | Path | None = None) -> BridgeConfig:
    if config_path is not None:
        cfg_file = Path(config_path).resolve()
        root_dir = cfg_file.parent.parent if cfg_file.parent.name == "config" else cfg_file.parent
    else:
        root_dir = find_project_root()
        cfg_file = root_dir / "config" / "bridge.yaml"

    _load_dotenv(root_dir / ".env")
    raw = yaml.safe_load(cfg_file.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"配置文件格式无效: {cfg_file}")
    return BridgeConfig(root_dir=root_dir, config_path=cfg_file, raw=raw)
