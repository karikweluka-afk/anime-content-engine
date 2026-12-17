"""Low-dependency SMTP notifications for important runtime events."""
from email.message import EmailMessage
import os
import smtplib
import ssl


class EmailNotifier:
    def __init__(self, *, enabled=False, host="", port=587, username="", password="", sender="", recipient="",
                 use_ssl=False, starttls=True, events=None, timeout=15):
        self.enabled = bool(enabled)
        self.host = str(host or "").strip()
        self.port = int(port)
        self.username = str(username or "").strip()
        self.password = str(password or "")
        self.sender = str(sender or "").strip()
        self.recipient = str(recipient or "").strip()
        self.use_ssl = bool(use_ssl)
        self.starttls = bool(starttls)
        self.events = frozenset(events or ())
        self.timeout = max(3, int(timeout))

    @classmethod
    def from_env(cls):
        events = os.getenv("EMAIL_NOTIFICATION_EVENTS",
            "service_started,job_completed,job_failed,job_recovered,config_changed,monetization_milestone_changed")
        return cls(
            enabled=os.getenv("EMAIL_NOTIFICATIONS_ENABLED", "0") == "1",
            host=os.getenv("EMAIL_SMTP_HOST", ""), port=int(os.getenv("EMAIL_SMTP_PORT", "587")),
            username=os.getenv("EMAIL_SMTP_USERNAME", ""), password=os.getenv("EMAIL_SMTP_PASSWORD", ""),
            sender=os.getenv("EMAIL_FROM", ""), recipient=os.getenv("EMAIL_TO", ""),
            use_ssl=os.getenv("EMAIL_SMTP_SSL", "0") == "1",
            starttls=os.getenv("EMAIL_SMTP_STARTTLS", "1") == "1",
            events=[item.strip() for item in events.split(",") if item.strip()],
        )

    @property
    def configured(self):
        return self.enabled and bool(self.host and self.sender and self.recipient)

    def send(self, event, subject, details):
        if not self.configured or event not in self.events:
            return False
        message = EmailMessage()
        message["Subject"] = f"[Anime Content Engine] {subject}"
        message["From"] = self.sender
        message["To"] = self.recipient
        message.set_content(
            "Anime Content Engine update\n"
            f"Event: {event}\n\n{details}\n\n"
            "This is an automated operational notification."
        )
        context = ssl.create_default_context()
        if self.use_ssl:
            with smtplib.SMTP_SSL(self.host, self.port, timeout=self.timeout, context=context) as smtp:
                if self.username:
                    smtp.login(self.username, self.password)
                smtp.send_message(message)
        else:
            with smtplib.SMTP(self.host, self.port, timeout=self.timeout) as smtp:
                smtp.ehlo()
                if self.starttls:
                    smtp.starttls(context=context)
                    smtp.ehlo()
                if self.username:
                    smtp.login(self.username, self.password)
                smtp.send_message(message)
        return True
