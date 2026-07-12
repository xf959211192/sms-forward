import re
from pathlib import Path
from threading import Thread
from urllib.request import urlopen

from werkzeug.serving import make_server

from app.app import create_app
from app.database import Database


def test_web_pages_and_secret_hiding(tmp_path):
    db = Database(tmp_path / "web.db")
    db.save_mail_settings({"sender": "a@qq.com", "smtp_secret": "超级秘密授权码"})
    db.save_device_password("设备后台密码明文")
    db.set_state("sms_api_ok", "1")
    app = create_app(database=db, start_worker=False)
    app.config.update(TESTING=True)
    client = app.test_client()
    for path in ["/", "/settings/mail", "/settings/sms", "/messages", "/logs"]:
        response = client.get(path)
        assert response.status_code == 200
        assert "超级秘密授权码" not in response.get_data(as_text=True)
        assert "设备后台密码明文" not in response.get_data(as_text=True)
    assert client.get("/api/status").status_code == 200
    dashboard = client.get("/").get_data(as_text=True)
    assert "短信接口" in dashboard
    assert "正常" in dashboard
    assert "自动转发" in dashboard


def test_state_changes_require_csrf(tmp_path):
    app = create_app(database=Database(tmp_path / "csrf.db"), start_worker=False)
    app.config.update(TESTING=True)
    assert app.test_client().post("/api/worker/start").status_code == 400


def test_send_sms_page_requires_enable_confirmation_and_one_time_token(tmp_path):
    db = Database(tmp_path / "send.db")
    app = create_app(database=db, start_worker=False)
    app.config.update(TESTING=True)
    client = app.test_client()
    response = client.get("/send")
    assert response.status_code == 200
    assert "单条短信发送" in response.get_data(as_text=True)
    with client.session_transaction() as session:
        csrf = session["csrf_token"]
        send_token = session["sms_send_token"]
    disabled = client.post(
        "/send",
        data={
            "csrf_token": csrf,
            "request_token": send_token,
            "recipient": "10086",
            "content": "测试",
            "confirm_send": "1",
        },
    )
    assert disabled.status_code == 403
    db.save_settings({"enable_sms_send": "1"})
    response = client.get("/send")
    with client.session_transaction() as session:
        csrf = session["csrf_token"]
        send_token = session["sms_send_token"]
    missing_confirmation = client.post(
        "/send",
        data={
            "csrf_token": csrf,
            "request_token": send_token,
            "recipient": "10086",
            "content": "测试",
        },
    )
    assert missing_confirmation.status_code == 400
    sent = client.post(
        "/send",
        data={
            "csrf_token": csrf,
            "request_token": send_token,
            "recipient": "10086",
            "content": "测试",
            "confirm_send": "1",
        },
    )
    assert sent.status_code == 302
    assert re.search(r"/outbound/\d+$", sent.headers["Location"])
    assert len(db.list_outbound()) == 1
    duplicate = client.post(
        "/send",
        data={
            "csrf_token": csrf,
            "request_token": send_token,
            "recipient": "10086",
            "content": "测试",
            "confirm_send": "1",
        },
    )
    assert duplicate.status_code == 400
    assert len(db.list_outbound()) == 1


def test_send_sms_rejects_invalid_number_as_bad_request(tmp_path):
    db = Database(tmp_path / "invalid-send.db")
    db.save_settings({"enable_sms_send": "1"})
    app = create_app(database=db, start_worker=False)
    app.config.update(TESTING=True)
    client = app.test_client()
    client.get("/send")
    with client.session_transaction() as session:
        csrf = session["csrf_token"]
        token = session["sms_send_token"]
    response = client.post(
        "/send",
        data={
            "csrf_token": csrf,
            "request_token": token,
            "recipient": "10086,10010",
            "content": "危险输入",
            "confirm_send": "1",
        },
    )
    assert response.status_code == 400
    assert db.list_outbound() == []


def test_real_http_server_returns_200(tmp_path):
    app = create_app(database=Database(tmp_path / "http.db"), start_worker=False)
    server = make_server("127.0.0.1", 0, app)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        with urlopen(f"http://127.0.0.1:{server.server_port}/api/status", timeout=5) as response:
            assert response.status == 200
    finally:
        server.shutdown()
        thread.join(timeout=5)


def test_test_mail_endpoint_uses_configured_mailer(tmp_path):
    db = Database(tmp_path / "mail.db")
    db.save_mail_settings({"sender": "a@qq.com", "recipient": "b@qq.com", "smtp_secret": "x"})
    app = create_app(database=db, start_worker=False)
    app.config.update(TESTING=True)
    sent = []
    app.extensions["worker"].mailer.send = lambda settings, message: sent.append(message["id"])
    client = app.test_client()
    client.get("/settings/mail")
    with client.session_transaction() as session:
        token = session["csrf_token"]
    response = client.post("/api/mail/test", headers={"X-CSRF-Token": token})
    assert response.status_code == 200
    assert sent == ["test"]


def test_compose_contract():
    text = Path("compose.yaml").read_text(encoding="utf-8")
    assert "privileged: true" in text
    assert "network_mode: host" in text
    assert "ports:" not in text
    assert "/var/run/netns:/var/run/netns" in text
    assert "/sys:/sys:ro" in text
    assert "./data:/app/data" in text
    assert "./logs:/app/logs" in text
    for variable in ["TARGET_MAC", "TARGET_USB_ID", "DEVICE_IP", "NETNS_NAME", "NETNS_ADDRESS", "WEB_PORT"]:
        assert f"{variable}: ${{{variable}:-" in text
    assert "$${WEB_PORT:-18083}" in text
    entrypoint = Path("scripts/entrypoint.sh").read_text(encoding="utf-8")
    assert "--workers 1" in entrypoint
    assert "--threads 4" in entrypoint
    assert '0.0.0.0:${WEB_PORT}' in entrypoint
    assert b"\r\n" not in Path("scripts/entrypoint.sh").read_bytes()


def test_example_environment_is_complete_and_private_environment_is_ignored():
    example = Path(".env.example").read_text(encoding="utf-8")
    ignored = Path(".gitignore").read_text(encoding="utf-8").splitlines()
    for variable in ["TARGET_MAC", "TARGET_USB_ID", "DEVICE_IP", "NETNS_NAME", "NETNS_ADDRESS", "WEB_PORT", "TZ"]:
        assert f"{variable}=" in example
    assert ".env" in ignored
    assert "PASSWORD=" not in example
    assert "SECRET=" not in example


def test_nas_validator_uses_deployment_configuration():
    script = Path("scripts/validate-nas.sh").read_text(encoding="utf-8")
    for command in [
        "docker compose build",
        "docker compose up -d",
        "docker compose ps",
        'http://127.0.0.1:${WEB_PORT}/api/status',
        'ip netns exec "$NETNS_NAME" ip -4 address',
        'ip netns exec "$NETNS_NAME" ip -4 route',
        "docker compose logs",
    ]:
        assert command in script
    for variable in ["TARGET_MAC", "DEVICE_IP", "NETNS_NAME", "NETNS_ADDRESS", "WEB_PORT", "ALLOWED_ROUTE"]:
        assert variable in script
    assert "/tmp/" not in script
    assert "sms_api_ok" in script
    assert "outbound_messages" in script
    assert "enable_sms_send" in script


def test_readme_documents_single_send_safety():
    text = Path("README.md").read_text(encoding="utf-8")
    for phrase in ["单条短信发送", "默认关闭", "每分钟最多 3 条", "不提供群发"]:
        assert phrase in text


def test_send_sms_javascript_requires_final_preview_confirmation():
    script = Path("app/static/app.js").read_text(encoding="utf-8")
    assert "send-sms-form" in script
    assert "window.confirm" in script


def test_gunicorn_hook_starts_exact_application_worker():
    import importlib.util

    spec = importlib.util.spec_from_file_location("gunicorn_config", "app/gunicorn.conf.py")
    config = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(config)
    starts = []
    fake = type(
        "GunicornWorker",
        (),
        {
            "wsgi": type(
                "Wsgi", (), {"extensions": {"worker": type("W", (), {"start": lambda self: starts.append(1)})()}}
            )()
        },
    )()
    config.post_worker_init(fake)
    assert starts == [1]


def test_no_system_level_installation_files():
    forbidden = {"systemd", "crontab", "cron.d", "qinglong"}
    paths = {part.lower() for path in Path(".").rglob("*") for part in path.parts if ".git" not in path.parts}
    assert forbidden.isdisjoint(paths)
