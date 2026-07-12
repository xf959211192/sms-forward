from pathlib import Path

from app.app import create_app
from app.database import Database


def test_web_pages_and_secret_hiding(tmp_path):
    db = Database(tmp_path / "web.db")
    db.save_mail_settings({"sender": "a@qq.com", "smtp_secret": "超级秘密授权码"})
    app = create_app(database=db, start_worker=False)
    app.config.update(TESTING=True)
    client = app.test_client()
    for path in ["/", "/settings/mail", "/settings/sms", "/messages", "/logs"]:
        response = client.get(path)
        assert response.status_code == 200
        assert "超级秘密授权码" not in response.get_data(as_text=True)
    assert client.get("/api/status").status_code == 200


def test_state_changes_require_csrf(tmp_path):
    app = create_app(database=Database(tmp_path / "csrf.db"), start_worker=False)
    app.config.update(TESTING=True)
    assert app.test_client().post("/api/worker/start").status_code == 400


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
    assert "./data:/app/data" in text
    assert "./logs:/app/logs" in text


def test_no_system_level_installation_files():
    forbidden = {"systemd", "crontab", "cron.d", "qinglong"}
    paths = {part.lower() for path in Path(".").rglob("*") for part in path.parts if ".git" not in path.parts}
    assert forbidden.isdisjoint(paths)
