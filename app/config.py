"""应用运行配置、默认设置和脱敏工具。"""

from __future__ import annotations

import ipaddress
import os
import re
from collections.abc import Mapping
from dataclasses import dataclass

_MAC_RE = re.compile(r"^(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}$")
_USB_ID_RE = re.compile(r"^[0-9a-fA-F]{4}:[0-9a-fA-F]{4}$")
_NETNS_RE = re.compile(r"^[A-Za-z0-9_-]{1,63}$")


@dataclass(frozen=True)
class RuntimeConfig:
    """经过严格校验的设备和网络运行配置。"""

    target_mac: str
    target_usb_id: str
    device_ip: str
    netns_name: str
    netns_address: str
    allowed_route: str
    web_port: int
    device_base_url: str
    device_referer: str
    sms_url: str
    device_login_url: str
    device_loginfo_url: str
    send_url: str


def load_runtime_config(values: Mapping[str, str] | None = None) -> RuntimeConfig:
    """从环境变量加载配置；任何含糊或不安全的值都立即拒绝。"""
    source = os.environ if values is None else values

    raw_mac = source.get("TARGET_MAC", "34:4b:50:00:00:00").strip()
    if not _MAC_RE.fullmatch(raw_mac):
        raise ValueError("TARGET_MAC 必须是 aa:bb:cc:dd:ee:ff 格式的 MAC 地址")
    target_mac = raw_mac.replace("-", ":").lower()

    target_usb_id = source.get("TARGET_USB_ID", "19d2:0581").strip().lower()
    if target_usb_id and not _USB_ID_RE.fullmatch(target_usb_id):
        raise ValueError("TARGET_USB_ID 必须为空或使用 1234:abcd 格式")

    raw_device_ip = source.get("DEVICE_IP", "192.168.0.1").strip()
    try:
        device_ip_obj = ipaddress.IPv4Address(raw_device_ip)
    except ipaddress.AddressValueError as exc:
        raise ValueError("DEVICE_IP 必须是有效 IPv4 地址") from exc

    netns_name = source.get("NETNS_NAME", "sms-test").strip()
    if not _NETNS_RE.fullmatch(netns_name):
        raise ValueError("NETNS_NAME 只能包含字母、数字、下划线和短横线，长度为 1–63")

    raw_netns_address = source.get("NETNS_ADDRESS", "192.168.0.101/24").strip()
    try:
        interface = ipaddress.IPv4Interface(raw_netns_address)
    except (ipaddress.AddressValueError, ipaddress.NetmaskValueError) as exc:
        raise ValueError("NETNS_ADDRESS 必须是有效 IPv4 CIDR，例如 192.168.0.101/24") from exc
    if interface.ip in (interface.network.network_address, interface.network.broadcast_address):
        raise ValueError("NETNS_ADDRESS 不能使用网络地址或广播地址")
    if device_ip_obj not in interface.network:
        raise ValueError("DEVICE_IP 与 NETNS_ADDRESS 必须位于同一网段")
    if device_ip_obj in (interface.network.network_address, interface.network.broadcast_address):
        raise ValueError("DEVICE_IP 不能使用网络地址或广播地址")
    if device_ip_obj == interface.ip:
        raise ValueError("DEVICE_IP 不能与 NETNS_ADDRESS 使用相同地址")

    raw_port = source.get("WEB_PORT", "18083").strip()
    try:
        web_port = int(raw_port)
    except ValueError as exc:
        raise ValueError("WEB_PORT 必须是 1–65535 的整数") from exc
    if not 1 <= web_port <= 65535:
        raise ValueError("WEB_PORT 必须是 1–65535 的整数")

    device_ip = str(device_ip_obj)
    device_base_url = f"http://{device_ip}"
    return RuntimeConfig(
        target_mac=target_mac,
        target_usb_id=target_usb_id,
        device_ip=device_ip,
        netns_name=netns_name,
        netns_address=str(interface),
        allowed_route=str(interface.network),
        web_port=web_port,
        device_base_url=device_base_url,
        device_referer=f"{device_base_url}/index.html",
        sms_url=(
            f"{device_base_url}/goform/goform_get_cmd_process?isTest=false&cmd=sms_data_total&page=0"
            "&data_per_page=500&mem_store=1&tags=10&order_by=order+by+id+desc&hide=Young"
        ),
        device_login_url=f"{device_base_url}/goform/goform_set_cmd_process",
        device_loginfo_url=(
            f"{device_base_url}/goform/goform_get_cmd_process?"
            "multi_data=1&isTest=false&sms_received_flag_flag=0&sts_received_flag_flag=0&cmd=loginfo"
        ),
        send_url=f"{device_base_url}/goform/goform_set_cmd_process",
    )


RUNTIME_CONFIG = load_runtime_config()
TARGET_MAC = RUNTIME_CONFIG.target_mac
TARGET_USB_ID = RUNTIME_CONFIG.target_usb_id
DEVICE_IP = RUNTIME_CONFIG.device_ip
NETNS_NAME = RUNTIME_CONFIG.netns_name
NETNS_ADDRESS = RUNTIME_CONFIG.netns_address
ALLOWED_ROUTE = RUNTIME_CONFIG.allowed_route
WEB_PORT = RUNTIME_CONFIG.web_port
DEVICE_BASE_URL = RUNTIME_CONFIG.device_base_url
DEVICE_REFERER = RUNTIME_CONFIG.device_referer
SMS_URL = RUNTIME_CONFIG.sms_url
DEVICE_LOGIN_URL = RUNTIME_CONFIG.device_login_url
DEVICE_LOGINFO_URL = RUNTIME_CONFIG.device_loginfo_url
SEND_URL = RUNTIME_CONFIG.send_url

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
