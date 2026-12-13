import asyncio

from app.notifications.email import EmailNotifier
from app.queue.queue import JobQueue
from app.queue.worker import Worker


def test_email_notifier_is_disabled_without_recipient(monkeypatch):
    monkeypatch.setenv("EMAIL_NOTIFICATIONS_ENABLED", "0")
    monkeypatch.setenv("EMAIL_SMTP_HOST", "smtp.example.test")
    monkeypatch.setenv("EMAIL_FROM", "engine@example.test")
    monkeypatch.setenv("EMAIL_TO", "owner@example.test")
    notifier = EmailNotifier.from_env()
    assert notifier.configured is False
    assert notifier.send("service_started", "Worker started", "details") is False


def test_email_notifier_sends_with_configured_event(monkeypatch):
    notifier = EmailNotifier(
        enabled=True, host="smtp.example.test", sender="engine@example.test",
        recipient="owner@example.test", events=["job_completed"],
    )
    sent = []

    class FakeSMTP:
        def __init__(self, *args, **kwargs):
            pass
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def ehlo(self):
            pass
        def starttls(self, context=None):
            pass
        def send_message(self, message):
            sent.append(message)

    monkeypatch.setattr("app.notifications.email.smtplib.SMTP", FakeSMTP)
    assert notifier.send("job_completed", "Job completed", "Job ID: 123")
    assert len(sent) == 1
    assert sent[0]["To"] == "owner@example.test"
    assert "Job ID: 123" in sent[0].get_content()


def test_worker_notification_failure_does_not_fail_job(tmp_path, monkeypatch):
    from app.database import database
    from app.database.database import initialize
    db = tmp_path / "notification-worker.sqlite"
    monkeypatch.setattr(database, "DEFAULT_DB", db)
    initialize(db)
    queue = JobQueue()
    job_id = queue.enqueue("PING", {})
    class BrokenNotifier:
        def send(self, *args):
            raise RuntimeError("SMTP offline")
    async def handler(job):
        return None
    worker = Worker(queue=queue, notifier=BrokenNotifier())
    worker.register("PING", handler)
    asyncio.run(worker.run_once())
    assert queue.get(job_id)["status"] == "completed"



def test_configuration_change_notifies_only_after_baseline(tmp_path, monkeypatch):
    from app.database import database
    from app.database.database import initialize
    db = tmp_path / "notification-config.sqlite"
    monkeypatch.setattr(database, "DEFAULT_DB", db)
    initialize(db)

    class RecordingNotifier:
        def __init__(self):
            self.events = []
        def send(self, event, subject, details):
            self.events.append((event, subject, details))

    notifier = RecordingNotifier()
    worker = Worker(notifier=notifier)
    asyncio.run(worker.notify_configuration_changes())
    assert notifier.events == []

    monkeypatch.setenv("ANIMATED_SHORTS_ENABLED", "1")
    asyncio.run(worker.notify_configuration_changes())
    assert len(notifier.events) == 1
    assert notifier.events[0][0] == "config_changed"
    assert "ANIMATED_SHORTS_ENABLED" in notifier.events[0][2]
