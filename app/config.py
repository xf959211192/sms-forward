"""应用常量、默认设置和脱敏工具。"""

from __future__ import annotations

import re

TARGET_MAC = "34:4b:50:00:00:00"
TARGET_USB_ID = "19d2:0581"
NETNS_NAME = "sms-test"
NETNS_ADDRESS = "192.168.0.101/24"
ALLOWED_ROUTE = "192.168.0.0/24"
SMS_URL = (
    "http://192.168.0.1/goform/goform_get_cmd_process?isTest=false&cmd=sms_data_total&page=0"
    "&data_per_page=500&mem_store=1&tags=10&order_by=order+by+id+desc&hide=Young"
)
DEVICE_LOGIN_URL = "http://192.168.0.1/goform/goform_set_cmd_process"
DEVICE_LOGINFO_URL = (
    "http://192.168.0.1/goform/goform_get_cmd_process?"
    "multi_data=1&isTest=false&sms_received_flag_flag=0&sts_received_flag_flag=0&cmd=loginfo"
)

DEFAULT_SETTINGS = {
    "smtp_provider": "QQ 邮箱",
    "smtp_host": "smtp.qq.com",
    "smtp_port": "465",
    "smtp_ssl": "1",
    "sender": "",
    "recipient": "",
    "subject_prefix": "[短信转发]",
    "poll_interval": "10",
    "auto_forward": "0",
    "show_full_number": "0",
    "retry_count": "3",
    "allow_manual_history": "0",
    "enable_sms_send": "0",
}


def mask_number(number: str) -> str:
    """默认遮蔽号码中间部分。"""
    if len(number) <= 8:
        return "*" * max(0, len(number) - 2) + number[-2:]
    return f"{number[:4]}{'*' * (len(number) - 8)}{number[-4:]}"


def redact(text: str, secrets: list[str] | tuple[str, ...] = ()) -> str:
    """清除显式秘密及常见认证字段。"""
    result = str(text)
    for secret in secrets:
        if secret:
            result = result.replace(secret, "***")
    return re.sub(
        r"(?i)(password|passwd|smtp_secret|device_password|authorization|cookie)\s*[=:]\s*[^\s,;]+",
        r"\1=***",
        result,
    )


def normalize_sms_settings(values: dict[str, str]) -> dict[str, str]:
    """校验并规范短信设置。"""
    result = dict(values)
    result["poll_interval"] = str(max(5, int(values.get("poll_interval", 10))))
    result["retry_count"] = str(max(0, min(10, int(values.get("retry_count", 3)))))
    for key in (
        "auto_forward",
        "show_full_number",
        "allow_manual_history",
        "enable_sms_send",
    ):
        result[key] = "1" if values.get(key) in ("1", "true", "on", True) else "0"
    return result
