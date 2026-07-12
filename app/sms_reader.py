"""随身 WiFi 短信读取与解码。"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from datetime import datetime

from .config import NETNS_NAME, SMS_URL

LOGGER = logging.getLogger("sms_forward.reader")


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
    def __init__(self, runner):
        self.runner = runner

    def fetch(self) -> list[dict]:
        LOGGER.info("开始读取短信接口")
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
            SMS_URL,
        ]
        result = self.runner.run(argv, timeout=12)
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
            output.append(
                {
                    "id": str(raw["id"]),
                    "number": str(raw.get("number", "")),
                    "raw_content": raw_content,
                    "content": content,
                    "raw_date": str(raw.get("date", "")),
                    "local_date": parsed.local,
                    "timezone_raw": parsed.timezone_raw,
                    "tag": str(raw.get("tag", "")),
                    "kind": "received",
                }
            )
        LOGGER.info("短信接口读取成功，共 %d 条", len(output))
        return output
