"""Restart stalled copies and email the operator about new problems."""
from datetime import datetime, timezone
from html import escape
import logging
from uuid import NAMESPACE_URL, uuid5

from photostore.attention import copy_is_stalled, current_issues, issues_to_notify
from photostore.celery_app import celery_app
from photostore.config import settings
from photostore.db import SessionLocal
from photostore.email_provider import EmailMessage, get_provider
from photostore.models import AssetMigrationStatus, AttentionNotice, EventAssetMigration
from photostore.pricing import get_app_settings
from photostore.recovery import task_lock

logger = logging.getLogger(__name__)


def restart_stalled_copies(db) -> None:
    for migration in db.query(EventAssetMigration).filter(
        EventAssetMigration.status.in_([AssetMigrationStatus.QUEUED, AssetMigrationStatus.RUNNING])
    ).all():
        if copy_is_stalled(migration):
            # Resumes from the last photo; a duplicate message is harmless.
            celery_app.send_task("tasks.migrate_event_assets.migrate_event_assets",
                                 args=[migration.event_id, migration.asset_type.value])


def _alert_message(issues, recipient: str) -> EmailMessage:
    url = f"{settings.PUBLIC_BASE_URL.rstrip('/')}/admin/attention"
    count = len(issues)
    subject = (f"[{settings.SITE_NAME}] {issues[0].title}" if count == 1
               else f"[{settings.SITE_NAME}] {count} new problems need attention")
    rows = "".join(f"<li><strong>{escape(i.title)}</strong><br>{escape(i.detail)}</li>" for i in issues)
    text = "\n\n".join(f"{i.title}\n{i.detail}" for i in issues)
    return EmailMessage(
        to_email=recipient, to_name=recipient, subject=subject,
        html_body=f'<ul>{rows}</ul><p><a href="{escape(url)}">Open the problem list</a></p>',
        text_body=f"{text}\n\nOpen the problem list: {url}",
        from_email=settings.EMAIL_FROM_ADDRESS, from_name=settings.EMAIL_FROM_NAME,
        idempotency_key=str(uuid5(NAMESPACE_URL, "|".join(
            [settings.PUBLIC_BASE_URL, datetime.now(timezone.utc).date().isoformat(),
             *sorted(i.key for i in issues)]))),
    )


@celery_app.task(name="tasks.check_system.check_system")
def check_system() -> int:
    db = SessionLocal()
    try:
        with task_lock(db, 7214, 0) as acquired:
            if not acquired:
                return 0
            try:
                restart_stalled_copies(db)
            except Exception as exc:
                logger.warning("copy_restart_failed error_type=%s", type(exc).__name__)
            issues = issues_to_notify(db, current_issues(db))
            db.commit()
            recipient = get_app_settings(db).alert_email
            if not issues or not recipient or not settings.EMAIL_ENABLED:
                return 0
            # A provider error leaves these unmarked, so the next run tries again.
            get_provider().send(_alert_message(issues, recipient))
            db.query(AttentionNotice).filter(AttentionNotice.key.in_([i.key for i in issues])).update(
                {AttentionNotice.notified_at: datetime.now(timezone.utc)}, synchronize_session=False)
            db.commit()
            return len(issues)
    finally:
        db.close()
