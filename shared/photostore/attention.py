"""Problems that need the operator, shared by the admin list and email alerts."""
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert

from .email_types import CommunicationStatus
from .models import (
    AssetMigrationStatus,
    AttentionNotice,
    Communication,
    Delivery,
    DeliveryZipStatus,
    Event,
    EventAssetMigration,
    EventStatus,
    Order,
    OrderStatus,
    Photo,
    PhotoState,
    RecoveryJob,
)
from .recovery import exclusion
from .storage import (
    get_original_storage_backend_name,
    get_proof_storage_backend_name,
    server_file_sizes,
)

COPY_STALLED_AFTER = timedelta(minutes=15)
# Stripe closes an unpaid checkout after 24 hours and tells the store.
PENDING_TOO_LONG = timedelta(hours=26)
NOTICE_KEPT_FOR = timedelta(hours=24)
FAILED_EMAIL = (CommunicationStatus.FAILED, CommunicationStatus.BOUNCED, CommunicationStatus.BLOCKED)
SENT_EMAIL = (CommunicationStatus.SENT, CommunicationStatus.DELIVERED)
EMAIL_PROBLEM = {
    CommunicationStatus.FAILED: "could not be sent",
    CommunicationStatus.BOUNCED: "bounced. The address may be wrong",
    CommunicationStatus.BLOCKED: "was blocked by the customer's email provider",
}


@dataclass(frozen=True)
class Issue:
    key: str
    kind: str
    title: str
    detail: str
    order_id: int | None = None
    event_id: int | None = None
    # How long the problem may last before an email; some fix themselves.
    grace: timedelta = timedelta(0)


def _plural(count: int, singular: str) -> str:
    return f"{count} {singular}{'' if count == 1 else 's'}"


def copy_is_stalled(migration: EventAssetMigration) -> bool:
    if migration.status not in {AssetMigrationStatus.QUEUED, AssetMigrationStatus.RUNNING}:
        return False
    return (migration.heartbeat_at is None
            or migration.heartbeat_at < datetime.now(timezone.utc) - COPY_STALLED_AFTER)


def _order_issues(db) -> list[Issue]:
    issues = []
    failed_zips = (db.query(Order).join(Delivery, Delivery.order_id == Order.id)
                   .filter(Delivery.zip_status == DeliveryZipStatus.FAILED).order_by(Order.id))
    for order in failed_zips:
        if not exclusion(order, db):
            issues.append(Issue(f"zip:{order.id}", "zip", f"ZIP failed for order #{order.id}",
                                order.delivery.zip_error or "The ZIP could not be built.",
                                order_id=order.id, grace=timedelta(minutes=30)))

    waiting = db.query(Order).filter(Order.originals_waiting_since.is_not(None)).order_by(Order.id)
    for order in waiting:
        reason = exclusion(order, db)
        fully_refunded = bool(order.stripe_amount_paid_pence
                              and (order.stripe_amount_refunded_pence or 0) >= order.stripe_amount_paid_pence)
        if reason and not fully_refunded and not exclusion(order, db, allow_refund=True):
            issues.append(Issue(
                f"waiting-refund:{order.id}", "waiting", f"Order #{order.id} is on hold after a refund",
                "The rest of the order has not been sent. Open it and release the remaining photos.",
                order_id=order.id))
        elif not reason:
            issues.append(Issue(
                f"waiting:{order.id}", "waiting", f"Order #{order.id} is waiting for full-size photos",
                "The customer has paid. Upload the missing originals and the order is sent automatically.",
                order_id=order.id, grace=timedelta(hours=24)))

    locked_out = (db.query(Order).join(Delivery, Delivery.order_id == Order.id)
                  .filter(Order.status == OrderStatus.READY,
                          Delivery.expires_at > datetime.now(timezone.utc),
                          Delivery.download_count >= Delivery.max_downloads).order_by(Order.id))
    for order in locked_out:
        issues.append(Issue(f"limit:{order.id}", "limit", f"Order #{order.id} has used all its downloads",
                            "The customer can no longer download the ZIP. Reset delivery if they need it again.",
                            order_id=order.id))

    # A failed email is settled once a later one reaches the same customer.
    later = (db.query(Communication.order_id, func.max(Communication.id).label("last_id"))
             .filter(Communication.status.in_(SENT_EMAIL)).group_by(Communication.order_id).subquery())
    failed_emails = (db.query(Communication).outerjoin(later, later.c.order_id == Communication.order_id)
                     .filter(Communication.status.in_(FAILED_EMAIL), Communication.order_id.is_not(None),
                             func.coalesce(later.c.last_id, 0) < Communication.id)
                     .order_by(Communication.id))
    for comm in failed_emails:
        issues.append(Issue(f"email:{comm.id}", "email", f"Email failed for order #{comm.order_id}",
                            f"\"{comm.subject}\" {EMAIL_PROBLEM[comm.status]}.", order_id=comm.order_id))

    # ZIP and email jobs are already covered above, with a clearer explanation.
    for job in (db.query(RecoveryJob).filter(RecoveryJob.status == "REVIEW",
                                            RecoveryJob.kind.in_(["payment", "pricing"]))
                .order_by(RecoveryJob.id)):
        what = "Payment" if job.kind == "payment" else "Payment details"
        issues.append(Issue(f"recovery:{job.id}", "payment", f"{what} not confirmed for order #{job.order_id}",
                            "Automatic checks with Stripe ran out. Open the order and sync it with Stripe.",
                            order_id=job.order_id))

    reviewed = db.query(RecoveryJob.order_id).filter(RecoveryJob.status == "REVIEW", RecoveryJob.kind == "payment")
    stuck = (db.query(Order.id).filter(
        Order.status == OrderStatus.PENDING,
        Order.created_at < datetime.now(timezone.utc) - PENDING_TOO_LONG,
        ~Order.id.in_(reviewed)).order_by(Order.id))
    for row in stuck:
        issues.append(Issue(f"pending:{row.id}", "payment", f"Order #{row.id} has been unpaid for over a day",
                            "Stripe has not said whether it was paid or abandoned. Open the order and sync it with Stripe.",
                            order_id=row.id))
    return issues


def _event_issues(db) -> list[Issue]:
    issues = []
    previews_local = get_proof_storage_backend_name() == "local"
    originals_local = get_original_storage_backend_name() == "local"
    # Drafts are still being uploaded and archived originals are packed away.
    for event in db.query(Event).filter(Event.status == EventStatus.ACTIVE).order_by(Event.id):
        photos = db.query(Photo.proof_path, Photo.original_path, Photo.state).filter(
            Photo.event_id == event.id).all()
        if not photos:
            continue
        previews = server_file_sizes("proofs", event.slug) if previews_local else None
        originals = server_file_sizes("originals", event.slug) if originals_local else None
        no_original = sum(
            photo.state != PhotoState.ARCHIVED_ONLY and photo.original_path not in originals
            if originals is not None else photo.state == PhotoState.MISSING
            for photo in photos)
        no_preview = sum(previews is not None and photo.proof_path not in previews for photo in photos)
        if no_original:
            issues.append(Issue(
                f"originals:{event.id}:{no_original}", "files",
                f"{_plural(no_original, 'full-size photo')} missing from {event.name}",
                "Customers can still buy these, but cannot download them until the originals are uploaded.",
                event_id=event.id, grace=timedelta(hours=24)))
        if no_preview:
            issues.append(Issue(
                f"previews:{event.id}:{no_preview}", "files",
                f"{_plural(no_preview, 'preview')} missing from {event.name}",
                "These show as broken images in the gallery. Upload the previews again.",
                event_id=event.id, grace=timedelta(hours=24)))
    return issues


def _copy_issues(db) -> list[Issue]:
    issues = []
    for migration in db.query(EventAssetMigration).order_by(EventAssetMigration.id):
        label = "previews" if migration.asset_type.value == "PROOFS" else "originals"
        failed = migration.status == AssetMigrationStatus.FAILED
        if failed or copy_is_stalled(migration):
            issues.append(Issue(
                f"copy:{migration.id}", "copy",
                f"Cloud copy of {label} {'failed' if failed else 'stopped'} for {migration.event.name}",
                "Files on this server are unaffected. Start the copy again from Storage.",
                event_id=migration.event_id, grace=timedelta(0) if failed else timedelta(minutes=30)))
    return issues


def current_issues(db) -> list[Issue]:
    return [*_order_issues(db), *_event_issues(db), *_copy_issues(db)]


def set_dismissed(db, key: str, dismissed: bool) -> None:
    now = datetime.now(timezone.utc)
    value = now if dismissed else None
    db.execute(insert(AttentionNotice)
               .values(key=key, first_seen_at=now, last_seen_at=now, dismissed_at=value)
               .on_conflict_do_update(index_elements=["key"], set_={"dismissed_at": value}))


def issues_to_notify(db, issues: list[Issue]) -> list[Issue]:
    """Record what is open now and return problems the operator has not been told about."""
    now = datetime.now(timezone.utc)
    for issue in issues:
        db.execute(insert(AttentionNotice)
                   .values(key=issue.key, first_seen_at=now, last_seen_at=now)
                   .on_conflict_do_update(index_elements=["key"], set_={"last_seen_at": now}))
    # Keep notices briefly after a problem clears, so one that comes and goes
    # during automatic retries does not send an email each time.
    db.query(AttentionNotice).filter(AttentionNotice.last_seen_at < now - NOTICE_KEPT_FOR).delete()
    db.flush()
    notices = {notice.key: notice for notice in
               db.query(AttentionNotice).populate_existing()}
    return [issue for issue in issues
            if notices[issue.key].notified_at is None and notices[issue.key].dismissed_at is None
            and notices[issue.key].first_seen_at <= now - issue.grace]
