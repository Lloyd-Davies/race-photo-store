from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest


# ── Create event ──────────────────────────────────────────────────────────────

def test_create_event(admin_client):
    resp = admin_client.post("/api/admin/events", json={
        "slug": "spring-5k",
        "name": "Spring 5K 2026",
        "date": "2026-03-01T09:00:00Z",
    })
    assert resp.status_code == 200
    data = resp.json()
    assert data["slug"] == "spring-5k"
    assert "id" in data


def test_create_event_duplicate_slug(admin_client, test_event):
    resp = admin_client.post("/api/admin/events", json={
        "slug": test_event.slug,
        "name": "Duplicate",
        "date": "2026-03-01T09:00:00Z",
    })
    assert resp.status_code == 409


def test_create_event_rejects_invalid_slug(admin_client):
    resp = admin_client.post("/api/admin/events", json={
        "slug": "Spring_5K",
        "name": "Invalid Slug",
        "date": "2026-03-01T09:00:00Z",
    })
    assert resp.status_code == 422


def test_create_event_rejects_all_numeric_slug(admin_client):
    resp = admin_client.post("/api/admin/events", json={
        "slug": "12345",
        "name": "Numeric Slug",
        "date": "2026-03-01T09:00:00Z",
    })
    assert resp.status_code == 422


def test_create_event_requires_admin_token(client):
    resp = client.post("/api/admin/events", json={
        "slug": "no-auth",
        "name": "No Auth",
        "date": "2026-03-01T09:00:00Z",
    })
    assert resp.status_code == 401


def test_create_protected_event_requires_password(admin_client):
    resp = admin_client.post("/api/admin/events", json={
        "slug": "locked-without-password",
        "name": "Locked Event",
        "date": "2026-03-01T09:00:00Z",
        "is_password_protected": True,
    })
    assert resp.status_code == 400


def test_create_protected_event_sets_password_hash(admin_client, db_session):
    from photostore.models import Event

    resp = admin_client.post("/api/admin/events", json={
        "slug": "locked-with-password",
        "name": "Locked Event",
        "date": "2026-03-01T09:00:00Z",
        "is_password_protected": True,
        "access_password": "secret123",
        "access_hint": "Club code",
    })
    assert resp.status_code == 200

    created_id = resp.json()["id"]
    event = db_session.query(Event).filter(Event.id == created_id).first()
    assert event is not None
    assert event.is_password_protected is True
    assert event.access_password_hash is not None
    assert event.access_hint == "Club code"


def test_create_protected_event_sets_secret_hash(admin_client, db_session):
    from photostore.models import Event

    resp = admin_client.post("/api/admin/events", json={
        "slug": "locked-with-secret",
        "name": "Locked Event Secret",
        "date": "2026-03-01T09:00:00Z",
        "is_password_protected": True,
        "access_secret": "event-secret-123",
        "access_hint": "Team code",
    })
    assert resp.status_code == 200

    created_id = resp.json()["id"]
    event = db_session.query(Event).filter(Event.id == created_id).first()
    assert event is not None
    assert event.is_password_protected is True
    assert event.access_password_hash is not None


def test_admin_session_valid(admin_client):
    resp = admin_client.get("/api/admin/session")
    assert resp.status_code == 200
    assert resp.json() == {"ok": True}


def test_admin_login_issues_tokens(client):
    resp = client.post("/api/admin/login", json={"admin_token": "test-admin-token"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["access_token"]
    assert data["refresh_token"]
    assert data["access_expires_at"]
    assert data["refresh_expires_at"]


def test_admin_login_rejects_invalid_token(client):
    resp = client.post("/api/admin/login", json={"admin_token": "wrong-token"})
    assert resp.status_code == 401


def test_admin_refresh_rotates_session(client):
    login = client.post("/api/admin/login", json={"admin_token": "test-admin-token"})
    assert login.status_code == 200
    refresh_token = login.json()["refresh_token"]

    refresh = client.post("/api/admin/refresh", json={"refresh_token": refresh_token})
    assert refresh.status_code == 200
    data = refresh.json()
    assert data["access_token"]
    assert data["refresh_token"]

    session = client.get(
        "/api/admin/session",
        headers={"Authorization": f"Bearer {data['access_token']}"},
    )
    assert session.status_code == 200


def test_admin_session_requires_admin_token(client):
    resp = client.get("/api/admin/session")
    assert resp.status_code == 401


# ── Ingest ────────────────────────────────────────────────────────────────────

def test_ingest_photos(admin_client, db_session, test_event, tmp_path, monkeypatch):
    import os
    from photostore.config import settings
    from photostore.models import Event

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    for i in range(1, 4):
        pid = f"img-{i:03d}"
        proof = storage / "proofs" / test_event.slug / f"{pid}.jpg"
        original = storage / "originals" / test_event.slug / f"{pid}.jpg"
        proof.parent.mkdir(parents=True, exist_ok=True)
        original.parent.mkdir(parents=True, exist_ok=True)
        proof.write_bytes(b"FAKEJPEG")
        original.write_bytes(b"FAKEJPEG")

    resp = admin_client.post(f"/api/admin/events/{test_event.id}/ingest")
    assert resp.status_code == 200
    data = resp.json()
    assert data["ingested"] == 3
    assert data["skipped"] == 0
    refreshed = db_session.query(Event).filter(Event.id == test_event.id).first()
    assert refreshed.cover_path is None


def test_ingest_skips_existing_photos(admin_client, test_event, test_photos):
    # test_photos fixture monkeypatches STORAGE_ROOT and creates files + DB rows.
    # Calling ingest again should skip all 3 existing photos.
    resp = admin_client.post(f"/api/admin/events/{test_event.id}/ingest")
    assert resp.status_code == 200
    data = resp.json()
    assert data["skipped"] == 3
    assert data["ingested"] == 0


def test_ingest_unknown_event(admin_client):
    resp = admin_client.post("/api/admin/events/99999/ingest")
    assert resp.status_code == 404


def test_ingest_sets_captured_at_from_exif(admin_client, db_session, test_event, tmp_path, monkeypatch):
    from PIL import Image
    from photostore.config import settings
    from photostore.models import Photo

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    pid = "img-exif-001"
    proof = storage / "proofs" / test_event.slug / f"{pid}.jpg"
    original = storage / "originals" / test_event.slug / f"{pid}.jpg"
    proof.parent.mkdir(parents=True, exist_ok=True)
    original.parent.mkdir(parents=True, exist_ok=True)

    exif = Image.Exif()
    exif[0x0132] = "2026:05:31 09:46:43"  # DateTime/export time
    exif[0x8769] = {
        0x9003: "2026:05:30 16:57:24",  # DateTimeOriginal/capture time
        0x9004: "2026:05:30 16:57:24",  # DateTimeDigitized
        0x9011: "+01:00",               # OffsetTimeOriginal
    }

    img = Image.new("RGB", (1000, 800), color=(120, 120, 120))
    img.save(original, format="JPEG", exif=exif.tobytes())
    img.save(proof, format="JPEG", exif=exif.tobytes())

    resp = admin_client.post(f"/api/admin/events/{test_event.id}/ingest")
    assert resp.status_code == 200
    assert resp.json()["ingested"] == 1

    photo = db_session.query(Photo).filter(Photo.id == pid).first()
    assert photo is not None
    assert photo.captured_at == datetime(2026, 5, 30, 15, 57, 24, tzinfo=timezone.utc)
    assert photo.preview_width == 1000
    assert photo.preview_height == 800


def test_update_event_fields(admin_client, db_session, test_event):
    from photostore.models import Event

    resp = admin_client.patch(
        f"/api/admin/events/{test_event.id}",
        json={
            "name": "Updated Name",
            "date": "2026-03-02T10:30:00Z",
            "location": "Updated Location",
            "status": "ARCHIVED",
        },
    )
    assert resp.status_code == 200

    refreshed = db_session.query(Event).filter(Event.id == test_event.id).first()
    assert refreshed.name == "Updated Name"
    assert refreshed.location == "Updated Location"
    assert refreshed.status.value == "ARCHIVED"


def test_update_event_price_override_and_clear(admin_client, db_session, test_event):
    from photostore.models import Event

    resp = admin_client.patch(
        f"/api/admin/events/{test_event.id}",
        json={"photo_price_pence": 0},
    )
    assert resp.status_code == 200
    refreshed = db_session.query(Event).filter(Event.id == test_event.id).first()
    assert refreshed.photo_price_pence == 0

    resp = admin_client.patch(
        f"/api/admin/events/{test_event.id}",
        json={"clear_photo_price": True},
    )
    assert resp.status_code == 200
    db_session.refresh(refreshed)
    assert refreshed.photo_price_pence is None


def test_upload_event_cover_replace_and_clear(admin_client, db_session, test_event, tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from photostore.config import settings
    from photostore.models import Event

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    resp = _upload_cover(admin_client, test_event.id)
    assert resp.status_code == 200

    refreshed = db_session.query(Event).filter(Event.id == test_event.id).first()
    assert refreshed.cover_path == f"covers/{test_event.slug}/cover.jpg"
    assert refreshed.cover_updated_at is not None
    assert (storage / "covers" / test_event.slug / "cover.jpg").exists()

    listed = admin_client.get("/api/admin/events")
    assert listed.status_code == 200
    event = next(item for item in listed.json() if item["id"] == test_event.id)
    assert "cover_photo_id" not in event
    assert event["cover_url"].startswith(f"/api/events/{test_event.slug}/cover?v=")
    first_url = event["cover_url"]

    refreshed.cover_updated_at = datetime(2020, 1, 1, tzinfo=timezone.utc)
    db_session.flush()
    old_url = next(item for item in admin_client.get("/api/admin/events").json() if item["id"] == test_event.id)["cover_url"]
    assert old_url != first_url

    replace = _upload_cover(admin_client, test_event.id, color=(20, 140, 90))
    assert replace.status_code == 200
    replaced_url = next(item for item in admin_client.get("/api/admin/events").json() if item["id"] == test_event.id)["cover_url"]
    assert replaced_url != old_url

    public_cover = admin_client.get(f"/api/events/{test_event.slug}/cover")
    assert public_cover.status_code == 200
    assert public_cover.headers["X-Accel-Redirect"].endswith(f"/{test_event.slug}/cover.jpg")

    clear = admin_client.delete(f"/api/admin/events/{test_event.id}/cover")
    assert clear.status_code == 200
    db_session.refresh(refreshed)
    assert refreshed.cover_path is None
    assert refreshed.cover_updated_at is None
    assert not (storage / "covers" / test_event.slug / "cover.jpg").exists()


def test_upload_event_cover_rejects_invalid_image(admin_client, test_event, tmp_path, monkeypatch):
    from photostore.config import settings

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    resp = admin_client.put(
        f"/api/admin/events/{test_event.id}/cover",
        files={"file": ("cover.txt", b"not an image", "text/plain")},
    )
    assert resp.status_code == 400
    assert "valid image" in resp.json()["detail"]
    assert not (storage / "covers" / test_event.slug / "cover.jpg").exists()


def test_upload_event_cover_requires_admin(client, test_event):
    resp = client.put(
        f"/api/admin/events/{test_event.id}/cover",
        files={"file": ("cover.jpg", _cover_image_bytes(), "image/jpeg")},
    )
    assert resp.status_code == 401


def test_update_event_protection_requires_password(admin_client, test_event):
    resp = admin_client.patch(
        f"/api/admin/events/{test_event.id}",
        json={"is_password_protected": True},
    )
    assert resp.status_code == 400


# ── Bib tags ──────────────────────────────────────────────────────────────────

def test_upload_bib_tags(admin_client, test_event, test_photos):
    resp = admin_client.post(
        f"/api/admin/events/{test_event.id}/tags/bibs",
        json={"tags": [
            {"photo_id": test_photos[0].id, "bib": "42", "confidence": 0.99},
            {"photo_id": test_photos[1].id, "bib": "7",  "confidence": 0.85},
        ]},
    )
    assert resp.status_code == 200
    assert resp.json()["added"] == 2


def test_upload_bib_tags_idempotent(admin_client, test_event, test_photos):
    payload = {"tags": [{"photo_id": test_photos[0].id, "bib": "42", "confidence": 0.99}]}
    admin_client.post(f"/api/admin/events/{test_event.id}/tags/bibs", json=payload)
    resp = admin_client.post(f"/api/admin/events/{test_event.id}/tags/bibs", json=payload)
    assert resp.status_code == 200
    assert resp.json()["added"] == 0  # duplicate, not re-added


def test_upload_bib_tags_rejects_unknown_photo_ids(admin_client, test_event):
    resp = admin_client.post(
        f"/api/admin/events/{test_event.id}/tags/bibs",
        json={
            "tags": [
                {"photo_id": "missing-photo-001", "bib": "457", "confidence": 0.95},
            ],
        },
    )
    assert resp.status_code == 400
    assert "not found in this event" in str(resp.json().get("detail", "")).lower()


def test_upload_bib_tags_trims_and_deduplicates_equivalent_values(admin_client, db_session, test_event, test_photos):
    from photostore.models import PhotoTag

    first = {
        "tags": [{"photo_id": test_photos[0].id, "bib": " 0042 ", "confidence": 0.99}],
    }
    second = {
        "tags": [{"photo_id": test_photos[0].id, "bib": "0042", "confidence": 0.90}],
    }

    r1 = admin_client.post(f"/api/admin/events/{test_event.id}/tags/bibs", json=first)
    assert r1.status_code == 200
    assert r1.json()["added"] == 1

    r2 = admin_client.post(f"/api/admin/events/{test_event.id}/tags/bibs", json=second)
    assert r2.status_code == 200
    assert r2.json()["added"] == 0

    tag = db_session.query(PhotoTag).filter(
        PhotoTag.photo_id == test_photos[0].id,
        PhotoTag.tag_type == "bib",
    ).one()
    assert tag.value == "0042"


# ── Orders management ────────────────────────────────────────────────────────

def _create_ready_order_with_delivery(db_session, test_photos):
    from datetime import timedelta
    import uuid
    from photostore.models import Delivery, DeliveryZipStatus, Order, OrderItem, OrderStatus

    order = Order(
        stripe_session_id=f"cs_test_admin_orders_{uuid.uuid4().hex}",
        email="runner@example.com",
        status=OrderStatus.READY,
        paid_at=datetime.now(timezone.utc),
    )
    db_session.add(order)
    db_session.flush()

    for photo in test_photos:
        db_session.add(OrderItem(
            order_id=order.id,
            photo_id=photo.id,
            unit_price_pence=500,
        ))

    db_session.add(Delivery(
        order_id=order.id,
        token=str(uuid.uuid4()),
        zip_path=f"zips/order-{order.id}.zip",
        event_slug=test_photos[0].event.slug,
        expires_at=datetime.now(timezone.utc) + timedelta(days=5),
        max_downloads=5,
        download_count=3,
        zip_status=DeliveryZipStatus.READY,
        zip_created_at=datetime.now(timezone.utc),
        zip_expires_at=datetime.now(timezone.utc) + timedelta(days=3),
    ))
    db_session.flush()
    return order


def test_admin_list_orders(admin_client, db_session, test_photos):
    order = _create_ready_order_with_delivery(db_session, test_photos)

    resp = admin_client.get("/api/admin/orders")
    assert resp.status_code == 200
    data = resp.json()["orders"]
    found = next(item for item in data if item["id"] == order.id)
    assert found["subtotal_pence"] == 1500
    assert found["currency"] == "GBP"


def test_admin_get_order_detail_returns_items_and_totals(admin_client, db_session, test_photos):
    order = _create_ready_order_with_delivery(db_session, test_photos)

    resp = admin_client.get(f"/api/admin/orders/{order.id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["id"] == order.id
    assert data["subtotal_pence"] == 1500
    assert len(data["items"]) == 3
    assert {item["unit_price_pence"] for item in data["items"]} == {500}
    assert {item["line_total_pence"] for item in data["items"]} == {500}


def test_admin_reset_delivery_rotates_and_resets(admin_client, db_session, test_photos):
    from photostore.models import Delivery

    order = _create_ready_order_with_delivery(db_session, test_photos)
    delivery = db_session.query(Delivery).filter(Delivery.order_id == order.id).first()
    old_token = delivery.token

    resp = admin_client.post(
        f"/api/admin/orders/{order.id}/reset-delivery",
        json={"rotate_token": True, "days_valid": 30, "max_downloads": 7},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["download_count"] == 0
    assert data["max_downloads"] == 7
    assert old_token not in data["download_url"]


def test_admin_expire_delivery_sets_status_expired(admin_client, db_session, test_photos):
    from datetime import datetime, timezone
    from photostore.models import Delivery, Order

    order = _create_ready_order_with_delivery(db_session, test_photos)

    resp = admin_client.post(f"/api/admin/orders/{order.id}/expire-delivery")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "EXPIRED"

    delivery = db_session.query(Delivery).filter(Delivery.order_id == order.id).first()
    db_order = db_session.query(Order).filter(Order.id == order.id).first()
    assert delivery.expires_at <= datetime.now(timezone.utc)
    assert db_order.status.value == "EXPIRED"


@pytest.mark.parametrize("zip_status, expected", [("READY", "READY"), ("BUILDING", "NOT_REQUESTED")])
def test_admin_reset_delivery_restores_expired_order(
    admin_client, db_session, test_photos, zip_status, expected
):
    from photostore.models import Delivery, DeliveryZipStatus
    from photostore.order_access import create_order_access_token

    order = _create_ready_order_with_delivery(db_session, test_photos)
    delivery = db_session.query(Delivery).filter(Delivery.order_id == order.id).one()
    delivery.zip_status = DeliveryZipStatus(zip_status)
    db_session.flush()
    assert admin_client.post(f"/api/admin/orders/{order.id}/expire-delivery").status_code == 200

    resp = admin_client.post(
        f"/api/admin/orders/{order.id}/reset-delivery",
        json={"rotate_token": True, "days_valid": 30},
    )
    assert resp.status_code == 200
    assert resp.json()["status"] == "READY"
    assert resp.json()["zip_status"] == expected

    token, _ = create_order_access_token(order.id)
    customer = admin_client.get(f"/api/orders/{order.id}", headers={"X-Order-Access": token}).json()
    assert customer["status"] == "READY"
    assert len(customer["items"]) == len(test_photos)


def test_admin_reset_delivery_does_not_email_refunded_order(
    admin_client, db_session, test_photos, monkeypatch
):
    from photostore.config import settings
    from photostore.models import Communication

    monkeypatch.setattr(settings, "EMAIL_ENABLED", True)
    order = _create_ready_order_with_delivery(db_session, test_photos)
    order.stripe_amount_refunded_pence = 500
    db_session.flush()

    resp = admin_client.post(
        f"/api/admin/orders/{order.id}/reset-delivery", json={"rotate_token": True, "days_valid": 30}
    )
    assert resp.status_code == 200
    assert db_session.query(Communication).filter_by(order_id=order.id).count() == 0


def test_admin_rebuild_zip_enqueues_and_clears_delivery(
    admin_client,
    db_session,
    test_photos,
    mock_celery_send_task,
):
    from photostore.models import Delivery, DeliveryZipStatus, Order

    order = _create_ready_order_with_delivery(db_session, test_photos)
    delivery = db_session.query(Delivery).filter(Delivery.order_id == order.id).first()
    old_token = delivery.token

    resp = admin_client.post(f"/api/admin/orders/{order.id}/rebuild-zip")
    assert resp.status_code == 200
    assert resp.json()["status"] == "READY"
    assert resp.json()["zip_status"] == "BUILDING"

    remaining = db_session.query(Delivery).filter(Delivery.order_id == order.id).first()
    db_order = db_session.query(Order).filter(Order.id == order.id).first()
    assert remaining is not None
    assert remaining.token == old_token
    assert remaining.zip_status == DeliveryZipStatus.BUILDING
    assert remaining.zip_error is None
    assert db_order.status.value == "READY"

    mock_celery_send_task.assert_called_with("tasks.build_zip.build_zip", args=[order.id])


def test_admin_metrics_returns_order_revenue_delivery_and_email_health(admin_client, db_session, test_photos):
    from photostore.models import Communication, CommunicationKind, CommunicationStatus

    order = _create_ready_order_with_delivery(db_session, test_photos)
    db_session.add(Communication(
        order_id=order.id,
        kind=CommunicationKind.DOWNLOAD_READY,
        status=CommunicationStatus.FAILED,
        provider="brevo",
        recipient_email=order.email,
        subject="Failed message",
        template_key="DOWNLOAD_READY",
    ))
    db_session.flush()

    resp = admin_client.get("/api/admin/metrics?range=all")
    assert resp.status_code == 200
    data = resp.json()
    assert data["totals"]["paid_orders"] >= 1
    assert data["totals"]["items_sold"] >= 3
    assert data["money"][0]["gross_sales_pence"] >= 1500
    assert data["money"][0]["paid_revenue_pence"] == 0
    assert data["pricing_coverage"]["unsynced_orders"] >= 1
    assert any(row["key"] == "READY" for row in data["status_breakdown"])
    assert any(row["key"] == "READY" for row in data["delivery_health"])
    assert any(row["key"] == "FAILED" for row in data["email_health"])
    assert data["top_events"][0]["event_slug"] == test_photos[0].event.slug


def test_admin_metrics_event_filter_and_missing_event(admin_client, db_session, test_event, test_photos):
    _create_ready_order_with_delivery(db_session, test_photos)

    resp = admin_client.get(f"/api/admin/metrics?range=all&event_id={test_event.id}")
    assert resp.status_code == 200
    assert resp.json()["event_id"] == test_event.id

    missing = admin_client.get("/api/admin/metrics?range=all&event_id=999999")
    assert missing.status_code == 404


def test_admin_metrics_reports_stripe_webhook_health(admin_client, db_session, monkeypatch):
    from photostore.config import settings
    from photostore.models import StripeEvent

    monkeypatch.setattr(settings, "STRIPE_WEBHOOK_SECRET", "whsec_health_test")
    db_session.add_all([
        StripeEvent(
            stripe_event_id="evt_health_processed",
            event_type="checkout.session.completed",
            livemode=True,
            payload_json={},
            processing_status="PROCESSED",
        ),
        StripeEvent(
            stripe_event_id="evt_health_ignored",
            event_type="customer.created",
            livemode=True,
            payload_json={},
            processing_status="IGNORED",
        ),
    ])
    db_session.commit()

    resp = admin_client.get("/api/admin/metrics?range=all")

    assert resp.status_code == 200
    health = resp.json()["stripe_webhook_health"]
    assert health["secret_configured"] is True
    assert health["last_valid_event_at"] is not None
    assert health["last_event_type"] in {
        "checkout.session.completed",
        "customer.created",
    }
    assert health["valid_events_24h"] == 2
    assert health["processed_events_24h"] == 1
    assert health["ignored_events_24h"] == 1


def test_admin_metrics_uses_stripe_collected_discount_refund_and_promotion(
    admin_client, db_session, test_photos
):
    from photostore.models import OrderDiscount, OrderRefund

    order = _create_ready_order_with_delivery(db_session, test_photos)
    order.stripe_amount_subtotal_pence = 1500
    order.stripe_discount_pence = 300
    order.stripe_tax_pence = 0
    order.stripe_shipping_pence = 0
    order.stripe_amount_paid_pence = 1200
    order.stripe_amount_refunded_pence = 200
    order.stripe_pricing_status = "SYNCED"
    db_session.add(OrderDiscount(
        order_id=order.id,
        stripe_discount_id="di_metrics",
        stripe_promotion_code_id="promo_metrics",
        promotion_code="SAVE20",
        amount_pence=300,
        currency="GBP",
    ))
    db_session.add(OrderRefund(
        order_id=order.id,
        stripe_refund_id="re_metrics",
        amount_pence=200,
        currency="GBP",
        status="succeeded",
        stripe_created_at=datetime.now(timezone.utc),
    ))
    db_session.commit()

    resp = admin_client.get("/api/admin/metrics?range=all")

    assert resp.status_code == 200
    data = resp.json()
    gbp = next(row for row in data["money"] if row["currency"] == "GBP")
    assert gbp["gross_sales_pence"] == 1500
    assert gbp["paid_revenue_pence"] == 1200
    assert gbp["discount_pence"] == 300
    assert gbp["refunded_pence"] == 200
    assert gbp["net_revenue_pence"] == gbp["paid_revenue_pence"] - gbp["refunded_pence"]
    promo = next(row for row in data["promotion_codes"] if row["promotion_code"] == "SAVE20")
    assert promo["order_count"] == 1
    assert data["pricing_coverage"]["authoritative_orders"] >= 1


def test_admin_queues_missing_stripe_pricing_backfill(
    admin_client, db_session, test_photos, mock_celery_send_task, monkeypatch
):
    from photostore.config import settings

    monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", "sk_test_fake")
    order = _create_ready_order_with_delivery(db_session, test_photos)
    db_session.commit()

    resp = admin_client.post("/api/admin/stripe/pricing-sync?scope=missing&limit=100")

    assert resp.status_code == 200
    assert resp.json()["orders_queued"] >= 1
    db_session.refresh(order)
    assert order.stripe_pricing_status == "QUEUED"
    mock_celery_send_task.assert_any_call(
        "tasks.sync_stripe_pricing.sync_stripe_pricing",
        args=[order.id],
    )

    duplicate = admin_client.post("/api/admin/stripe/pricing-sync?scope=missing&limit=100")
    assert duplicate.status_code == 200
    assert duplicate.json()["orders_queued"] == 0


def test_admin_list_orders_filters_paginates_and_searches_in_db(admin_client, db_session, test_photos):
    order = _create_ready_order_with_delivery(db_session, test_photos)

    resp = admin_client.get(
        "/api/admin/orders",
        params={
            "q": "runner@example.com",
            "zip_status": "READY",
            "page_size": 1,
            "page": 1,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] >= 1
    assert data["page"] == 1
    assert data["page_size"] == 1
    assert data["orders"][0]["id"] == order.id
    assert data["orders"][0]["zip_status"] == "READY"


def test_admin_orders_export_returns_csv(admin_client, db_session, test_photos):
    order = _create_ready_order_with_delivery(db_session, test_photos)

    resp = admin_client.get("/api/admin/orders/export")
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("text/csv")
    assert "order_id,status,zip_status" in resp.text
    assert f"{order.id},READY,READY" in resp.text


def test_admin_order_timeline_includes_admin_activity(admin_client, db_session, test_photos):
    order = _create_ready_order_with_delivery(db_session, test_photos)

    reset = admin_client.post(
        f"/api/admin/orders/{order.id}/reset-delivery",
        json={"rotate_token": False, "days_valid": 30},
    )
    assert reset.status_code == 200

    resp = admin_client.get(f"/api/admin/orders/{order.id}/timeline")
    assert resp.status_code == 200
    actions = [entry["action"] for entry in resp.json()["entries"]]
    assert "DELIVERY_RESET" in actions


def test_admin_stripe_sync_unconfigured_returns_status(admin_client, db_session, test_photos):
    order = _create_ready_order_with_delivery(db_session, test_photos)

    resp = admin_client.post(f"/api/admin/orders/{order.id}/stripe-sync")
    assert resp.status_code == 200
    assert resp.json()["status"] == "unconfigured"


def test_admin_stripe_sync_marks_pending_order_ready(
    admin_client, db_session, test_photos, monkeypatch
):
    from unittest.mock import patch
    from photostore.config import settings
    from photostore.models import Delivery, Order, OrderItem, OrderStatus

    monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", "sk_test_fake")
    order = Order(
        stripe_session_id="cs_test_sync",
        email="runner@example.com",
        status=OrderStatus.PENDING,
    )
    db_session.add(order)
    db_session.flush()
    for photo in test_photos:
        db_session.add(OrderItem(order_id=order.id, photo_id=photo.id, unit_price_pence=500))
    db_session.flush()

    with patch("app.routes.admin.stripe.checkout.Session.retrieve", return_value={
        "id": "cs_test_sync",
        "status": "complete",
        "payment_status": "paid",
        "payment_intent": "pi_sync",
        "customer_email": "runner@example.com",
    }):
        resp = admin_client.post(f"/api/admin/orders/{order.id}/stripe-sync")

    assert resp.status_code == 200
    assert resp.json()["status"] == "updated"
    db_session.refresh(order)
    assert order.status == OrderStatus.READY
    assert order.stripe_payment_intent_id == "pi_sync"
    assert db_session.query(Delivery).filter(Delivery.order_id == order.id).first() is not None


def test_admin_stripe_sync_email_enqueue_failure_keeps_order_ready(
    admin_client, db_session, test_photos, mock_celery_send_task, monkeypatch
):
    from unittest.mock import patch
    from photostore.config import settings
    from photostore.models import (
        Communication,
        CommunicationStatus,
        Order,
        OrderActivity,
        OrderItem,
        OrderStatus,
    )

    monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", "sk_test_fake")
    monkeypatch.setattr(settings, "EMAIL_ENABLED", True)
    mock_celery_send_task.side_effect = RuntimeError("broker unavailable")
    order = Order(
        stripe_session_id="cs_test_sync_queue_failure",
        email="runner@example.com",
        status=OrderStatus.PENDING,
    )
    db_session.add(order)
    db_session.flush()
    for photo in test_photos:
        db_session.add(OrderItem(order_id=order.id, photo_id=photo.id, unit_price_pence=500))
    db_session.commit()

    with patch("app.routes.admin.stripe.checkout.Session.retrieve", return_value={
        "id": order.stripe_session_id,
        "status": "complete",
        "payment_status": "paid",
        "payment_intent": "pi_sync_queue_failure",
        "customer_email": order.email,
    }):
        resp = admin_client.post(f"/api/admin/orders/{order.id}/stripe-sync")

    assert resp.status_code == 200
    assert resp.json()["status"] == "updated"
    db_session.refresh(order)
    assert order.status == OrderStatus.READY
    communication = db_session.query(Communication).filter(
        Communication.order_id == order.id
    ).one()
    assert communication.status == CommunicationStatus.FAILED
    assert db_session.query(OrderActivity).filter(
        OrderActivity.order_id == order.id,
        OrderActivity.action == "EMAIL_QUEUE_FAILED",
    ).count() == 1


def test_admin_stripe_reconcile_email_enqueue_failure_keeps_order_ready(
    admin_client, db_session, test_photos, mock_celery_send_task, monkeypatch
):
    from unittest.mock import patch
    from photostore.config import settings
    from photostore.models import Communication, CommunicationStatus, Order, OrderItem, OrderStatus

    monkeypatch.setattr(settings, "STRIPE_SECRET_KEY", "sk_test_fake")
    monkeypatch.setattr(settings, "EMAIL_ENABLED", True)
    mock_celery_send_task.side_effect = RuntimeError("broker unavailable")
    order = Order(
        stripe_session_id="cs_test_reconcile_queue_failure",
        email="runner@example.com",
        status=OrderStatus.PENDING,
        created_at=datetime.now(timezone.utc) - timedelta(hours=1),
    )
    db_session.add(order)
    db_session.flush()
    for photo in test_photos:
        db_session.add(OrderItem(order_id=order.id, photo_id=photo.id, unit_price_pence=500))
    db_session.commit()

    with patch("app.routes.admin.stripe.checkout.Session.retrieve", return_value={
        "id": order.stripe_session_id,
        "status": "complete",
        "payment_status": "paid",
        "payment_intent": "pi_reconcile_queue_failure",
        "customer_email": order.email,
    }):
        resp = admin_client.post("/api/admin/stripe/reconcile")

    assert resp.status_code == 200
    assert resp.json()["orders_updated"] == 1
    db_session.refresh(order)
    assert order.status == OrderStatus.READY
    communication = db_session.query(Communication).filter(
        Communication.order_id == order.id
    ).one()
    assert communication.status == CommunicationStatus.FAILED


def test_admin_stripe_reconcile_unconfigured_returns_status(admin_client):
    resp = admin_client.post("/api/admin/stripe/reconcile")
    assert resp.status_code == 200
    assert resp.json()["status"] == "unconfigured"


# ── Admin events list (S2) ────────────────────────────────────────────────────

def test_list_admin_events_returns_all_statuses(admin_client, db_session, test_event):
    from photostore.models import Event, EventStatus

    archived = Event(
        slug="archived-5k",
        name="Old Race",
        date="2024-01-01T09:00:00Z",
        status=EventStatus.ARCHIVED,
    )
    db_session.add(archived)
    db_session.flush()

    resp = admin_client.get("/api/admin/events")
    assert resp.status_code == 200
    slugs = [e["slug"] for e in resp.json()]
    assert test_event.slug in slugs
    assert "archived-5k" in slugs
    current = next(e for e in resp.json() if e["slug"] == test_event.slug)
    assert current["effective_photo_price_pence"] == 500
    assert current["currency"] == "GBP"


def test_event_photo_status_reports_missing_files_and_bibs(
    admin_client, db_session, test_event, test_photos, tmp_path, monkeypatch
):
    from photostore.config import settings
    from photostore.models import PhotoState, PhotoTag

    monkeypatch.setattr(settings, "STORAGE_ROOT", str(tmp_path))
    first, second, third = test_photos
    for photo in test_photos:
        photo.captured_at = None
    first.captured_at = datetime(2026, 1, 1, 10, tzinfo=timezone.utc)
    second.captured_at = datetime(2026, 1, 1, 11, tzinfo=timezone.utc)
    third.state = PhotoState.MISSING
    for key, size in ((first.proof_path, 10), (second.proof_path, 20), (first.original_path, 300)):
        (tmp_path / key).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / key).write_bytes(b"x" * size)
    db_session.add_all([
        PhotoTag(photo_id=first.id, tag_type="bib", value="1"),
        PhotoTag(photo_id=first.id, tag_type="bib", value="2"),
    ])
    db_session.flush()

    summary = admin_client.get(f"/api/admin/events/{test_event.id}/photo-summary").json()
    assert summary["photo_count"] == 3
    assert summary["missing_preview_count"] == 1
    assert summary["missing_original_count"] == 2  # one never uploaded, one lost from disk
    assert summary["bib_photo_count"] == 1
    assert summary["untimed_photo_count"] == 1
    assert summary["first_captured_at"].startswith("2026-01-01T10:00")
    assert summary["last_captured_at"].startswith("2026-01-01T11:00")
    assert (summary["preview_bytes"], summary["original_bytes"]) == (30, 300)

    # Once originals are served remotely, absence from this disk is not a fault.
    monkeypatch.setattr(settings, "ORIGINAL_STORAGE_BACKEND", "r2")
    summary = admin_client.get(f"/api/admin/events/{test_event.id}/photo-summary").json()
    assert summary["missing_original_count"] == 1

    row = next(e for e in admin_client.get("/api/admin/events").json() if e["id"] == test_event.id)
    assert (row["photo_count"], row["missing_original_count"], row["bib_photo_count"]) == (3, 1, 1)


def test_event_photo_summary_unknown_event(admin_client):
    assert admin_client.get("/api/admin/events/999999/photo-summary").status_code == 404


def test_event_photo_summary_requires_admin(client, test_event):
    assert client.get(f"/api/admin/events/{test_event.id}/photo-summary").status_code == 401


def test_list_admin_events_counts_each_order_once(admin_client, db_session, test_event, test_photos):
    _create_ready_order_with_delivery(db_session, test_photos)
    row = next(e for e in admin_client.get("/api/admin/events").json() if e["id"] == test_event.id)
    assert row["order_count"] == 1


def test_list_admin_events_requires_admin(client):
    resp = client.get("/api/admin/events")
    assert resp.status_code == 401


# ── Photo IDs endpoint (S3) ───────────────────────────────────────────────────

def test_get_photo_ids(admin_client, test_event, test_photos):
    resp = admin_client.get(f"/api/admin/events/{test_event.id}/photo_ids")
    assert resp.status_code == 200
    data = resp.json()
    assert "photo_ids" in data
    assert set(data["photo_ids"]) == {p.id for p in test_photos}


def test_get_photo_ids_empty_event(admin_client, test_event):
    resp = admin_client.get(f"/api/admin/events/{test_event.id}/photo_ids")
    assert resp.status_code == 200
    assert resp.json()["photo_ids"] == []


def test_get_photo_ids_unknown_event(admin_client):
    resp = admin_client.get("/api/admin/events/99999/photo_ids")
    assert resp.status_code == 404


def test_get_photo_upload_status_all_records(admin_client, test_event, test_photos):
    resp = admin_client.get(f"/api/admin/events/{test_event.id}/photos/upload_status")
    assert resp.status_code == 200

    photos = resp.json()["photos"]
    assert {p["photo_id"] for p in photos} == {p.id for p in test_photos}
    assert all(p["record_exists"] is True for p in photos)
    assert all(p["proof_file_exists"] is True for p in photos)
    assert all(p["original_file_exists"] is True for p in photos)


def test_get_photo_upload_status_requested_missing_ids(admin_client, test_event, test_photos):
    existing_id = test_photos[0].id
    resp = admin_client.get(
        f"/api/admin/events/{test_event.id}/photos/upload_status",
        params=[("photo_ids", existing_id), ("photo_ids", "missing-001")],
    )
    assert resp.status_code == 200

    by_id = {row["photo_id"]: row for row in resp.json()["photos"]}
    assert by_id[existing_id]["record_exists"] is True
    assert by_id[existing_id]["proof_file_exists"] is True
    assert by_id["missing-001"]["record_exists"] is False
    assert by_id["missing-001"]["proof_file_exists"] is False
    assert by_id["missing-001"]["original_file_exists"] is False
    assert by_id["missing-001"]["state"] is None


def test_get_photo_upload_status_unknown_event(admin_client):
    resp = admin_client.get("/api/admin/events/99999/photos/upload_status")
    assert resp.status_code == 404


# ── Delete event endpoint (S4) ────────────────────────────────────────────────

def test_delete_event_removes_photos_and_tags(admin_client, db_session, test_event, test_photos):
    from photostore.models import Event, Photo, PhotoTag

    # Add a bib tag
    db_session.add(PhotoTag(photo_id=test_photos[0].id, tag_type="bib", value="42", confidence=0.9))
    test_event.cover_path = f"covers/{test_event.slug}/cover.jpg"
    db_session.flush()

    resp = admin_client.delete(f"/api/admin/events/{test_event.id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["photos_deleted"] == 3
    assert data["tags_deleted"] == 1
    assert data["orders_affected"] == 0
    assert data["files_deleted"] is False

    assert db_session.query(Event).filter(Event.id == test_event.id).first() is None
    assert db_session.query(Photo).filter(Photo.event_id == test_event.id).count() == 0


@pytest.mark.parametrize("status", ["PAID", "BUILDING", "READY", "EXPIRED"])
def test_delete_event_blocked_by_paid_orders(admin_client, db_session, test_event, test_photos, status):
    from photostore.models import Order, OrderItem, OrderStatus

    order = Order(
        stripe_session_id="cs_block_delete",
        email="a@b.com",
        status=OrderStatus(status),
    )
    db_session.add(order)
    db_session.flush()
    db_session.add(OrderItem(order_id=order.id, photo_id=test_photos[0].id, unit_price_pence=500))
    db_session.flush()

    resp = admin_client.delete(f"/api/admin/events/{test_event.id}")
    assert resp.status_code == 409
    detail = resp.json()["detail"]
    assert detail["orders_affected"] == 1
    assert "1 paid order" in detail["message"]
    assert db_session.query(OrderItem).filter(OrderItem.order_id == order.id).count() == 1


@pytest.mark.parametrize("status", ["PENDING", "FAILED"])
def test_delete_event_allows_orders_that_were_never_paid(
    admin_client, db_session, test_event, test_photos, status
):
    from photostore.models import Order, OrderItem, OrderStatus

    order = Order(stripe_session_id="cs_unpaid", email="a@b.com", status=OrderStatus(status))
    db_session.add(order)
    db_session.flush()
    db_session.add(OrderItem(order_id=order.id, photo_id=test_photos[0].id, unit_price_pence=500))
    db_session.flush()

    resp = admin_client.delete(f"/api/admin/events/{test_event.id}")
    assert resp.status_code == 200
    assert resp.json()["orders_affected"] == 0


def test_delete_event_force_overrides_paid_orders(admin_client, db_session, test_event, test_photos):
    from photostore.models import Event, Order, OrderItem, OrderStatus

    order = Order(
        stripe_session_id="cs_force_delete",
        email="a@b.com",
        status=OrderStatus.PAID,
    )
    db_session.add(order)
    db_session.flush()
    db_session.add(OrderItem(order_id=order.id, photo_id=test_photos[0].id, unit_price_pence=500))
    db_session.flush()

    resp = admin_client.delete(f"/api/admin/events/{test_event.id}?force=true")
    assert resp.status_code == 200
    data = resp.json()
    assert data["orders_affected"] == 1
    assert db_session.query(Event).filter(Event.id == test_event.id).first() is None


def test_delete_event_with_files(admin_client, db_session, test_event, test_photos, tmp_path, monkeypatch):
    from photostore.config import settings

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    for kind in ("proofs", "originals", "covers"):
        d = storage / kind / test_event.slug
        d.mkdir(parents=True, exist_ok=True)
        (d / "test.jpg").write_bytes(b"x")

    resp = admin_client.delete(f"/api/admin/events/{test_event.id}?delete_files=true")
    assert resp.status_code == 200
    assert resp.json()["files_deleted"] is True
    assert not (storage / "proofs" / test_event.slug).exists()
    assert not (storage / "originals" / test_event.slug).exists()
    assert not (storage / "covers" / test_event.slug).exists()


def test_delete_event_with_files_removes_migrated_r2_assets(
    admin_client, db_session, test_event, test_photos, tmp_path, monkeypatch
):
    from app.routes import admin as admin_module
    from photostore.config import settings
    from photostore.models import AssetMigrationStatus, AssetType, EventAssetMigration

    class FakeR2:
        def __init__(self):
            self.deleted = []

        def delete(self, key):
            self.deleted.append(key)

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))
    r2 = FakeR2()
    monkeypatch.setattr(admin_module, "R2StorageBackend", lambda: r2)
    expected_keys = {photo.proof_path for photo in test_photos}
    db_session.add(EventAssetMigration(
        event_id=test_event.id,
        asset_type=AssetType.PROOFS,
        status=AssetMigrationStatus.READY,
        skipped_count=len(test_photos),
    ))
    db_session.flush()

    response = admin_client.delete(
        f"/api/admin/events/{test_event.id}?delete_files=true"
    )
    assert response.status_code == 200
    assert set(r2.deleted) == expected_keys


def test_delete_event_unknown(admin_client):
    resp = admin_client.delete("/api/admin/events/99999")
    assert resp.status_code == 404


# ── upload_photo ─────────────────────────────────────────────────────────────

def _cover_image_bytes(color=(80, 120, 180)) -> bytes:
    from io import BytesIO

    from PIL import Image

    buf = BytesIO()
    Image.new("RGB", (1200, 800), color=color).save(buf, format="JPEG")
    return buf.getvalue()


def _upload_cover(client, event_id: int, color=(80, 120, 180)):
    return client.put(
        f"/api/admin/events/{event_id}/cover",
        files={"file": ("cover.jpg", _cover_image_bytes(color), "image/jpeg")},
    )


def _upload(client, event_id: int, photo_id: str, kind: str, data: bytes = b"\xff\xd8\xff\xe0test"):
    return client.post(
        f"/api/admin/events/{event_id}/photos",
        data={"photo_id": photo_id, "kind": kind},
        files={"file": ("photo.jpg", data, "image/jpeg")},
    )


def test_upload_photo_invalid_kind(admin_client, test_event):
    resp = _upload(admin_client, test_event.id, "photo_001", "thumbnail")
    assert resp.status_code == 400
    assert "kind" in resp.json()["detail"].lower()


def test_upload_photo_invalid_photo_id(admin_client, test_event):
    resp = _upload(admin_client, test_event.id, "../evil", "proof")
    assert resp.status_code == 400
    assert "photo_id" in resp.json()["detail"].lower()


def test_upload_photo_proof_creates_record(admin_client, db_session, test_event, tmp_path, monkeypatch):
    import os

    from photostore.config import settings
    from photostore.models import Photo

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    resp = _upload(
        admin_client,
        test_event.id,
        "img_001",
        "proof",
        _cover_image_bytes(),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["photo_id"] == "img_001"
    assert data["kind"] == "proof"
    assert data["created"] is True
    assert data["size_bytes"] > 0

    photo = db_session.query(Photo).filter(Photo.id == "img_001").first()
    assert photo is not None
    assert photo.proof_path == f"proofs/{test_event.slug}/img_001.jpg"
    assert photo.preview_width == 1200
    assert photo.preview_height == 800
    proof_path = storage / "proofs" / test_event.slug / "img_001.jpg"
    assert proof_path.exists()

    if os.name != "nt":
        mode = proof_path.stat().st_mode & 0o777
        assert mode == 0o644


def test_upload_photo_original_creates_record(admin_client, db_session, test_event, tmp_path, monkeypatch):
    from photostore.config import settings
    from photostore.models import Photo, PhotoState

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    resp = _upload(admin_client, test_event.id, "img_002", "original")
    assert resp.status_code == 200
    data = resp.json()
    assert data["created"] is True

    photo = db_session.query(Photo).filter(Photo.id == "img_002").first()
    assert photo is not None
    assert photo.original_path == f"originals/{test_event.slug}/img_002.jpg"
    assert photo.state == PhotoState.READY
    assert (storage / "originals" / test_event.slug / "img_002.jpg").exists()


def test_upload_photo_dual_writes_to_r2(
    admin_client, test_event, tmp_path, monkeypatch
):
    from app.routes import admin as admin_module
    from photostore.config import settings

    class FakeR2:
        is_local = False

        def __init__(self):
            self.uploads = []

        def upload_file(self, source, key, content_type=None):
            self.uploads.append((key, content_type, source.read_bytes()))

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))
    r2 = FakeR2()
    monkeypatch.setattr(admin_module, "get_proof_storage_backend", lambda: r2)

    response = _upload(admin_client, test_event.id, "dual_001", "proof")
    assert response.status_code == 200
    assert r2.uploads[0][0] == f"proofs/{test_event.slug}/dual_001.jpg"
    assert r2.uploads[0][1] == "image/jpeg"
    assert (storage / "proofs" / test_event.slug / "dual_001.jpg").exists()


def test_upload_photo_r2_failure_retains_local_copy(
    admin_client, db_session, test_event, tmp_path, monkeypatch
):
    from app.routes import admin as admin_module
    from photostore.config import settings
    from photostore.models import Photo

    class FailingR2:
        is_local = False

        def upload_file(self, source, key, content_type=None):
            raise RuntimeError("R2 unavailable")

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))
    monkeypatch.setattr(admin_module, "get_original_storage_backend", lambda: FailingR2())

    response = _upload(admin_client, test_event.id, "dual_fail_001", "original")
    assert response.status_code == 503
    assert (storage / "originals" / test_event.slug / "dual_fail_001.jpg").exists()
    assert db_session.query(Photo).filter(Photo.id == "dual_fail_001").first() is None


def test_upload_photo_updates_existing(admin_client, db_session, test_event, test_photos, tmp_path, monkeypatch):
    from photostore.config import settings
    from photostore.models import Photo

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    existing_id = test_photos[0].id
    resp = _upload(admin_client, test_event.id, existing_id, "proof")
    assert resp.status_code == 200
    assert resp.json()["created"] is False

    db_session.expire_all()
    photo = db_session.query(Photo).filter(Photo.id == existing_id).first()
    assert photo.proof_path == f"proofs/{test_event.slug}/{existing_id}.jpg"


def test_upload_photo_unknown_event(admin_client):
    resp = _upload(admin_client, 99999, "img_003", "proof")
    assert resp.status_code == 404


def test_upload_photo_cross_event_collision(admin_client, db_session, test_event, tmp_path, monkeypatch):
    """Uploading a photo_id that already belongs to a different event must return 409."""
    from photostore.config import settings
    from photostore.models import Event, Photo, PhotoState

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    other_event = Event(slug="other-race", name="Other Race", date="2025-06-01T09:00:00Z")
    db_session.add(other_event)
    db_session.flush()

    # Create a photo belonging to other_event
    db_session.add(Photo(
        id="shared_001",
        event_id=other_event.id,
        proof_path=f"proofs/other-race/shared_001.jpg",
        original_path=f"originals/other-race/shared_001.jpg",
        state=PhotoState.MISSING,
    ))
    db_session.flush()

    # Attempt to upload under test_event using the same photo_id
    resp = _upload(admin_client, test_event.id, "shared_001", "proof")
    assert resp.status_code == 409
    assert "different event" in resp.json()["detail"]


def test_upload_photo_rejects_oversized_file(admin_client, db_session, test_event, tmp_path, monkeypatch):
    from photostore.config import settings
    from photostore.models import Photo

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))
    monkeypatch.setattr(settings, "MAX_PHOTO_UPLOAD_BYTES", 8)

    resp = _upload(admin_client, test_event.id, "too_big_001", "proof", data=b"0123456789")
    assert resp.status_code == 413
    assert "exceeds max size" in resp.json()["detail"]

    photo = db_session.query(Photo).filter(Photo.id == "too_big_001").first()
    assert photo is None
    assert not (storage / "proofs" / test_event.slug / "too_big_001.jpg").exists()


# ── Bib tag replace flag ──────────────────────────────────────────────────────

def test_upload_bib_tags_replace_clears_existing(admin_client, db_session, test_event, test_photos):
    from photostore.models import PhotoTag

    photo_id = test_photos[0].id

    # Seed an existing bib tag
    db_session.add(PhotoTag(photo_id=photo_id, tag_type="bib", value="old_bib", confidence=0.9))
    db_session.flush()

    # Upload with replace=True — should wipe old tags and add the new one
    resp = admin_client.post(
        f"/api/admin/events/{test_event.id}/tags/bibs",
        json={
            "tags": [{"photo_id": photo_id, "bib": "new_bib", "confidence": 0.95}],
            "replace": True,
        },
    )
    assert resp.status_code == 200
    assert resp.json()["added"] == 1

    tags = db_session.query(PhotoTag).filter(PhotoTag.photo_id == photo_id, PhotoTag.tag_type == "bib").all()
    assert len(tags) == 1
    assert tags[0].value == "new_bib"


# ── Communication history + resend ───────────────────────────────────────────

def _create_order_with_communication(db_session, test_photos, kind="ORDER_CONFIRMED"):
    """Seed an order with one Communication row of the given kind."""
    import uuid
    from datetime import timedelta
    from photostore.models import (
        Communication, CommunicationKind, CommunicationStatus,
        Delivery, Order, OrderItem, OrderStatus,
    )

    order = Order(
        stripe_session_id=f"cs_test_comms_{kind}_{uuid.uuid4().hex[:6]}",
        email="runner@example.com",
        status=OrderStatus.READY,
    )
    db_session.add(order)
    db_session.flush()

    for photo in test_photos:
        db_session.add(OrderItem(
            order_id=order.id,
            photo_id=photo.id,
            unit_price_pence=500,
        ))

    db_session.add(Delivery(
        order_id=order.id,
        token=str(uuid.uuid4()),
        zip_path=f"zips/order-{order.id}.zip",
        event_slug=test_photos[0].event.slug,
        expires_at=datetime.now(timezone.utc) + timedelta(days=5),
        max_downloads=5,
        download_count=0,
    ))

    comm = Communication(
        order_id=order.id,
        kind=CommunicationKind(kind),
        status=CommunicationStatus.SENT,
        provider="brevo",
        recipient_email=order.email,
        subject="Your order is confirmed",
        template_key=kind,
        initiated_by="system",
        dedupe_key=f"{kind.lower()}:{order.id}",
    )
    db_session.add(comm)
    db_session.flush()
    return order, comm


def test_admin_list_communications_empty(admin_client, db_session, test_photos):
    order = _create_ready_order_with_delivery(db_session, test_photos)

    resp = admin_client.get(f"/api/admin/orders/{order.id}/communications")
    assert resp.status_code == 200
    assert resp.json() == []


def test_admin_list_communications_returns_history(admin_client, db_session, test_photos):
    order, comm = _create_order_with_communication(db_session, test_photos)

    resp = admin_client.get(f"/api/admin/orders/{order.id}/communications")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0]["id"] == comm.id
    assert data[0]["kind"] == "ORDER_CONFIRMED"
    assert data[0]["status"] == "SENT"
    assert data[0]["recipient_email"] == "runner@example.com"


def test_admin_list_communications_order_not_found(admin_client):
    resp = admin_client.get("/api/admin/orders/999999/communications")
    assert resp.status_code == 404


def test_admin_list_communications_requires_admin(client, db_session, test_photos):
    order = _create_ready_order_with_delivery(db_session, test_photos)
    resp = client.get(f"/api/admin/orders/{order.id}/communications")
    assert resp.status_code == 401


def test_admin_send_email_creates_communication_and_queues_task(
    admin_client, db_session, test_photos, mock_celery_send_task
):
    from photostore.models import Communication, CommunicationKind, CommunicationStatus

    order = _create_ready_order_with_delivery(db_session, test_photos)

    resp = admin_client.post(
        f"/api/admin/orders/{order.id}/communications/send",
        json={"kind": "DOWNLOAD_READY"},
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["kind"] == "DOWNLOAD_READY"
    assert data["status"] == "QUEUED"
    assert data["initiated_by"] == "admin"

    comm = db_session.query(Communication).filter(
        Communication.order_id == order.id,
        Communication.kind == CommunicationKind.DOWNLOAD_READY,
    ).first()
    assert comm is not None
    assert comm.status == CommunicationStatus.QUEUED

    send_email_calls = [
        c for c in mock_celery_send_task.call_args_list
        if c.args and c.args[0] == "tasks.send_email.send_email"
    ]
    assert len(send_email_calls) == 1
    assert send_email_calls[0].kwargs["args"] == [comm.id]


def test_admin_send_email_order_not_found(admin_client):
    resp = admin_client.post(
        "/api/admin/orders/999999/communications/send",
        json={"kind": "ORDER_CONFIRMED"},
    )
    assert resp.status_code == 404


def test_admin_send_email_requires_admin(client, db_session, test_photos):
    order = _create_ready_order_with_delivery(db_session, test_photos)
    resp = client.post(
        f"/api/admin/orders/{order.id}/communications/send",
        json={"kind": "ORDER_CONFIRMED"},
    )
    assert resp.status_code == 401


def test_admin_reset_delivery_queues_delivery_reset_email(
    admin_client, db_session, test_photos, mock_celery_send_task, monkeypatch
):
    """reset-delivery should enqueue a DELIVERY_RESET email when EMAIL_ENABLED=True."""
    from photostore.config import settings
    from photostore.models import Communication, CommunicationKind

    monkeypatch.setattr(settings, "EMAIL_ENABLED", True)
    order = _create_ready_order_with_delivery(db_session, test_photos)

    resp = admin_client.post(
        f"/api/admin/orders/{order.id}/reset-delivery",
        json={"rotate_token": True, "days_valid": 30},
    )
    assert resp.status_code == 200

    comm = db_session.query(Communication).filter(
        Communication.order_id == order.id,
        Communication.kind == CommunicationKind.DELIVERY_RESET,
    ).first()
    assert comm is not None

    send_email_calls = [
        c for c in mock_celery_send_task.call_args_list
        if c.args and c.args[0] == "tasks.send_email.send_email"
    ]
    assert len(send_email_calls) == 1


# ── Email config & test ───────────────────────────────────────────────────────

def test_email_config_returns_current_settings(admin_client, monkeypatch):
    from photostore.config import settings
    monkeypatch.setattr(settings, "EMAIL_ENABLED", True)
    monkeypatch.setattr(settings, "BREVO_API_KEY", "test-key")
    monkeypatch.setattr(settings, "EMAIL_FROM_ADDRESS", "from@example.com")

    resp = admin_client.get("/api/admin/email/config")
    assert resp.status_code == 200
    data = resp.json()
    assert data["email_enabled"] is True
    assert data["brevo_key_set"] is True
    assert data["from_address"] == "from@example.com"


def test_zip_storage_status_requires_admin(client):
    resp = client.get("/api/admin/storage/zip/status")
    assert resp.status_code == 401


def test_zip_storage_status_reports_effective_backend(admin_client, monkeypatch):
    from photostore.config import settings

    monkeypatch.setattr(settings, "STORAGE_BACKEND", "r2")
    monkeypatch.setattr(settings, "ZIP_STORAGE_BACKEND", "local")
    monkeypatch.setattr(settings, "R2_ACCOUNT_ID", "acct_test")
    monkeypatch.setattr(settings, "R2_ACCESS_KEY_ID", "key_test")
    monkeypatch.setattr(settings, "R2_SECRET_ACCESS_KEY", "secret_test")
    monkeypatch.setattr(settings, "R2_BUCKET", "photostore")
    monkeypatch.setattr(settings, "R2_ENDPOINT_URL", "")

    resp = admin_client.get("/api/admin/storage/zip/status")

    assert resp.status_code == 200
    data = resp.json()
    assert data["effective_backend"] == "local"
    assert data["storage_backend"] == "r2"
    assert data["zip_storage_backend"] == "local"
    assert data["r2_bucket"] == "photostore"
    assert data["r2_account_id_set"] is True
    assert data["r2_endpoint_url_set"] is True
    assert data["r2_access_key_id_set"] is True
    assert data["r2_secret_access_key_set"] is True
    assert data["backend_constructed"] is True
    assert data["error"] is None
    assert "secret_test" not in str(data)


def test_admin_settings_checkout_update(admin_client, db_session):
    resp = admin_client.patch(
        "/api/admin/settings/checkout",
        json={
            "default_photo_price_pence": 0,
            "currency": "gbp",
            "allow_stripe_promotion_codes": True,
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["checkout"]["default_photo_price_pence"] == 0
    assert data["checkout"]["currency"] == "GBP"
    assert data["checkout"]["allow_stripe_promotion_codes"] is True

    from photostore.pricing import get_app_settings

    stored = get_app_settings(db_session)
    assert stored.default_photo_price_pence == 0
    assert stored.currency == "GBP"
    assert stored.allow_stripe_promotion_codes is True


def test_admin_settings_rejects_invalid_checkout_price(admin_client):
    resp = admin_client.patch(
        "/api/admin/settings/checkout",
        json={"default_photo_price_pence": -1},
    )
    assert resp.status_code == 400


def test_email_test_disabled_returns_not_sent(admin_client, monkeypatch):
    from photostore.config import settings
    monkeypatch.setattr(settings, "EMAIL_ENABLED", False)

    resp = admin_client.post("/api/admin/email/test", json={"to_email": "test@example.com"})
    assert resp.status_code == 200
    data = resp.json()
    assert data["sent"] is False
    assert data["email_enabled"] is False
    assert "EMAIL_ENABLED is False" in data["message"]


def test_email_test_enabled_sends_and_returns_ok(admin_client, monkeypatch):
    from unittest.mock import MagicMock, patch
    from photostore.config import settings

    monkeypatch.setattr(settings, "EMAIL_ENABLED", True)
    monkeypatch.setattr(settings, "BREVO_API_KEY", "test-key")
    monkeypatch.setattr(settings, "EMAIL_FROM_ADDRESS", "from@example.com")
    monkeypatch.setattr(settings, "EMAIL_FROM_NAME", "Test")

    mock_provider = MagicMock()
    mock_provider.send.return_value = "msg-123"

    with patch("app.routes.admin.get_provider", return_value=mock_provider):
        resp = admin_client.post("/api/admin/email/test", json={"to_email": "dest@example.com"})

    assert resp.status_code == 200
    data = resp.json()
    assert data["sent"] is True
    assert data["email_enabled"] is True
    assert "msg-123" in data["message"]
    mock_provider.send.assert_called_once()


def test_email_test_provider_error_returns_failed(admin_client, monkeypatch):
    from unittest.mock import MagicMock, patch
    from photostore.config import settings
    from photostore.email_provider import ProviderError

    monkeypatch.setattr(settings, "EMAIL_ENABLED", True)
    monkeypatch.setattr(settings, "BREVO_API_KEY", "test-key")
    monkeypatch.setattr(settings, "EMAIL_FROM_ADDRESS", "from@example.com")
    monkeypatch.setattr(settings, "EMAIL_FROM_NAME", "Test")

    mock_provider = MagicMock()
    mock_provider.send.side_effect = ProviderError("Brevo returned 401: Unauthorized")

    with patch("app.routes.admin.get_provider", return_value=mock_provider):
        resp = admin_client.post("/api/admin/email/test", json={"to_email": "dest@example.com"})

    assert resp.status_code == 200
    data = resp.json()
    assert data["sent"] is False
    assert data["email_enabled"] is True
    assert "401" in data["message"]
