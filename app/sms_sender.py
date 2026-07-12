"""通过随身 WiFi 发送单条短信。"""

from __future__ import annotations

import json
import re
from datetime import datetime

from .config import NETNS_NAME

SEND_URL = "http://192.168.0.1/goform/goform_set_cmd_process"
RECIPIENT_PATTERN = re.compile(r"^\+?\d{3,20}$")


class SmsSendError(RuntimeError):
    """设备未明确确认短信发送成功。"""


def validate_recipient(value: str) -> str:
    recipient = value.strip()
    if not RECIPIENT_PATTERN.fullmatch(recipient):
        raise ValueError("收件号码必须为 3–20 位数字，可带一个前导 +")
    return recipient


def validate_content(value: str) -> str:
    content = value.strip()
    if not 1 <= len(content) <= 500:
        raise ValueError("短信正文长度必须为 1–500 个字符")
    return content


class SmsSender:
    def __init__(self, runner, authenticator):
        self.runner = runner
        self.authenticator = authenticator

    def send(self, recipient: str, content: str) -> str:
        recipient = validate_recipient(recipient)
        content = validate_content(content)
        encoded_content = content.encode("utf-16-be").hex().upper()
        self.authenticator()
        sms_time = datetime.now().strftime("%y;%m;%d;%H;%M;%S;+32")
        argv = [
            "ip",
            "netns",
            "exec",
            NETNS_NAME,
            "curl",
            "--fail",
            "--silent",
            "--show-error",
            "--max-time",
            "15",
            "--request",
            "POST",
            "--header",
            "Referer: http://192.168.0.1/index.html",
            "--header",
            "X-Requested-With: XMLHttpRequest",
            "--data-urlencode",
            "isTest=false",
            "--data-urlencode",
            "goformId=SEND_SMS",
            "--data-urlencode",
            "notCallback=true",
            "--data-urlencode",
            f"Number={recipient}",
            "--data-urlencode",
            f"sms_time={sms_time}",
            "--data-urlencode",
            f"MessageBody={encoded_content}",
            "--data-urlencode",
            "ID=-1",
            "--data-urlencode",
            "encode_type=UNICODE",
            SEND_URL,
        ]
        result = self.runner.run(argv, timeout=20)
        if result.returncode:
            raise SmsSendError(result.stderr.strip() or "设备短信发送接口失败")
        try:
            payload = json.loads(result.stdout)
        except json.JSONDecodeError as exc:
            raise SmsSendError("设备返回无法解析，禁止自动重试") from exc
        device_result = str(payload.get("result", ""))
        if device_result != "success":
            raise SmsSendError("设备未明确确认发送成功，禁止自动重试")
        return device_result
