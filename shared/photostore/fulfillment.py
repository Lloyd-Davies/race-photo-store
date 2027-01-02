from datetime import datetime, timezone
import logging

from sqlalchemy.orm import Session

from .config import settings
from .recovery import ensure_job, exclusion
from .stripe_pricing import apply_checkout_session_pricing, stripe_expandable_id
from .delivery import ensure_delivery_for_order, order_access_expires_at
from .models import (
    Communication,
    CommunicationKind,
    CommunicationStatus,
    Order,
    OrderItem,
    OrderStatus,
    Photo,
    PhotoState,
)
from .storage import LocalStorageBackend, get_original_storage_backend

logger = logging.getLogger(__name__)


def _original_exists(photo: Photo) -> bool:
    if LocalStorageBackend().exists(photo.original_path):
        return True
    remote = get_original_storage_backend()
    if remote.is_local:
        return False
    try:
        return remote.exists(photo.original_path)
    except Exception as exc:
        logger.warning("original_check_failed error_type=%s", type(exc).__name__)
        # An outage is not evidence of a lost file. Trust the recorded state; an
        # order that waits because of it is checked again shortly.
        return photo.state == PhotoState.READY


def missing_original_count(order_id: int, db: Session) -> int:
    """Purchased photos whose full-size file has not reached the store."""
    photos = (
        db.query(Photo)
        .join(OrderItem, Photo.id == OrderItem.photo_id)
        .filter(OrderItem.order_id == order_id)
    )
    # The state can be wrong either way: files are put in place, or lost, by other means.
    return sum(not _original_exists(photo) for photo in photos)


def create_download_ready_email(order: Order, db: Session, initiated_by: str = "system") -> int | None:
    return _create_order_email(order, db, CommunicationKind.DOWNLOAD_READY,
                               "Your photos are ready to download", initiated_by)


def _create_order_email(order: Order, db: Session, kind: CommunicationKind,
                        subject: str, initiated_by: str, *, refund_approved: bool = False) -> int | None:
    if not settings.EMAIL_ENABLED or not order.email:
        return None

    dedupe_key = f"{kind.value.lower()}:{order.id}"
    existing = db.query(Communication).filter(Communication.dedupe_key == dedupe_key).first()
    if existing:
        return None

    comm = Communication(
        order_id=order.id,
        kind=kind,
        status=CommunicationStatus.QUEUED,
        provider="brevo",
        recipient_email=order.email,
        subject=subject,
        template_key=kind.value,
        initiated_by=initiated_by,
        dedupe_key=dedupe_key,
        metadata_json={"refund_approved": True} if refund_approved else None,
    )
    db.add(comm)
    db.flush()
    if not refund_approved:  # Automatic recovery leaves refunded orders alone.
        ensure_job(db, order.id, "email", comm.id)
    return comm.id


def mark_order_ready(
    order: Order,
    db: Session,
    *,
    payment_intent_id: str | None = None,
    customer_email: str | None = None,
    initiated_by: str = "system",
) -> int | None:
    db.query(Order).filter_by(id=order.id).with_for_update().one()
    if exclusion(order, db):
        return None
    if payment_intent_id:
        order.stripe_payment_intent_id = payment_intent_id
    if customer_email:
        order.email = customer_email
    if order.paid_at is None:
        order.paid_at = datetime.now(timezone.utc)

    # A customer may buy from previews before the full-size files are uploaded.
    # Hold delivery, and the "ready" email, until every original has arrived.
    if order.status != OrderStatus.READY and missing_original_count(order.id, db):
        order.status = OrderStatus.PAID
        if order.originals_waiting_since is None:
            order.originals_waiting_since = datetime.now(timezone.utc)
        return _create_order_email(order, db, CommunicationKind.ORDER_CONFIRMED,
                                   "We have received your order", initiated_by)

    order.status = OrderStatus.READY
    order.originals_waiting_since = None
    ensure_delivery_for_order(order, db)
    return create_download_ready_email(order, db, initiated_by=initiated_by)


def release_waiting_order(order: Order, db: Session) -> tuple[bool, int | None]:
    """Deliver a paid order once its originals exist. The caller commits."""
    order = db.query(Order).filter_by(id=order.id).with_for_update().populate_existing().one()
    if order.originals_waiting_since is None or missing_original_count(order.id, db):
        return False, None
    if exclusion(order, db):
        return False, None
    # The access period starts when the photos can actually be downloaded.
    ensure_delivery_for_order(order, db).expires_at = order_access_expires_at()
    communication_id = mark_order_ready(order, db)
    return order.status == OrderStatus.READY, communication_id


def release_refunded_order(order: Order, db: Session) -> tuple[bool, int | None]:
    """Deliver a waiting order with a refund, once the operator has approved it.

    Photos may still be missing: the refund is often for the one that was lost.
    The caller commits.
    """
    order = db.query(Order).filter_by(id=order.id).with_for_update().populate_existing().one()
    if order.originals_waiting_since is None or exclusion(order, db, allow_refund=True):
        return False, None
    ensure_delivery_for_order(order, db).expires_at = order_access_expires_at()
    order.status = OrderStatus.READY
    order.originals_waiting_since = None
    return True, _create_order_email(order, db, CommunicationKind.DOWNLOAD_READY,
                                     "Your photos are ready to download", "admin", refund_approved=True)


def confirm_payment(order, session, db, *, actor="system"):
    """All callers supply a signed event or a server-retrieved Checkout Session."""
    db.query(Order).filter_by(id=order.id).with_for_update().populate_existing().one()
    if session.get("id") != order.stripe_session_id or exclusion(order, db):
        return False, None
    paid = session.get("payment_status") == "paid"
    free = (session.get("payment_status") == "no_payment_required"
            and session.get("status") == "complete" and session.get("amount_total") == 0)
    if not (paid or free):
        return False, None
    pricing = apply_checkout_session_pricing(order, session, db)
    if exclusion(order, db):
        return False, None
    if pricing:
        order.stripe_pricing_status = "QUEUED"
        ensure_job(db, order.id, "pricing", order.id)
    communication_id = mark_order_ready(order, db,
        payment_intent_id=stripe_expandable_id(session.get("payment_intent")),
        customer_email=session.get("customer_email") or (session.get("customer_details") or {}).get("email"), initiated_by=actor)
    return True, communication_id
