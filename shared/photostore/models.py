import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    JSON,
    String,
    UniqueConstraint,
    false,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import DeclarativeBase, relationship

from .email_types import CommunicationKind, CommunicationStatus


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class EventStatus(str, enum.Enum):
    DRAFT = "DRAFT"
    ACTIVE = "ACTIVE"
    ARCHIVED = "ARCHIVED"


class PhotoState(str, enum.Enum):
    READY = "READY"
    ARCHIVED_ONLY = "ARCHIVED_ONLY"
    MISSING = "MISSING"


class OrderStatus(str, enum.Enum):
    PENDING = "PENDING"
    PAID = "PAID"
    BUILDING = "BUILDING"
    READY = "READY"
    FAILED = "FAILED"
    EXPIRED = "EXPIRED"


class DeliveryZipStatus(str, enum.Enum):
    NOT_REQUESTED = "NOT_REQUESTED"
    BUILDING = "BUILDING"
    READY = "READY"
    EXPIRED = "EXPIRED"
    FAILED = "FAILED"


class AssetType(str, enum.Enum):
    PROOFS = "PROOFS"
    ORIGINALS = "ORIGINALS"


class AssetMigrationStatus(str, enum.Enum):
    NOT_STARTED = "NOT_STARTED"
    QUEUED = "QUEUED"
    RUNNING = "RUNNING"
    READY = "READY"
    FAILED = "FAILED"


# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------


class Event(Base):
    __tablename__ = "events"

    id = Column(Integer, primary_key=True)
    slug = Column(String, unique=True, nullable=False, index=True)
    name = Column(String, nullable=False)
    date = Column(DateTime(timezone=True), nullable=False)
    location = Column(String)
    status = Column(Enum(EventStatus), nullable=False, default=EventStatus.ACTIVE)
    is_password_protected = Column(Boolean, nullable=False, default=False)
    access_password_hash = Column(String)
    access_hint = Column(String)
    public_until = Column(DateTime(timezone=True))
    archive_after = Column(DateTime(timezone=True))
    photo_price_pence = Column(Integer)
    cover_path = Column(String)
    cover_updated_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), default=utcnow)

    photos = relationship("Photo", back_populates="event")
    asset_migrations = relationship(
        "EventAssetMigration",
        back_populates="event",
        cascade="all, delete-orphan",
    )


class EventAssetMigration(Base):
    __tablename__ = "event_asset_migrations"

    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True)
    asset_type = Column(Enum(AssetType), nullable=False)
    status = Column(
        Enum(AssetMigrationStatus),
        nullable=False,
        default=AssetMigrationStatus.NOT_STARTED,
    )
    total_count = Column(Integer, nullable=False, default=0)
    migrated_count = Column(Integer, nullable=False, default=0)
    skipped_count = Column(Integer, nullable=False, default=0)
    failed_count = Column(Integer, nullable=False, default=0)
    started_at = Column(DateTime(timezone=True))
    completed_at = Column(DateTime(timezone=True))
    error = Column(String(1000))
    last_photo_id = Column(String)  # resume point between time slices
    heartbeat_at = Column(DateTime(timezone=True))
    # Set when photos change after (or during) a copy, so READY is not trusted.
    needs_recheck = Column(Boolean, nullable=False, default=False, server_default=false())

    event = relationship("Event", back_populates="asset_migrations")

    __table_args__ = (
        UniqueConstraint("event_id", "asset_type", name="uq_event_asset_migrations_event_type"),
    )


class Photo(Base):
    __tablename__ = "photos"

    # id matches the filename stem (e.g. "DSC_0001")
    id = Column(String, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False, index=True)
    captured_at = Column(DateTime(timezone=True))
    proof_path = Column(String, nullable=False)      # e.g. proofs/<slug>/<id>.jpg
    original_path = Column(String, nullable=False)   # e.g. originals/<slug>/<id>.jpg
    state = Column(Enum(PhotoState), nullable=False, default=PhotoState.READY)
    preview_width = Column(Integer)
    preview_height = Column(Integer)
    is_hidden = Column(Boolean, nullable=False, default=False, server_default=false())
    # Set for a preview that reuses a deleted photo's number, until its original
    # shows whether it is the deleted picture with a new watermark.
    hidden_until_original = Column(Boolean, nullable=False, default=False, server_default=false())
    # Hand-corrected bibs survive later automatic tag uploads.
    bibs_edited = Column(Boolean, nullable=False, default=False, server_default=false())

    event = relationship("Event", back_populates="photos")
    tags = relationship("PhotoTag", back_populates="photo")


class DeletedPhoto(Base):
    """A picture the operator deleted, recognised by content when it is sent again.

    photo_id is only the number it had: the desktop app can reuse it for another picture.
    """

    __tablename__ = "deleted_photos"

    id = Column(Integer, primary_key=True)
    event_id = Column(Integer, ForeignKey("events.id", ondelete="CASCADE"), nullable=False, index=True)
    photo_id = Column(String, nullable=False)
    proof_sha256 = Column(String(64))
    original_sha256 = Column(String(64))
    deleted_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class PhotoTag(Base):
    __tablename__ = "photo_tags"

    id = Column(Integer, primary_key=True)
    photo_id = Column(String, ForeignKey("photos.id"), nullable=False, index=True)
    tag_type = Column(String, nullable=False)   # e.g. "bib"
    value = Column(String, nullable=False)       # e.g. "123"
    confidence = Column(Float)

    __table_args__ = (UniqueConstraint("photo_id", "tag_type", "value"),)

    photo = relationship("Photo", back_populates="tags")


class Cart(Base):
    __tablename__ = "carts"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    event_id = Column(Integer, ForeignKey("events.id"), nullable=False)
    email = Column(String)
    items_json = Column(JSON, nullable=False)   # list[str] of photo_id
    created_at = Column(DateTime(timezone=True), default=utcnow)
    expires_at = Column(DateTime(timezone=True))


class Order(Base):
    __tablename__ = "orders"

    id = Column(Integer, primary_key=True)
    cart_id = Column(UUID(as_uuid=True), ForeignKey("carts.id"), nullable=True, index=True)
    stripe_session_id = Column(String, unique=True, nullable=False, index=True)
    stripe_payment_intent_id = Column(String)
    email = Column(String, nullable=False)
    status = Column(Enum(OrderStatus), nullable=False, default=OrderStatus.PENDING)
    currency = Column(String, nullable=False, default="GBP")
    stripe_amount_subtotal_pence = Column(Integer)
    stripe_discount_pence = Column(Integer)
    stripe_tax_pence = Column(Integer)
    stripe_shipping_pence = Column(Integer)
    stripe_amount_paid_pence = Column(Integer)
    stripe_amount_refunded_pence = Column(Integer, nullable=False, default=0)
    stripe_pricing_status = Column(String, nullable=False, default="UNSYNCED")
    stripe_pricing_error = Column(String)
    stripe_pricing_synced_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), default=utcnow)
    paid_at = Column(DateTime(timezone=True))
    originals_waiting_since = Column(DateTime(timezone=True))

    items = relationship("OrderItem", back_populates="order")
    delivery = relationship("Delivery", back_populates="order", uselist=False)
    communications = relationship("Communication", back_populates="order")
    activities = relationship("OrderActivity", back_populates="order")
    stripe_events = relationship("StripeEvent", back_populates="order")
    discounts = relationship("OrderDiscount", back_populates="order", cascade="all, delete-orphan")
    refunds = relationship("OrderRefund", back_populates="order", cascade="all, delete-orphan")


class OrderItem(Base):
    __tablename__ = "order_items"

    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False, index=True)
    photo_id = Column(String, ForeignKey("photos.id"), nullable=False)
    unit_price_pence = Column(Integer, nullable=False)
    discount_applied_pence = Column(Integer, nullable=False, default=0)

    order = relationship("Order", back_populates="items")
    photo = relationship("Photo")


class OrderDiscount(Base):
    __tablename__ = "order_discounts"

    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False, index=True)
    stripe_discount_id = Column(String, index=True)
    stripe_promotion_code_id = Column(String, index=True)
    promotion_code = Column(String, index=True)
    stripe_coupon_id = Column(String)
    amount_pence = Column(Integer)
    currency = Column(String, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    order = relationship("Order", back_populates="discounts")

    __table_args__ = (
        UniqueConstraint("order_id", "stripe_discount_id", name="uq_order_discounts_order_stripe_id"),
    )


class OrderRefund(Base):
    __tablename__ = "order_refunds"

    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False, index=True)
    stripe_refund_id = Column(String, unique=True, nullable=False, index=True)
    amount_pence = Column(Integer, nullable=False)
    currency = Column(String, nullable=False)
    status = Column(String, nullable=False)
    reason = Column(String)
    stripe_created_at = Column(DateTime(timezone=True))
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    order = relationship("Order", back_populates="refunds")


class Delivery(Base):
    __tablename__ = "deliveries"

    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id"), unique=True, nullable=False)
    token = Column(String, unique=True, nullable=False, index=True)
    zip_path = Column(String)                         # e.g. zips/order-123.zip
    event_slug = Column(String, nullable=False)        # for Content-Disposition filename
    expires_at = Column(DateTime(timezone=True), nullable=False)
    max_downloads = Column(Integer, nullable=False, default=5)
    download_count = Column(Integer, nullable=False, default=0)
    zip_status = Column(
        Enum(DeliveryZipStatus),
        nullable=False,
        default=DeliveryZipStatus.NOT_REQUESTED,
    )
    zip_created_at = Column(DateTime(timezone=True))
    zip_expires_at = Column(DateTime(timezone=True))
    zip_deleted_at = Column(DateTime(timezone=True))
    zip_error = Column(String)
    created_at = Column(DateTime(timezone=True), default=utcnow)

    order = relationship("Order", back_populates="delivery")


class RecoveryActivation(Base):
    __tablename__ = "recovery_activation"
    id = Column(Integer, primary_key=True)
    activated_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)


class RecoveryJob(Base):
    __tablename__ = "recovery_jobs"
    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id", ondelete="CASCADE"), nullable=False, index=True)
    kind = Column(String, nullable=False)
    target_id = Column(Integer, nullable=False)
    status = Column(String, nullable=False, default="PENDING")
    attempts = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    last_attempt_at = Column(DateTime(timezone=True))
    next_attempt_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)
    error = Column(String)
    __table_args__ = (UniqueConstraint("kind", "target_id", name="uq_recovery_target"),)


class Communication(Base):
    __tablename__ = "communications"

    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=True, index=True)
    kind = Column(Enum(CommunicationKind), nullable=False)
    provider = Column(String, nullable=False)
    recipient_email = Column(String, nullable=False)
    subject = Column(String, nullable=False)
    template_key = Column(String, nullable=False)
    body_text = Column(String, nullable=True)
    body_html = Column(String, nullable=True)
    provider_message_id = Column(String, nullable=True, index=True)
    status = Column(Enum(CommunicationStatus), nullable=False, default=CommunicationStatus.QUEUED)
    error_message = Column(String, nullable=True)
    metadata_json = Column(JSON, nullable=True)
    provider_response_json = Column(JSON, nullable=True)
    initiated_by = Column(String, nullable=True)
    dedupe_key = Column(String, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    sent_at = Column(DateTime(timezone=True), nullable=True)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)

    order = relationship("Order", back_populates="communications")

    __table_args__ = (
        Index("ix_communications_order_id_kind", "order_id", "kind"),
        # Partial unique index on dedupe_key (non-null only) — enforced via migration DDL
    )


class OrderActivity(Base):
    __tablename__ = "order_activity"

    id = Column(Integer, primary_key=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=True, index=True)
    actor = Column(String, nullable=False, default="system")
    action = Column(String, nullable=False)
    message = Column(String, nullable=False)
    metadata_json = Column(JSON, nullable=True)
    created_at = Column(DateTime(timezone=True), default=utcnow)

    order = relationship("Order", back_populates="activities")

    __table_args__ = (
        Index("ix_order_activity_order_id_created_at", "order_id", "created_at"),
    )


class StripeEvent(Base):
    __tablename__ = "stripe_events"

    id = Column(Integer, primary_key=True)
    stripe_event_id = Column(String, unique=True, nullable=False, index=True)
    event_type = Column(String, nullable=False, index=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=True, index=True)
    stripe_session_id = Column(String, nullable=True, index=True)
    payment_intent_id = Column(String, nullable=True, index=True)
    livemode = Column(Boolean, nullable=False, default=False)
    payload_json = Column(JSON, nullable=False)
    processing_status = Column(String, nullable=False, default="RECEIVED")
    error_message = Column(String, nullable=True)
    stripe_created_at = Column(DateTime(timezone=True), nullable=True)
    received_at = Column(DateTime(timezone=True), default=utcnow)

    order = relationship("Order", back_populates="stripe_events")


class AttentionNotice(Base):
    """What the operator has been told about, or dismissed, for each open problem."""

    __tablename__ = "attention_notices"

    key = Column(String, primary_key=True)
    first_seen_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    last_seen_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    notified_at = Column(DateTime(timezone=True))
    dismissed_at = Column(DateTime(timezone=True))


class AppSettings(Base):
    __tablename__ = "app_settings"

    id = Column(Integer, primary_key=True)
    default_photo_price_pence = Column(Integer, nullable=False, default=500)
    currency = Column(String, nullable=False, default="GBP")
    allow_stripe_promotion_codes = Column(Boolean, nullable=False, default=False)
    alert_email = Column(String)
    created_at = Column(DateTime(timezone=True), default=utcnow)
    updated_at = Column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)
