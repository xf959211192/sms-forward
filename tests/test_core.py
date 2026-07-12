import json
from pathlib import Path

import pytest

from app.config import DEFAULT_SETTINGS, load_runtime_config, mask_number, redact
from app.database import Database
from app.mailer import Mailer, probe_smtp_egress
from app.namespace_manager import CommandResult, NamespaceManager
from app.sms_reader import DeviceAuthenticationRequired, SmsReader, decode_ucs2, parse_sms_date
from app.sms_sender import SmsSender, SmsSendError, validate_content, validate_recipient
from app.worker import Worker


@pytest.fixture
def db(tmp_path):
    return Database(tmp_path / "sms.db")


def sample_sms(sms_id="24"):
    return {
        "id": sms_id,
        "number": "10694353402459792",
        "content": "【网易】欢迎使用",
        "raw_content": "30107F51661330116B228FCE4F7F7528",
        "raw_date": "26,07,12,14,00,31,+32",
        "local_date": "2026-07-12 14:00:31",
        "timezone_raw": "+32",
        "tag": "0",
        "kind": "received",
    }


def test_config_mask_and_redact():
    assert DEFAULT_SETTINGS["poll_interval"] == "10"
    assert mask_number("10694353402459792") == "1069*********9792"
    assert "secret" not in redact("password=secret", ["secret"])


def test_runtime_config_uses_safe_defaults():
    config = load_runtime_config({})
    assert config.target_mac == "34:4b:50:00:00:00"
    assert config.target_usb_id == "19d2:0581"
    assert config.device_ip == "192.168.0.1"
    assert config.netns_address == "192.168.0.101/24"
    assert config.allowed_route == "192.168.0.0/24"
    assert config.web_port == 18083
    assert config.sms_url.startswith("http://192.168.0.1/")


def test_runtime_config_accepts_custom_device_network():
    config = load_runtime_config(
        {
            "TARGET_MAC": "AA-BB-CC-DD-EE-FF",
            "TARGET_USB_ID": "abcd:1234",
            "DEVICE_IP": "10.20.30.1",
            "NETNS_NAME": "my-sms",
            "NETNS_ADDRESS": "10.20.30.99/24",
            "WEB_PORT": "28083",
        }
    )
    assert config.target_mac == "aa:bb:cc:dd:ee:ff"
    assert config.target_usb_id == "abcd:1234"
    assert config.device_ip == "10.20.30.1"
    assert config.allowed_route == "10.20.30.0/24"
    assert config.device_referer == "http://10.20.30.1/index.html"
    assert config.web_port == 28083


@pytest.mark.parametrize(
    ("values", "message"),
    [
        ({"TARGET_MAC": "not-a-mac"}, "TARGET_MAC"),
        ({"TARGET_USB_ID": "19d2"}, "TARGET_USB_ID"),
        ({"DEVICE_IP": "999.1.1.1"}, "DEVICE_IP"),
        ({"NETNS_ADDRESS": "192.168.0.0/24"}, "NETNS_ADDRESS"),
        ({"DEVICE_IP": "10.0.0.1"}, "同一网段"),
        ({"NETNS_NAME": "sms test"}, "NETNS_NAME"),
        ({"WEB_PORT": "70000"}, "WEB_PORT"),
    ],
)
def test_runtime_config_rejects_unsafe_values(values, message):
    with pytest.raises(ValueError, match=message):
        load_runtime_config(values)


def test_database_baseline_is_atomic_and_unique(db):
    db.import_baseline([sample_sms()])
    db.import_baseline([sample_sms()])
    assert db.get_state("baseline_complete") == "1"
    assert db.stats()["total"] == 1
    assert db.get_message("24")["status"] == "historical"


def test_blank_secret_keeps_previous_and_public_view_hides_it(db):
    db.save_mail_settings({"sender": "a@qq.com", "smtp_secret": "secret"})
    db.save_mail_settings({"sender": "b@qq.com", "smtp_secret": ""})
    assert db.get_mail_settings(include_secret=True)["smtp_secret"] == "secret"
    public = db.get_mail_settings()
    assert public["secret_configured"] is True
    assert "smtp_secret" not in public
    db.save_device_password("设备密码")
    db.save_device_password("")
    assert db.get_settings(include_secret=True)["device_password"] == "设备密码"
    assert "device_password" not in db.get_settings()


def test_decode_and_parse_date():
    assert decode_ucs2("30107F51661330116B228FCE4F7F7528") == "【网易】欢迎使用"
    parsed = parse_sms_date("26,07,12,14,00,31,+32")
    assert parsed.local == "2026-07-12 14:00:31"
    assert parsed.timezone_raw == "+32"


class FakeRunner:
    def __init__(self, responses=None):
        self.calls = []
        self.responses = list(responses or [])

    def run(self, argv, timeout=10, check=False):
        self.calls.append(list(argv))
        if self.responses:
            return self.responses.pop(0)
        return CommandResult(0, "", "")


def test_reader_always_uses_sms_namespace():
    payload = json.dumps({"messages": []})
    runner = FakeRunner([CommandResult(0, payload, "")])
    assert SmsReader(runner).fetch() == []
    assert runner.calls[0][:4] == ["ip", "netns", "exec", "sms-test"]


def test_reader_logs_decode_error_without_sms_body(caplog):
    payload = json.dumps(
        {
            "messages": [
                {
                    "id": "9",
                    "number": "10086",
                    "content": "这不是十六进制",
                    "date": "26,07,12,14,00,31,+32",
                    "tag": "0",
                }
            ]
        }
    )
    caplog.set_level("INFO")
    SmsReader(FakeRunner([CommandResult(0, payload, "")])).fetch()
    assert "短信 9 解码失败" in caplog.text
    assert "这不是十六进制" not in caplog.text


def test_reader_classifies_device_sent_message_without_forwarding_kind():
    payload = json.dumps(
        {
            "messages": [
                {
                    "id": "27",
                    "number": "10086",
                    "content": "003100320033",
                    "date": "26,07,12,19,58,33,+12",
                    "tag": "2",
                }
            ]
        }
    )
    message = SmsReader(FakeRunner([CommandResult(0, payload, "")])).fetch()[0]
    assert message["kind"] == "device_sent"
    assert message["content"] == "123"


def test_reader_requires_device_password_when_modem_is_logged_out(tmp_path):
    reader = SmsReader(
        FakeRunner([CommandResult(0, json.dumps({"loginfo": ""}), "")]),
        settings_provider=lambda: {"device_password": ""},
        cookie_path=tmp_path / "device.cookies",
    )
    with pytest.raises(DeviceAuthenticationRequired):
        reader.fetch()


def test_reader_logs_in_without_exposing_plain_device_password(tmp_path):
    runner = FakeRunner(
        [
            CommandResult(0, json.dumps({"loginfo": ""}), ""),
            CommandResult(0, json.dumps({"result": "0"}), ""),
            CommandResult(0, json.dumps({"messages": []}), ""),
        ]
    )
    reader = SmsReader(
        runner,
        settings_provider=lambda: {"device_password": "设备密码"},
        cookie_path=tmp_path / "device.cookies",
    )
    assert reader.fetch() == []
    login_call = runner.calls[1]
    assert "goformId=LOGIN" in login_call
    assert "设备密码" not in " ".join(login_call)
    assert "--cookie-jar" in login_call


def test_namespace_manager_uses_exact_mac_and_removes_default(tmp_path):
    host = json.dumps(
        [
            {"ifname": "enx9", "address": "34:4b:50:00:00:00"},
            {"ifname": "enx10", "address": "00:11:22:33:44:55"},
        ]
    )
    ns = json.dumps([{"ifname": "lo", "address": "00:00:00:00:00:00"}])

    class RuleRunner(FakeRunner):
        def __init__(self):
            super().__init__()
            self.route_reads = 0

        def run(self, argv, timeout=10, check=False):
            self.calls.append(list(argv))
            if argv == ["ip", "netns", "list"]:
                return CommandResult(0, "sms-test\n", "")
            if argv == ["ip", "-j", "link", "show"]:
                return CommandResult(0, host, "")
            if argv[-4:] == ["ip", "-j", "link", "show"]:
                return CommandResult(0, ns, "")
            if argv[-2:] == ["route", "show"]:
                self.route_reads += 1
                routes = (
                    "default via 192.168.0.1 dev enx9\n192.168.0.0/24 dev enx9 scope link"
                    if self.route_reads <= 2
                    else "192.168.0.0/24 dev enx9 scope link"
                )
                return CommandResult(0, routes, "")
            if "address" in argv and "show" in argv:
                return CommandResult(
                    0,
                    '[{"addr_info":[{"family":"inet","local":"192.168.0.101","prefixlen":24}]}]',
                    "",
                )
            return CommandResult(0, "", "")

    usb = tmp_path / "1-1"
    usb.mkdir()
    (usb / "idVendor").write_text("19d2\n", encoding="ascii")
    (usb / "idProduct").write_text("0581\n", encoding="ascii")
    runner = RuleRunner()
    state = NamespaceManager(
        runner=runner,
        sys_root=Path("Z:/missing"),
        usb_root=tmp_path,
    ).reconcile()
    assert state.safe is True
    assert state.ifname == "enx9"
    assert state.usb_id == "19d2:0581"
    assert any("route" in call and "del" in call and "default" in call for call in runner.calls)
    assert not any("enx10" in call for call in runner.calls)
    assert any(call[-6:] == ["link", "set", "dev", "enx9", "addrgenmode", "none"] for call in runner.calls)
    assert any("-6" in call and "address" in call and "flush" in call for call in runner.calls)


def test_namespace_manager_never_moves_ambiguous_mac():
    duplicated = json.dumps(
        [
            {"ifname": "usb0", "address": "34:4b:50:00:00:00"},
            {"ifname": "usb1", "address": "34:4b:50:00:00:00"},
        ]
    )

    class AmbiguousRunner(FakeRunner):
        def run(self, argv, timeout=10, check=False):
            self.calls.append(list(argv))
            if argv == ["ip", "netns", "list"]:
                return CommandResult(0, "sms-test\n", "")
            if argv == ["ip", "-j", "link", "show"]:
                return CommandResult(0, duplicated, "")
            if argv[-4:] == ["ip", "-j", "link", "show"]:
                return CommandResult(0, "[]", "")
            return CommandResult(0, "", "")

    runner = AmbiguousRunner()
    state = NamespaceManager(runner=runner).reconcile()
    assert state.safe is False
    assert "多个" in state.error
    assert not any("set" in call and "netns" in call for call in runner.calls)


def test_namespace_manager_logs_device_absence(caplog):
    class MissingRunner(FakeRunner):
        def run(self, argv, timeout=10, check=False):
            self.calls.append(list(argv))
            if argv == ["ip", "netns", "list"]:
                return CommandResult(0, "sms-test\n", "")
            if "-j" in argv and "link" in argv:
                return CommandResult(0, "[]", "")
            return CommandResult(0, "", "")

    caplog.set_level("INFO")
    NamespaceManager(runner=MissingRunner()).reconcile()
    assert "目标 USB 网卡未发现" in caplog.text


def test_namespace_manager_does_not_reconfigure_already_safe_interface():
    target = json.dumps([{"ifname": "usb9", "address": "34:4b:50:00:00:00"}])
    safe_address = json.dumps(
        [
            {
                "ifname": "usb9",
                "addr_info": [{"family": "inet", "local": "192.168.0.101", "prefixlen": 24}],
            }
        ]
    )

    class SafeRunner(FakeRunner):
        def run(self, argv, timeout=10, check=False):
            self.calls.append(list(argv))
            if argv == ["ip", "netns", "list"]:
                return CommandResult(0, "sms-test\n", "")
            if argv == ["ip", "-j", "link", "show"]:
                return CommandResult(0, "[]", "")
            if argv[-4:] == ["ip", "-j", "link", "show"]:
                return CommandResult(0, target, "")
            if argv[-4:] == ["address", "show", "dev", "usb9"]:
                return CommandResult(0, safe_address, "")
            if argv[-2:] == ["route", "show"]:
                return CommandResult(
                    0,
                    "192.168.0.0/24 dev usb9 proto kernel scope link src 192.168.0.101\n",
                    "",
                )
            return CommandResult(0, "", "")

    runner = SafeRunner()
    state = NamespaceManager(runner=runner).reconcile()
    assert state.safe is True
    assert not any("flush" in call for call in runner.calls)
    assert not any("address" in call and "add" in call for call in runner.calls)


class ReaderStub:
    def __init__(self, batches):
        self.batches = list(batches)

    def fetch(self):
        return self.batches.pop(0)


class NamespaceStub:
    def reconcile(self):
        return type("State", (), {"safe": True, "to_dict": lambda self: {"safe": True}})()


class MailerStub:
    def __init__(self):
        self.sent = []

    def configured(self, settings):
        return bool(settings.get("smtp_secret"))

    def send(self, settings, message):
        self.sent.append(message["id"])


class SmsSenderStub:
    def __init__(self, error=None):
        self.sent = []
        self.error = error

    def send(self, recipient, content):
        self.sent.append((recipient, content))
        if self.error:
            raise self.error
        return "success"


def test_worker_baseline_then_new_sms_and_no_duplicate(db):
    mailer = MailerStub()
    db.save_mail_settings({"sender": "a@qq.com", "recipient": "b@qq.com", "smtp_secret": "x"})
    db.save_settings({"auto_forward": "1"})
    worker = Worker(
        db, NamespaceStub(), ReaderStub([[sample_sms()], [sample_sms(), sample_sms("25")], [sample_sms("25")]]), mailer
    )
    worker.run_once()
    assert mailer.sent == []
    worker.run_once()
    worker.run_once()
    assert mailer.sent == ["25"]
    assert db.get_message("25")["status"] == "forwarded"


def test_import_new_returns_only_new_count(db):
    db.import_baseline([sample_sms()])
    assert db.import_new([sample_sms(), sample_sms("25")]) == 1
    assert db.import_new([sample_sms("25")]) == 0


def test_device_sent_message_is_saved_but_never_queued_for_email(db):
    db.import_baseline([])
    sent = sample_sms("27")
    sent["kind"] = "device_sent"
    db.import_new([sent])
    assert db.get_message("27")["status"] == "device_sent"
    assert db.pending_messages() == []


def test_outbound_token_is_unique_and_state_is_persistent(db):
    first = db.create_outbound("token-1", "+8613800138000", "测试短信")
    second = db.create_outbound("token-1", "+8613800138000", "测试短信")
    assert first == second
    claimed = db.claim_outbound()
    assert claimed["id"] == first
    assert claimed["status"] == "sending"
    db.mark_outbound_sent(first, "success")
    assert db.get_outbound(first)["status"] == "sent"
    assert db.outbound_attempts_last_minute() == 1


def test_outbound_failure_is_not_automatically_requeued(db):
    task_id = db.create_outbound("token-fail", "10086", "失败测试")
    db.claim_outbound()
    db.mark_outbound_failed(task_id, "设备未确认")
    assert db.get_outbound(task_id)["status"] == "failed"
    assert db.claim_outbound() is None


def test_outbound_sending_task_becomes_failed_after_restart(tmp_path):
    path = tmp_path / "restart.db"
    first = Database(path)
    task_id = first.create_outbound("restart-token", "10086", "可能已发送")
    first.claim_outbound()
    restarted = Database(path)
    task = restarted.get_outbound(task_id)
    assert task["status"] == "failed"
    assert "重启" in task["last_error"]
    assert restarted.claim_outbound() is None


@pytest.mark.parametrize("number", ["10086", "+8613800138000", "95588"])
def test_validate_recipient_accepts_single_normal_number(number):
    assert validate_recipient(number) == number


@pytest.mark.parametrize("number", ["", "12", "138 0013 8000", "10086,10010", "+12+34", "1" * 21])
def test_validate_recipient_rejects_unsafe_number(number):
    with pytest.raises(ValueError):
        validate_recipient(number)


def test_validate_content_enforces_unicode_length():
    assert validate_content("  测试短信  ") == "测试短信"
    with pytest.raises(ValueError):
        validate_content("")
    with pytest.raises(ValueError):
        validate_content("测" * 501)


def test_sms_sender_uses_netns_and_only_send_sms_command():
    runner = FakeRunner([CommandResult(0, json.dumps({"result": "success"}), "")])
    authenticated = []
    sender = SmsSender(runner, authenticator=lambda: authenticated.append(True))
    assert sender.send("10086", "测试短信") == "success"
    call = runner.calls[0]
    assert call[:4] == ["ip", "netns", "exec", "sms-test"]
    assert "goformId=SEND_SMS" in call
    assert "Number=10086" in call
    assert "MessageBody=6D4B8BD577ED4FE1" in call
    assert "测试短信" not in " ".join(call)
    assert authenticated == [True]


def test_sms_sender_encodes_ascii_as_utf16be_hex():
    runner = FakeRunner([CommandResult(0, json.dumps({"result": "success"}), "")])
    SmsSender(runner, authenticator=lambda: None).send("10086", "123")
    assert "MessageBody=003100320033" in runner.calls[0]


def test_sms_sender_rejects_unconfirmed_device_result():
    runner = FakeRunner([CommandResult(0, json.dumps({"result": "unknown"}), "")])
    with pytest.raises(SmsSendError):
        SmsSender(runner, authenticator=lambda: None).send("10086", "测试")


def test_worker_does_not_send_without_smtp(db):
    mailer = MailerStub()
    worker = Worker(db, NamespaceStub(), ReaderStub([[], [sample_sms("25")]]), mailer)
    worker.run_once()
    worker.run_once()
    assert mailer.sent == []
    assert db.get_message("25")["status"] == "pending"


def test_worker_start_is_idempotent(db, monkeypatch):
    starts = []

    class ThreadStub:
        def __init__(self, **kwargs):
            self.alive = False

        def start(self):
            self.alive = True
            starts.append(1)

        def is_alive(self):
            return self.alive

    monkeypatch.setattr("app.worker.threading.Thread", ThreadStub)
    worker = Worker(db, NamespaceStub(), ReaderStub([]), MailerStub())
    assert worker.start() is True
    assert worker.start() is False
    assert starts == [1]


def test_worker_redacts_secret_from_failure_state(db):
    class BrokenNamespace:
        def reconcile(self):
            raise RuntimeError("password=my-secret")

    db.save_mail_settings({"smtp_secret": "my-secret"})
    worker = Worker(db, BrokenNamespace(), ReaderStub([]), MailerStub())
    worker.run_once()
    assert "my-secret" not in db.get_state("last_error")


def test_worker_sends_only_one_enabled_outbound_per_run(db):
    sender = SmsSenderStub()
    db.import_baseline([])
    db.save_settings({"enable_sms_send": "1"})
    first = db.create_outbound("send-1", "10086", "第一条")
    second = db.create_outbound("send-2", "10010", "第二条")
    worker = Worker(db, NamespaceStub(), ReaderStub([[]]), MailerStub(), sender)
    worker.run_once()
    assert sender.sent == [("10086", "第一条")]
    assert db.get_outbound(first)["status"] == "sent"
    assert db.get_outbound(second)["status"] == "pending"


def test_worker_outbound_log_masks_number_and_body(db, caplog):
    sender = SmsSenderStub()
    db.import_baseline([])
    db.save_settings({"enable_sms_send": "1"})
    db.create_outbound("masked-log", "13800138000", "正文绝不能进入日志")
    caplog.set_level("INFO")
    Worker(db, NamespaceStub(), ReaderStub([[]]), MailerStub(), sender).run_once()
    assert "13800138000" not in caplog.text
    assert "正文绝不能进入日志" not in caplog.text
    assert "1380***8000" in caplog.text


def test_worker_does_not_send_outbound_when_disabled(db):
    sender = SmsSenderStub()
    db.import_baseline([])
    db.create_outbound("disabled", "10086", "不会发送")
    Worker(db, NamespaceStub(), ReaderStub([[]]), MailerStub(), sender).run_once()
    assert sender.sent == []


def test_worker_does_not_send_outbound_when_rate_limited(db):
    sender = SmsSenderStub()
    db.import_baseline([])
    db.save_settings({"enable_sms_send": "1"})
    for index in range(3):
        task_id = db.create_outbound(f"old-{index}", "10010", "已尝试")
        db.claim_outbound()
        db.mark_outbound_failed(task_id, "失败")
    Worker(db, NamespaceStub(), ReaderStub([[]]), MailerStub(), sender).run_once()
    assert sender.sent == []


def test_mailer_uses_direct_smtp_and_utf8():
    events = {}

    class SMTP:
        def __init__(self, host, port, timeout, context):
            events.update(host=host, port=port)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return None

        def login(self, sender, secret):
            events["login"] = (sender, secret)

        def send_message(self, message):
            events["body"] = message.get_content()

    Mailer(smtp_factory=SMTP).send(
        {
            "smtp_host": "smtp.qq.com",
            "smtp_port": "465",
            "sender": "a@qq.com",
            "recipient": "b@qq.com",
            "smtp_secret": "x",
            "subject_prefix": "[短信转发]",
        },
        sample_sms(),
    )
    assert events["host"] == "smtp.qq.com"
    assert "【网易】欢迎使用" in events["body"]


def test_probe_smtp_egress_does_not_use_netns(monkeypatch):
    monkeypatch.setattr("socket.getaddrinfo", lambda *a, **k: [(None, None, None, None, ("1.2.3.4", 0))])
    runner = FakeRunner([CommandResult(0, "1.2.3.4 via 10.0.0.1 dev eth0 src 10.0.0.2", "")])
    result = probe_smtp_egress("smtp.qq.com", runner)
    assert runner.calls[0][:3] == ["ip", "route", "get"]
    assert result["interface"] == "eth0"
