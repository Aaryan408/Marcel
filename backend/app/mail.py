"""Sends account emails. Without SMTP settings they go to the local test mailbox that docker compose starts."""
import smtplib
import ssl
from email.message import EmailMessage

from .config import settings


def is_real() -> bool:
    """True when a real mail server is configured, so people can be asked to confirm their address."""
    return bool(settings.smtp_host)


def send(to: str, subject: str, text: str) -> None:
    m = EmailMessage()
    m["From"], m["To"], m["Subject"] = settings.smtp_from or settings.smtp_user or "marcel@localhost", to, subject
    m.set_content(text)
    if not is_real():
        with smtplib.SMTP(settings.test_mail_host, 1025, timeout=8) as s:
            s.send_message(m)
        return
    tls = ssl.create_default_context()
    with (smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=12, context=tls) if settings.smtp_port == 465
          else smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=12)) as s:
        if settings.smtp_port != 465:
            s.starttls(context=tls)
        if settings.smtp_user:
            s.login(settings.smtp_user, settings.smtp_password)
        s.send_message(m)
