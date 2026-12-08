"""OAuth 2.0 Refresh Token authentication for Google Drive API (minimal scope)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from bridge.config import BridgeConfig

TOKEN_URI = "https://oauth2.googleapis.com/token"


class AuthConfigError(RuntimeError):
    """Raised when OAuth credentials are missing or misconfigured."""


def _assert_not_service_account(secrets_path: Path) -> None:
    try:
        data = json.loads(secrets_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise AuthConfigError(f"无法解析凭据文件 {secrets_path}: {exc}") from exc
    if isinstance(data, dict) and data.get("type") == "service_account":
        raise AuthConfigError(
            "检测到 Service Account 凭据。个人 Google 账号云盘不支持 Service Account 直接新建文件"
            "（易触发 storageQuotaExceeded），请改用 OAuth 2.0 Desktop Client 凭据并参考 docs/OAUTH_SETUP.md。"
        )


def build_drive_service(cfg: BridgeConfig, interactive: bool = True) -> Any:
    """Build an authenticated Google Drive v3 API service using OAuth 2.0 Refresh Token."""
    try:
        from google.auth.transport.requests import Request
        from google.oauth2.credentials import Credentials
        from google_auth_oauthlib.flow import InstalledAppFlow
        from googleapiclient.discovery import build
    except ImportError as exc:
        raise AuthConfigError(
            "缺少 Google API 依赖，请先执行: pip install -r requirements.txt"
        ) from exc

    scopes = cfg.auth_scopes

    # Priority 1: Environment variables (ideal for GitHub Actions / headless cron)
    env_client_id = os.environ.get("GOOGLE_OAUTH_CLIENT_ID")
    env_client_secret = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET")
    env_refresh_token = os.environ.get("GOOGLE_OAUTH_REFRESH_TOKEN")

    creds: Any = None
    if env_client_id and env_client_secret and env_refresh_token:
        creds = Credentials(
            token=None,
            refresh_token=env_refresh_token,
            token_uri=TOKEN_URI,
            client_id=env_client_id,
            client_secret=env_client_secret,
            scopes=scopes,
        )
        creds.refresh(Request())
        return build("drive", "v3", credentials=creds, cache_discovery=False)

    # Priority 2: Local token.json + client_secret.json
    token_path = cfg.token_file
    secrets_path = cfg.client_secrets_file

    if token_path.is_file():
        creds = Credentials.from_authorized_user_file(str(token_path), scopes=scopes)

    if creds and creds.expired and creds.refresh_token:
        creds.refresh(Request())
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(creds.to_json(), encoding="utf-8")
    elif not creds or not creds.valid:
        if not interactive:
            raise AuthConfigError(
                f"未找到有效 OAuth Token ({token_path})，且当前为非交互模式。"
                "请在本地先执行 `gemini-bridge init` 完成一次授权，或通过环境变量注入 Refresh Token。"
            )
        if not secrets_path.is_file():
            raise AuthConfigError(
                f"未找到 OAuth Client 凭据文件: {secrets_path}\n"
                "请参考 docs/OAUTH_SETUP.md 从 Google Cloud Console 下载 Desktop OAuth JSON 放入该路径，"
                "并确保 OAuth 同意屏幕已切换为 In Production（防止 Refresh Token 7 天过期）。"
            )
        _assert_not_service_account(secrets_path)
        flow = InstalledAppFlow.from_client_secrets_file(str(secrets_path), scopes=scopes)
        creds = flow.run_local_server(port=0, access_type="offline", prompt="consent")
        token_path.parent.mkdir(parents=True, exist_ok=True)
        token_path.write_text(creds.to_json(), encoding="utf-8")

    return build("drive", "v3", credentials=creds, cache_discovery=False)
