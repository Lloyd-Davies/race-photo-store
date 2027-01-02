import logging
from datetime import datetime, timezone
from urllib.parse import quote

import stripe
from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from sqlalchemy.orm import Session

from app.communication_queue import enqueue_communication_after_commit
from app.deps import get_db
from app.fulfillment import confirm_payment
from photostore.recovery import ensure_job, exclusion
from photostore.models import RecoveryJob
from photostore.stripe_pricing import stripe_object_dict
from app.order_access import verify_order_access_token
from app.rate_limit import enforce_rate_limit
from app.schemas import OrderDownloadItemOut, OrderOut, OrderZipOut
from app.stripe_pricing_queue import enqueue_order_pricing_sync_after_commit
from photostore.celery_app import celery_app
from photostore.config import settings
from photostore.delivery import ensure_delivery_for_order
from photostore.models import Delivery, DeliveryZipStatus, Order, OrderItem, OrderStatus
from photostore.storage import InvalidStorageKey, get_zip_storage_backend

router = APIRouter(prefix="/api", tags=["orders"])
logger = logging.getLogger(__name__)


def _base_url() -> str:
    return settings.PUBLIC_BASE_URL.rstrip("/")


def _zip_expired(delivery: Delivery) -> bool:
    return bool(
        delivery.zip_expires_at
        and datetime.now(timezone.utc) > delivery.zip_expires_at
    )


def _zip_file_exists(delivery: Delivery) -> bool:
    if not delivery.zip_path:
        return False
    try:
        return get_zip_storage_backend().exists(delivery.zip_path)
    except InvalidStorageKey:
        return False


def _mark_zip_artifact_expired(delivery: Delivery) -> None:
    delivery.zip_status = DeliveryZipStatus.EXPIRED
    delivery.zip_deleted_at = datetime.now(timezone.utc)


def _zip_out(delivery: Delivery | None) -> OrderZipOut:
    if not delivery:
        return OrderZipOut()

    status = delivery.zip_status or DeliveryZipStatus.NOT_REQUESTED
    is_ready = (
        status == DeliveryZipStatus.READY
        and not _zip_expired(delivery)
        and _zip_file_exists(delivery)
    )

    if status == DeliveryZipStatus.READY and not is_ready:
        _mark_zip_artifact_expired(delivery)
        status = delivery.zip_status

    return OrderZipOut(
        status=status,
        download_url=(f"{_base_url()}/d/{delivery.token}" if is_ready else None),
        expires_at=(delivery.zip_expires_at if is_ready else None),
        error="ZIP preparation failed. Retry generation or contact support." if status == DeliveryZipStatus.FAILED else None,
    )


def _item_urls(delivery: Delivery, items: list[OrderItem]) -> list[OrderDownloadItemOut]:
    base_url = _base_url()
    return [
        OrderDownloadItemOut(
            photo_id=item.photo_id,
            proof_url=(
                f"{base_url}/d/{delivery.token}/photos/"
                f"{quote(item.photo_id, safe='')}/proof"
            ),
            view_url=(
                f"{base_url}/d/{delivery.token}/photos/"
                f"{quote(item.photo_id, safe='')}/view"
            ),
            download_url=(
                f"{base_url}/d/{delivery.token}/photos/"
                f"{quote(item.photo_id, safe='')}"
            ),
        )
        for item in items
    ]


def _order_out(order: Order, delivery: Delivery | None, db: Session) -> OrderOut:
    zip_state = _zip_out(delivery)
    photo_items: list[OrderDownloadItemOut] = []

    if order.status == OrderStatus.READY and delivery:
        items = (
            db.query(OrderItem)
            .filter(OrderItem.order_id == order.id)
            .order_by(OrderItem.id.asc())
            .all()
        )
        photo_items = _item_urls(delivery, items)

    return OrderOut(
        id=order.id,
        status=order.status,
        awaiting_originals=order.originals_waiting_since is not None,
        recovery_pending=db.query(RecoveryJob.id).filter_by(order_id=order.id, status="PENDING").first() is not None,
        recovery_needs_review=db.query(RecoveryJob.id).filter_by(order_id=order.id, status="REVIEW").first() is not None,
        download_url=zip_state.download_url,
        zip=zip_state,
        items=photo_items,
        download_items=photo_items,
    )


def _require_order_access(
    order_id: int,
    access_token: str | None,
    x_order_access: str | None,
) -> None:
    provided_token = x_order_access or access_token
    if not verify_order_access_token(provided_token, order_id):
        raise HTTPException(404, "Order not found")


def _try_fulfill_from_stripe(order: Order, db: Session) -> None:
    """If the Stripe session is already paid, fulfill the order inline.

    This is a safety-net for environments where Stripe webhooks cannot reach
    the server (local dev, firewall, etc.).  It is called opportunistically
    when a PENDING order is fetched; failures are silently swallowed so they
    never cause the GET request itself to error.
    """
    if not settings.STRIPE_SECRET_KEY:
        return
    # Placeholder session IDs (created before the Stripe session exists) are
    # not retrievable — skip them.
    if order.stripe_session_id.startswith("pending_"):
        return
    try:
        stripe.api_key = settings.STRIPE_SECRET_KEY
        sess = stripe.checkout.Session.retrieve(order.stripe_session_id)
        confirmed, comm_id = confirm_payment(order, stripe_object_dict(sess), db)
        if not confirmed:
            return
        pricing_captured = order.stripe_pricing_status == "QUEUED"
        db.commit()
        db.refresh(order)
        if comm_id:
            enqueue_communication_after_commit(
                db,
                communication_id=comm_id,
                order_id=order.id,
                actor="system",
            )
        if pricing_captured:
            enqueue_order_pricing_sync_after_commit(db, order_id=order.id, actor="system")
        logger.info("Order %s fulfilled via Stripe polling (webhook fallback)", order.id)
    except Exception as exc:
        if not db.is_active:
            db.rollback()
        logger.warning("stripe_polling_failed order_id=%s error_type=%s", order.id, type(exc).__name__)


@router.get("/orders/{order_id}", response_model=OrderOut)
def get_order(
    order_id: int,
    request: Request,
    access_token: str | None = Query(default=None),
    x_order_access: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> OrderOut:
    enforce_rate_limit(request, scope="order-status", limit=120, window_seconds=60)

    _require_order_access(order_id, access_token, x_order_access)

    order = db.query(Order).filter(Order.id == order_id).with_for_update().first()
    if not order:
        raise HTTPException(404, "Order not found")

    # Webhook fallback: if still PENDING, check Stripe directly.
    if order.status == OrderStatus.PENDING:
        _try_fulfill_from_stripe(order, db)
        db.refresh(order)

    delivery = db.query(Delivery).filter(Delivery.order_id == order_id).first()
    response = _order_out(order, delivery, db)
    if delivery and db.is_modified(delivery, include_collections=False):
        db.commit()
    return response


@router.post("/orders/{order_id}/zip", response_model=OrderZipOut)
def prepare_order_zip(
    order_id: int,
    request: Request,
    access_token: str | None = Query(default=None),
    x_order_access: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> OrderZipOut:
    enforce_rate_limit(request, scope="order-zip", limit=60, window_seconds=60)
    _require_order_access(order_id, access_token, x_order_access)

    order = db.query(Order).filter(Order.id == order_id).with_for_update().first()
    if not order:
        raise HTTPException(404, "Order not found")

    if exclusion(order, db):
        raise HTTPException(410, "Order access is unavailable")
    if order.status == OrderStatus.PENDING:
        raise HTTPException(409, "Order is not ready yet")
    if order.status == OrderStatus.EXPIRED:
        raise HTTPException(410, "Order access has expired")
    if order.status == OrderStatus.FAILED:
        raise HTTPException(409, "Order is not available")
    if order.originals_waiting_since:
        raise HTTPException(409, "Full-size photos are still being uploaded. We will email you when they are ready.")
    if order.status == OrderStatus.PAID:
        order.status = OrderStatus.READY

    delivery = ensure_delivery_for_order(order, db)
    zip_state = _zip_out(delivery)
    if zip_state.status == DeliveryZipStatus.READY:
        db.commit()
        return zip_state
    if zip_state.status == DeliveryZipStatus.BUILDING:
        db.commit()
        return zip_state

    ensure_job(db, order.id, "zip", order.id, restart=True, approved=True)
    delivery.zip_status = DeliveryZipStatus.BUILDING
    delivery.zip_error = None
    delivery.zip_deleted_at = None
    delivery.zip_expires_at = None
    db.commit()

    try:
        celery_app.send_task("tasks.build_zip.build_zip", args=[order.id])
    except Exception:
        logger.warning("zip_dispatch_deferred order_id=%s", order.id)
    db.refresh(delivery)
    return _zip_out(delivery)
