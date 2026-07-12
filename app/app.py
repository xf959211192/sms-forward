"""Flask Web 应用入口。"""

from __future__ import annotations

import logging
import os
import secrets
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from flask import Flask, abort, flash, jsonify, redirect, render_template, request, session, url_for

from .config import mask_number, normalize_sms_settings
from .database import Database
from .mailer import Mailer, probe_smtp_egress
from .namespace_manager import CommandRunner, NamespaceManager
from .sms_reader import SmsReader
from .sms_sender import SmsSender, validate_content, validate_recipient
from .worker import Worker


def _configure_logging(log_dir):
    Path(log_dir).mkdir(parents=True, exist_ok=True)
    root = logging.getLogger()
    if not any(isinstance(h, RotatingFileHandler) for h in root.handlers):
        handler = RotatingFileHandler(
            Path(log_dir) / "sms-forward.log", maxBytes=2_000_000, backupCount=5, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        root.addHandler(handler)
        root.setLevel(logging.INFO)
    if not any(getattr(handler, "sms_forward_console", False) for handler in root.handlers):
        console = logging.StreamHandler(sys.stdout)
        console.sms_forward_console = True
        console.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s"))
        root.addHandler(console)


def create_app(database=None, start_worker=False):
    app = Flask(__name__)
    app.config.update(SECRET_KEY=os.environ.get("FLASK_SECRET_KEY", secrets.token_hex(32)), JSON_AS_ASCII=False)
    data_dir = Path(os.environ.get("DATA_DIR", "/app/data" if Path("/app").exists() else "data"))
    log_dir = Path(os.environ.get("LOG_DIR", "/app/logs" if Path("/app").exists() else "logs"))
    _configure_logging(log_dir)
    db = database or Database(data_dir / "sms-forward.db")
    runner = CommandRunner()
    namespace = NamespaceManager(runner)
    sms_reader = SmsReader(
        runner,
        settings_provider=lambda: db.get_settings(include_secret=True),
        cookie_path=data_dir / "device.cookies",
    )
    worker = Worker(db, namespace, sms_reader, Mailer(), SmsSender(runner, sms_reader.ensure_authenticated))
    app.extensions.update(database=db, worker=worker, runner=runner)

    @app.before_request
    def ensure_csrf():
        session.setdefault("csrf_token", secrets.token_urlsafe(24))
        if request.method == "POST":
            token = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
            if not secrets.compare_digest(token or "", session["csrf_token"]):
                abort(400, "CSRF 校验失败")

    @app.context_processor
    def helpers():
        return {"csrf_token": lambda: session["csrf_token"], "mask_number": mask_number}

    @app.get("/")
    def dashboard():
        settings = db.get_settings()
        state = db.all_state()
        network = state.get("network", {}) if isinstance(state.get("network", {}), dict) else {}
        egress = probe_smtp_egress(settings.get("smtp_host", "smtp.qq.com"), runner)
        return render_template(
            "status.html",
            state=state,
            network=network,
            egress=egress,
            stats=db.stats(),
            mail=db.get_mail_settings(),
            settings=settings,
        )

    @app.route("/settings/mail", methods=["GET", "POST"])
    def mail_settings():
        if request.method == "POST":
            db.save_mail_settings(
                {
                    key: request.form.get(key, "")
                    for key in (
                        "smtp_provider",
                        "smtp_host",
                        "smtp_port",
                        "smtp_ssl",
                        "sender",
                        "recipient",
                        "subject_prefix",
                        "smtp_secret",
                    )
                }
            )
            flash("邮箱设置已保存")
            return redirect(url_for("mail_settings"))
        return render_template("mail_settings.html", settings=db.get_mail_settings())

    @app.route("/settings/sms", methods=["GET", "POST"])
    def sms_settings():
        if request.method == "POST":
            db.save_device_password(request.form.get("device_password", ""))
            values = normalize_sms_settings(
                {
                    key: request.form.get(key, "")
                    for key in (
                        "poll_interval",
                        "retry_count",
                        "auto_forward",
                        "show_full_number",
                        "allow_manual_history",
                        "enable_sms_send",
                    )
                }
            )
            db.save_settings(values)
            flash("短信设置已保存")
            return redirect(url_for("sms_settings"))
        settings = db.get_settings()
        settings["device_password_configured"] = bool(db.get_settings(include_secret=True).get("device_password"))
        return render_template("sms_settings.html", settings=settings)

    @app.route("/send", methods=["GET", "POST"])
    def send_sms():
        settings = db.get_settings()
        if request.method == "POST":
            if settings.get("enable_sms_send") != "1":
                abort(403, "短信发送功能尚未启用")
            if request.form.get("confirm_send") != "1":
                abort(400, "必须明确确认发送")
            token = request.form.get("request_token", "")
            if not token or not secrets.compare_digest(token, session.get("sms_send_token", "")):
                abort(400, "发送令牌无效或已使用")
            try:
                recipient = validate_recipient(request.form.get("recipient", ""))
                content = validate_content(request.form.get("content", ""))
            except ValueError as exc:
                abort(400, str(exc))
            session.pop("sms_send_token", None)
            task_id = db.create_outbound(token, recipient, content)
            worker.trigger()
            return redirect(url_for("outbound_detail", task_id=task_id))
        session["sms_send_token"] = secrets.token_urlsafe(24)
        return render_template(
            "send_sms.html",
            settings=settings,
            records=db.list_outbound(),
            request_token=session["sms_send_token"],
        )

    @app.get("/outbound/<int:task_id>")
    def outbound_detail(task_id):
        task = db.get_outbound(task_id)
        if not task:
            abort(404)
        return render_template("outbound_detail.html", task=task, settings=db.get_settings())

    @app.get("/messages")
    def messages():
        query = request.args.get("q", "").strip()
        page = max(1, request.args.get("page", 1, type=int))
        rows, total = db.list_messages(query, page)
        return render_template(
            "messages.html", messages=rows, total=total, page=page, query=query, settings=db.get_settings()
        )

    @app.get("/messages/<sms_id>")
    def message_detail(sms_id):
        message = db.get_message(sms_id)
        if not message:
            abort(404)
        return render_template("message_detail.html", message=message, settings=db.get_settings())

    @app.post("/messages/<sms_id>/retry")
    def retry_message(sms_id):
        db.queue_message(sms_id)
        worker.trigger()
        return redirect(url_for("messages"))

    @app.post("/messages/<sms_id>/forward")
    def forward_message(sms_id):
        worker.manual_forward(sms_id)
        return redirect(url_for("message_detail", sms_id=sms_id))

    @app.get("/logs")
    def logs():
        path = log_dir / "sms-forward.log"
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()[-300:] if path.exists() else []
        return render_template("logs.html", lines=lines)

    @app.get("/api/status")
    def api_status():
        return jsonify(
            state=db.all_state(), stats=db.stats(), mail=db.get_mail_settings(), worker_running=worker.running
        )

    @app.get("/api/settings/mail")
    def api_mail_settings():
        return jsonify(db.get_mail_settings())

    @app.post("/api/mail/test")
    def test_mail():
        from datetime import datetime

        settings = db.get_mail_settings(include_secret=True)
        if not worker.mailer.configured(settings):
            return jsonify(ok=False, error="SMTP 配置不完整"), 400
        worker.mailer.send(
            settings,
            {
                "id": "test",
                "number": "测试邮件",
                "local_date": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "content": "短信转发服务测试邮件发送成功。",
            },
        )
        return jsonify(ok=True)

    @app.post("/api/worker/start")
    def start_worker_api():
        db.save_settings({"auto_forward": "1"})
        worker.start()
        return jsonify(ok=True)

    @app.post("/api/worker/stop")
    def stop_worker_api():
        db.save_settings({"auto_forward": "0"})
        return jsonify(ok=True)

    @app.post("/api/check")
    def check_now():
        worker.trigger()
        return jsonify(ok=True)

    if start_worker:
        worker.start()
    return app


app = create_app(start_worker=False)
