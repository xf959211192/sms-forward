"""USB 网卡识别和 sms-test 网络命名空间维护。"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path

from .config import ALLOWED_ROUTE, NETNS_ADDRESS, NETNS_NAME, TARGET_MAC, TARGET_USB_ID

LOGGER = logging.getLogger("sms_forward.namespace")


@dataclass(frozen=True)
class CommandResult:
    returncode: int
    stdout: str
    stderr: str


class CommandRunner:
    def run(self, argv, timeout=10, check=False):
        completed = subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)
        result = CommandResult(completed.returncode, completed.stdout, completed.stderr)
        if check and result.returncode:
            raise RuntimeError(result.stderr.strip() or "命令执行失败")
        return result


@dataclass
class NamespaceState:
    safe: bool = False
    online: bool = False
    ifname: str = ""
    location: str = "not_found"
    namespace_exists: bool = False
    address: str = ""
    routes: list[str] | None = None
    default_route: bool = False
    usb_id: str = "unknown"
    error: str = ""

    def to_dict(self):
        return asdict(self)


class NamespaceManager:
    def __init__(
        self,
        runner=None,
        sys_root=Path("/sys/class/net"),
        usb_root=Path("/sys/bus/usb/devices"),
    ):
        self.runner = runner or CommandRunner()
        self.sys_root = Path(sys_root)
        self.usb_root = Path(usb_root)

    def _run(self, argv, **kwargs):
        return self.runner.run(argv, **kwargs)

    @staticmethod
    def _links(result):
        if result.returncode:
            return []
        return json.loads(result.stdout or "[]")

    def _usb_id(self, ifname):
        device = self.sys_root / ifname / "device"
        try:
            current = device.resolve()
            for parent in [current, *current.parents]:
                vendor, product = parent / "idVendor", parent / "idProduct"
                if vendor.exists() and product.exists():
                    return f"{vendor.read_text().strip()}:{product.read_text().strip()}".lower()
        except OSError:
            pass
        # 网卡移入其他 netns 后会从默认空间的 /sys/class/net 消失；
        # 此时扫描 USB 总线确认目标 USB ID 是否仍然存在，仅作辅助校验。
        try:
            for vendor in self.usb_root.glob("*/idVendor"):
                product = vendor.parent / "idProduct"
                if not product.exists():
                    continue
                usb_id = f"{vendor.read_text().strip()}:{product.read_text().strip()}".lower()
                if usb_id == TARGET_USB_ID:
                    return usb_id
        except OSError:
            pass
        return "unknown"

    def _read_network_state(self, prefix, ifname, state):
        address_result = self._run([*prefix, "ip", "-j", "address", "show", "dev", ifname])
        addresses = []
        if not address_result.returncode:
            for link in json.loads(address_result.stdout or "[]"):
                for item in link.get("addr_info", []):
                    if item.get("family") == "inet":
                        addresses.append(f"{item.get('local')}/{item.get('prefixlen')}")
        routes_result = self._run([*prefix, "ip", "route", "show"])
        state.routes = [route.strip() for route in routes_result.stdout.splitlines() if route.strip()]
        state.address = NETNS_ADDRESS if addresses == [NETNS_ADDRESS] else ""
        state.default_route = any(route.startswith("default") for route in state.routes)
        state.safe = (
            not state.default_route
            and state.address == NETNS_ADDRESS
            and len(state.routes) == 1
            and state.routes[0].startswith(f"{ALLOWED_ROUTE} dev {ifname}")
        )

    def reconcile(self) -> NamespaceState:
        state = NamespaceState(routes=[])
        try:
            ns_list = self._run(["ip", "netns", "list"])
            state.namespace_exists = any(
                line.split()[0] == NETNS_NAME for line in ns_list.stdout.splitlines() if line.strip()
            )
            if not state.namespace_exists:
                self._run(["ip", "netns", "add", NETNS_NAME], check=True)
                state.namespace_exists = True
                LOGGER.info("已创建网络命名空间 %s", NETNS_NAME)
            host = self._links(self._run(["ip", "-j", "link", "show"]))
            inside = self._links(self._run(["ip", "netns", "exec", NETNS_NAME, "ip", "-j", "link", "show"]))
            matches = [("host", link) for link in host if str(link.get("address", "")).lower() == TARGET_MAC]
            matches += [(NETNS_NAME, link) for link in inside if str(link.get("address", "")).lower() == TARGET_MAC]
            if len(matches) != 1:
                state.error = "未发现目标网卡" if not matches else "发现多个相同目标 MAC，拒绝操作"
                if not matches:
                    LOGGER.warning("目标 USB 网卡未发现，MAC=%s", TARGET_MAC)
                else:
                    LOGGER.error("发现多个目标 MAC，拒绝移动任何接口")
                return state
            location, link = matches[0]
            ifname = str(link["ifname"])
            state.online, state.ifname, state.location = True, ifname, location
            state.usb_id = self._usb_id(ifname)
            if location == "host":
                if shutil.which("nmcli"):
                    self._run(["nmcli", "device", "set", ifname, "managed", "no"])
                    self._run(["nmcli", "device", "disconnect", ifname])
                self._run(["ip", "address", "flush", "dev", ifname])
                self._run(["ip", "route", "flush", "dev", ifname])
                self._run(["ip", "link", "set", ifname, "netns", NETNS_NAME], check=True)
                state.location = NETNS_NAME
                LOGGER.info("目标网卡 %s 已移动到 %s", ifname, NETNS_NAME)
            prefix = ["ip", "netns", "exec", NETNS_NAME]
            self._run([*prefix, "ip", "link", "set", "lo", "up"])
            self._run([*prefix, "ip", "link", "set", "dev", ifname, "addrgenmode", "none"])
            self._run([*prefix, "ip", "link", "set", ifname, "up"], check=True)
            self._read_network_state(prefix, ifname, state)
            if state.safe:
                LOGGER.info("目标网卡 %s 网络状态安全，无需重新配置", ifname)
                return state
            self._run([*prefix, "ip", "address", "flush", "dev", ifname])
            self._run([*prefix, "ip", "-6", "address", "flush", "dev", ifname])
            self._run([*prefix, "ip", "-6", "route", "flush", "dev", ifname])
            self._run([*prefix, "ip", "address", "add", NETNS_ADDRESS, "dev", ifname], check=True)
            routes_before = self._run([*prefix, "ip", "route", "show"]).stdout.splitlines()
            for route in routes_before:
                route = route.strip()
                allowed = route.startswith(f"{ALLOWED_ROUTE} dev {ifname}") and " scope link" in route
                if route and not allowed:
                    LOGGER.warning("清除 %s 中的非预期路由：%s", NETNS_NAME, route)
                    self._run([*prefix, "ip", "route", "del", *route.split()])
            self._read_network_state(prefix, ifname, state)
            if not state.safe:
                state.error = "sms-test 地址或路由未收敛到安全状态"
                LOGGER.error("%s：address=%s routes=%s", state.error, state.address, state.routes)
            else:
                LOGGER.info("目标网卡 %s 网络状态安全", ifname)
            return state
        except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
            state.error = str(exc)
            LOGGER.warning("网络命名空间维护失败：%s", state.error)
            return state
