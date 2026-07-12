"""QQ SMTP 邮件发送和默认网络空间出口检测。"""

from __future__ import annotations

import re
import smtplib
import socket
import ssl
from email.message import EmailMessage


class Mailer:
    def __init__(self, smtp_factory=smtplib.SMTP_SSL):
        self.smtp_factory = smtp_factory

    @staticmethod
    def configured(settings):
        return all(settings.get(key) for key in ("smtp_host", "sender", "recipient", "smtp_secret"))

    def send(self, settings, message):
        mail = EmailMessage()
        prefix = settings.get("subject_prefix", "[短信转发]")
        mail["Subject"] = f"{prefix} {message['number']} - {message['local_date']}"
        mail["From"], mail["To"] = settings["sender"], settings["recipient"]
        mail.set_content(
            f"新短信\n\n发送号码：{message['number']}\n接收时间：{message['local_date']}\n"
            f"短信 ID：{message['id']}\n\n短信内容：\n{message['content']}\n\n来源设备：\n海尔随身 WiFi\n",
            charset="utf-8",
        )
        context = ssl.create_default_context()
        with self.smtp_factory(
            settings["smtp_host"], int(settings.get("smtp_port", 465)), timeout=15, context=context
        ) as smtp:
            smtp.login(settings["sender"], settings["smtp_secret"])
            smtp.send_message(mail)


def probe_smtp_egress(host, runner):
    try:
        ip = socket.getaddrinfo(host, 465, type=socket.SOCK_STREAM)[0][4][0]
        result = runner.run(["ip", "route", "get", ip], timeout=5)
        if result.returncode:
            raise RuntimeError(result.stderr.strip())
        interface = re.search(r"\bdev\s+(\S+)", result.stdout)
        source = re.search(r"\bsrc\s+(\S+)", result.stdout)
        via = re.search(r"\bvia\s+(\S+)", result.stdout)
        return {
            "host": host,
            "ip": ip,
            "interface": interface.group(1) if interface else "",
            "source": source.group(1) if source else "",
            "gateway": via.group(1) if via else "",
            "error": "",
        }
    except (OSError, RuntimeError) as exc:
        return {"host": host, "ip": "", "interface": "", "source": "", "gateway": "", "error": str(exc)}
