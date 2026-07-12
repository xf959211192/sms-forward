"""随身 WiFi 短信读取与解码。"""

from __future__ import annotations

import base64
import json
import logging
import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from .config import DEVICE_LOGIN_URL, DEVICE_LOGINFO_URL, DEVICE_REFERER, NETNS_NAME, SMS_URL

LOGGER = logging.getLogger("sms_forward.reader")


class DeviceAuthenticationRequired(RuntimeError):
    """随身 WiFi 后台要求登录，但尚未配置密码。"""


@dataclass(frozen=True)
class ParsedDate:
    local: str
    timezone_raw: str


def decode_ucs2(value: str) -> str:
    return bytes.fromhex(value).decode("utf-16-be")


def parse_sms_date(value: str) -> ParsedDate:
    parts = value.split(",")
    if len(parts) != 7:
        raise ValueError(f"无效短信日期：{value}")
    date = datetime(2000 + int(parts[0]), *(int(item) for item in parts[1:6]))
    return ParsedDate(date.strftime("%Y-%m-%d %H:%M:%S"), parts[6])


class SmsReader:
    def __init__(self, runner, settings_provider=None, cookie_path=None):
        self.runner = runner
        self.settings_provider = settings_provider
        self.cookie_path = Path(cookie_path) if cookie_path else None

    def _curl(self, url, extra=None):
        argv = [
            "ip",
            "netns",
            "exec",
            NETNS_NAME,
            "curl",
            "--fail",
            "--silent",
            "--show-error",
            "--location",
            "--max-time",
            "8",
            "--header",
            f"Referer: {DEVICE_REFERER}",
            "--header",
            "X-Requested-With: XMLHttpRequest",
        ]
        if self.cookie_path:
            argv.extend(["--cookie", str(self.cookie_path), "--cookie-jar", str(self.cookie_path)])
        argv.extend(extra or [])
        argv.append(url)
        return self.runner.run(argv, timeout=12)

    def ensure_authenticated(self):
        result = self._curl(DEVICE_LOGINFO_URL)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "设备登录状态检查失败")
        payload = json.loads(result.stdout)
        if payload.get("loginfo") == "ok":
            return
        settings = self.settings_provider() if self.settings_provider else {}
        password = settings.get("device_password", "")
        if not password:
            raise DeviceAuthenticationRequired("随身 WiFi 后台需要登录，请在短信设置中填写设备后台密码")
        encoded = base64.b64encode(password.encode("utf-8")).decode("ascii")
        login = self._curl(
            DEVICE_LOGIN_URL,
            [
                "--request",
                "POST",
                "--data-urlencode",
                "isTest=false",
                "--data-urlencode",
                "goformId=LOGIN",
                "--data-urlencode",
                f"password={encoded}",
            ],
        )
        if login.returncode:
            raise RuntimeError(login.stderr.strip() or "设备后台登录失败")
        login_payload = json.loads(login.stdout)
        if str(login_payload.get("result")) not in {"0", "success"}:
            raise RuntimeError("设备后台账号或密码错误")
        if self.cookie_path and self.cookie_path.exists():
            os.chmod(self.cookie_path, 0o600)
        LOGGER.info("随身 WiFi 后台认证成功")

    def fetch(self) -> list[dict]:
        LOGGER.info("开始读取短信接口")
        if self.settings_provider:
            self.ensure_authenticated()
        result = self._curl(SMS_URL)
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "短信接口读取失败")
        payload = json.loads(result.stdout)
        if not isinstance(payload.get("messages"), list):
            raise ValueError("短信接口缺少 messages 数组")
        output = []
        for raw in payload["messages"]:
            parsed = parse_sms_date(str(raw.get("date", "")))
            raw_content = str(raw.get("content", ""))
            try:
                content = decode_ucs2(raw_content)
            except (ValueError, UnicodeDecodeError) as exc:
                content = f"[解码失败：{exc}]"
                LOGGER.warning("短信 %s 解码失败：%s", raw.get("id", "未知"), type(exc).__name__)
            tag = str(raw.get("tag", ""))
            kind = {
                "0": "received",
                "1": "received",
                "2": "device_sent",
                "3": "device_send_failed",
                "4": "draft",
            }.get(tag, "unknown")
            output.append(
                {
                    "id": str(raw["id"]),
                    "number": str(raw.get("number", "")),
                    "raw_content": raw_content,
                    "content": content,
                    "raw_date": str(raw.get("date", "")),
                    "local_date": parsed.local,
                    "timezone_raw": parsed.timezone_raw,
                    "tag": tag,
                    "kind": kind,
                }
            )
        LOGGER.info("短信接口读取成功，共 %d 条", len(output))
        return output
