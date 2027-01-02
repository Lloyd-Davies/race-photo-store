"""Sales by event, problems needing attention and cloud storage progress."""
import re

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.deps import get_db, require_admin
from app.routes.admin import _migration_out, _queue_asset_migration
from app.schemas import (
    AlertSettingsOut,
    AlertSettingsUpdate,
    AttentionDismissRequest,
    AttentionIssueOut,
    AttentionOut,
    EventMoneyOut,
    EventSalesOut,
    StorageCopyAllOut,
    StorageEventOut,
    StorageOverviewOut,
)
from photostore.attention import current_issues, set_dismissed
from photostore.config import settings
from photostore.models import (
    AssetMigrationStatus,
    AssetType,
    AttentionNotice,
    Event,
    EventAssetMigration,
    EventStatus,
    Order,
    OrderItem,
    Photo,
)
from photostore.pricing import get_app_settings
from photostore.storage import (
    R2StorageBackend,
    StorageConfigurationError,
    get_original_storage_backend_name,
    get_proof_storage_backend_name,
    server_file_sizes,
)

router = APIRouter(prefix="/api/admin", tags=["admin"], dependencies=[Depends(require_admin)])


# ── Sales ────────────────────────────────────────────────────────────────────

@router.get("/sales", response_model=list[EventSalesOut])
def sales_by_event(db: Session = Depends(get_db)) -> list[EventSalesOut]:
    photo_counts = dict(db.query(Photo.event_id, func.count(Photo.id)).group_by(Photo.event_id).all())
    # A basket only ever holds one event, so each order belongs to one event.
    rows = (
        db.query(
            Photo.event_id, Order.id, Order.currency, Order.stripe_amount_paid_pence,
            Order.stripe_amount_refunded_pence, OrderItem.photo_id,
            OrderItem.unit_price_pence - OrderItem.discount_applied_pence,
        )
        .join(OrderItem, OrderItem.photo_id == Photo.id)
        .join(Order, Order.id == OrderItem.order_id)
        .filter(Order.paid_at.is_not(None))
        .all()
    )
    orders: dict[int, dict[int, dict]] = {}
    for event_id, order_id, currency, paid, refunded, photo_id, line_total in rows:
        order = orders.setdefault(event_id, {}).setdefault(order_id, {
            "currency": (currency or "GBP").upper(), "paid": paid, "refunded": refunded or 0,
            "lines": 0, "photos": [],
        })
        order["lines"] += line_total
        order["photos"].append(photo_id)

    result = []
    for event in db.query(Event).order_by(Event.date.desc(), Event.id.desc()):
        money: dict[str, EventMoneyOut] = {}
        sold, paid_orders, free_orders, estimated = [], 0, 0, 0
        for order in orders.get(event.id, {}).values():
            taken = order["paid"] if order["paid"] is not None else order["lines"]
            if taken == 0:
                free_orders += 1
                continue
            paid_orders += 1
            estimated += order["paid"] is None
            sold += order["photos"]
            entry = money.setdefault(order["currency"], EventMoneyOut(currency=order["currency"]))
            entry.taken_pence += taken
            entry.refunded_pence += order["refunded"]
        result.append(EventSalesOut(
            event_id=event.id, name=event.name, date=event.date, status=event.status,
            photo_count=photo_counts.get(event.id, 0), paid_orders=paid_orders,
            free_orders=free_orders, photos_sold=len(sold), different_photos_sold=len(set(sold)),
            estimated_orders=estimated, money=sorted(money.values(), key=lambda entry: entry.currency),
        ))
    return result


# ── Needs attention ──────────────────────────────────────────────────────────

@router.get("/attention", response_model=AttentionOut)
def needs_attention(db: Session = Depends(get_db)) -> AttentionOut:
    notices = {notice.key: notice for notice in db.query(AttentionNotice)}
    issues = [
        AttentionIssueOut(
            key=issue.key, kind=issue.kind, title=issue.title, detail=issue.detail,
            order_id=issue.order_id, event_id=issue.event_id,
            first_seen_at=notices[issue.key].first_seen_at if issue.key in notices else None,
            dismissed=issue.key in notices and notices[issue.key].dismissed_at is not None,
        )
        for issue in current_issues(db)
    ]
    return AttentionOut(open_count=sum(not issue.dismissed for issue in issues), issues=issues)


@router.post("/attention/dismiss", response_model=AttentionOut)
def dismiss_attention(req: AttentionDismissRequest, db: Session = Depends(get_db)) -> AttentionOut:
    set_dismissed(db, req.key, req.dismissed)
    db.commit()
    return needs_attention(db)


@router.get("/settings/alerts", response_model=AlertSettingsOut)
def get_alert_settings(db: Session = Depends(get_db)) -> AlertSettingsOut:
    return AlertSettingsOut(alert_email=get_app_settings(db).alert_email, email_enabled=settings.EMAIL_ENABLED)


@router.patch("/settings/alerts", response_model=AlertSettingsOut)
def update_alert_settings(req: AlertSettingsUpdate, db: Session = Depends(get_db)) -> AlertSettingsOut:
    email = (req.alert_email or "").strip()
    if email and not re.fullmatch(r"[^@\s<>,;]+@[^@\s<>,;]+\.[^@\s<>,;]+", email):
        raise HTTPException(400, "Enter one valid email address")
    get_app_settings(db).alert_email = email or None
    db.commit()
    return get_alert_settings(db)


# ── Cloud storage ────────────────────────────────────────────────────────────

def _r2_configured() -> bool:
    try:
        R2StorageBackend()
        return True
    except StorageConfigurationError:
        return False


@router.get("/storage", response_model=StorageOverviewOut)
def storage_overview(db: Session = Depends(get_db)) -> StorageOverviewOut:
    counts = dict(db.query(Photo.event_id, func.count(Photo.id)).group_by(Photo.event_id).all())
    migrations = {(row.event_id, row.asset_type): row for row in db.query(EventAssetMigration)}
    return StorageOverviewOut(
        r2_configured=_r2_configured(),
        previews_backend=get_proof_storage_backend_name(),
        originals_backend=get_original_storage_backend_name(),
        events=[
            StorageEventOut(
                event_id=event.id, name=event.name, status=event.status,
                photo_count=counts.get(event.id, 0),
                preview_bytes=sum(server_file_sizes("proofs", event.slug).values()),
                original_bytes=sum(server_file_sizes("originals", event.slug).values()),
                previews=_migration_out(AssetType.PROOFS, migrations.get((event.id, AssetType.PROOFS))),
                originals=_migration_out(AssetType.ORIGINALS, migrations.get((event.id, AssetType.ORIGINALS))),
            )
            for event in db.query(Event).order_by(Event.date.desc(), Event.id.desc())
        ],
    )


@router.post("/storage/copy-all/{kind}", response_model=StorageCopyAllOut)
def copy_all(kind: str, db: Session = Depends(get_db)) -> StorageCopyAllOut:
    """Queue every event whose copy is missing, failed or out of date."""
    if kind not in {"proofs", "originals"}:
        raise HTTPException(404, "Unknown photo type")
    if not _r2_configured():
        raise HTTPException(409, "Cloud storage is not set up on this server")
    asset_type = AssetType.PROOFS if kind == "proofs" else AssetType.ORIGINALS
    migrations = {(row.event_id, row.asset_type): row for row in db.query(EventAssetMigration)}
    active = {AssetMigrationStatus.QUEUED, AssetMigrationStatus.RUNNING}
    with_photos = {row[0] for row in db.query(Photo.event_id).distinct()}

    wanted, skipped = [], []
    for event in db.query(Event).order_by(Event.date.desc(), Event.id.desc()):
        current = migrations.get((event.id, asset_type))
        if event.id not in with_photos or (current and (
            current.status in active
            or (current.status == AssetMigrationStatus.READY and not current.needs_recheck)
        )):
            continue
        previews = migrations.get((event.id, AssetType.PROOFS))
        if asset_type == AssetType.ORIGINALS and (
            event.status == EventStatus.ARCHIVED
            or previews is None or previews.status != AssetMigrationStatus.READY
        ):
            skipped.append(event.name)
            continue
        wanted.append(event.id)
    for event_id in wanted:
        _queue_asset_migration(event_id, asset_type, db)
    return StorageCopyAllOut(queued=len(wanted), skipped=skipped)
