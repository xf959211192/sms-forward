"""设备维护、短信轮询和转发的单后台线程。"""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime

from .config import mask_number, redact


class Worker:
    def __init__(self, database, namespace_manager, sms_reader, mailer, sms_sender=None):
        self.db, self.namespace, self.reader, self.mailer = database, namespace_manager, sms_reader, mailer
        self.sms_sender = sms_sender
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._wake = threading.Event()
        self.thread = None
        self.log = logging.getLogger("sms_forward.worker")

    @property
    def running(self):
        return bool(self.thread and self.thread.is_alive() and not self._stop.is_set())

    def start(self):
        if self.running:
            return False
        self._stop.clear()
        self.thread = threading.Thread(target=self._loop, name="sms-forward-worker", daemon=True)
        self.thread.start()
        return True

    def stop(self):
        self._stop.set()
        self._wake.set()

    def trigger(self):
        self._wake.set()

    def _loop(self):
        while not self._stop.is_set():
            self.run_once()
            interval = max(5, int(self.db.get_settings().get("poll_interval", "10")))
            self._wake.wait(interval)
            self._wake.clear()

    def run_once(self):
        if not self._lock.acquire(blocking=False):
            return False
        now = datetime.now().isoformat(timespec="seconds")
        self.db.set_state("last_poll_at", now)
        try:
            state = self.namespace.reconcile()
            state_dict = state.to_dict()
            self.db.set_state("network", state_dict)
            if not state.safe:
                self.db.set_state("last_error", state_dict.get("error", "网络状态不安全"))
                return False
            messages = self.reader.fetch()
            if self.db.get_state("baseline_complete") != "1":
                self.db.import_baseline(messages)
                self.log.info("首次基线已建立，导入历史短信 %d 条", len(messages))
            else:
                new_count = self.db.import_new(messages)
                if new_count:
                    self.log.info("检测到 %d 条新短信", new_count)
                self._forward_pending()
            self._process_one_outbound()
            self.db.set_state("sms_api_ok", "1")
            self.db.set_state("last_success_at", now)
            self.db.set_state("last_error", "")
            return True
        except Exception as exc:  # 后台线程必须在设备拔插和外部服务失败时存活
            settings = self.db.get_mail_settings(include_secret=True)
            error = redact(str(exc), [settings.get("smtp_secret", "")])
            self.db.set_state("sms_api_ok", "0")
            self.db.set_state("last_error", error)
            self.log.warning("轮询失败：%s", error)
            return False
        finally:
            self._lock.release()

    def _forward_pending(self):
        settings = self.db.get_mail_settings(include_secret=True)
        app_settings = self.db.get_settings()
        if app_settings.get("auto_forward") != "1" or not self.mailer.configured(settings):
            return
        retry_count = int(app_settings.get("retry_count", "3"))
        for message in self.db.pending_messages():
            if message["attempts"] >= retry_count:
                continue
            try:
                self.mailer.send(settings, message)
                self.db.mark_sent(message["id"])
                self.log.info("短信 %s 邮件发送成功", message["id"])
            except Exception as exc:
                error = redact(str(exc), [settings.get("smtp_secret", "")])
                self.db.mark_failed(message["id"], error)
                self.log.warning("短信 %s 邮件发送失败：%s", message["id"], error)

    def manual_forward(self, sms_id):
        settings = self.db.get_mail_settings(include_secret=True)
        app_settings = self.db.get_settings()
        message = self.db.get_message(sms_id)
        if not message or app_settings.get("allow_manual_history") != "1":
            raise ValueError("未允许手动转发历史短信")
        if not self.mailer.configured(settings):
            raise ValueError("SMTP 尚未配置")
        self.mailer.send(settings, message)
        self.db.mark_sent(sms_id, manual=True)

    def _process_one_outbound(self):
        if not self.sms_sender:
            return
        settings = self.db.get_settings(include_secret=True)
        if settings.get("enable_sms_send") != "1":
            return
        if self.db.outbound_attempts_last_minute() >= 3:
            self.log.warning("短信发送达到每分钟 3 条限制，任务保持排队")
            return
        task = self.db.claim_outbound()
        if not task:
            return
        masked = mask_number(task["recipient"])
        try:
            result = self.sms_sender.send(task["recipient"], task["content"])
            self.db.mark_outbound_sent(task["id"], result)
            self.log.info(
                "单条短信任务 %s 发送成功，号码=%s，正文长度=%d",
                task["id"],
                masked,
                len(task["content"]),
            )
        except Exception as exc:
            error = redact(
                str(exc),
                [settings.get("device_password", ""), settings.get("smtp_secret", "")],
            )
            self.db.mark_outbound_failed(task["id"], error)
            self.log.warning(
                "单条短信任务 %s 发送失败，号码=%s，正文长度=%d，错误=%s",
                task["id"],
                masked,
                len(task["content"]),
                error,
            )


def state_as_json(value):
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return value
