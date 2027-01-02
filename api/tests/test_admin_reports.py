from datetime import datetime, timedelta, timezone

import pytest

from photostore.models import (
    AssetMigrationStatus, AssetType, Communication, CommunicationKind, CommunicationStatus, Delivery,
    DeliveryZipStatus, EventAssetMigration, EventStatus, Order, OrderItem, OrderStatus, PhotoState,
)


def _order(db, name, photos, status=OrderStatus.PENDING, price=500, **fields):
    order = Order(stripe_session_id=f"cs_{name}", email="runner@example.com", status=status, **fields)
    db.add(order)
    db.flush()
    for photo in photos:
        db.add(OrderItem(order_id=order.id, photo_id=photo.id, unit_price_pence=price))
    db.flush()
    db.refresh(order)
    return order


def _remove_original(photo):
    from photostore.config import settings
    from pathlib import Path
    path = Path(settings.STORAGE_ROOT) / photo.original_path
    path.unlink()
    photo.state = PhotoState.MISSING
    return path


@pytest.mark.parametrize("method,path", [
    ("GET", "sales"), ("GET", "attention"), ("POST", "attention/dismiss"), ("GET", "settings/alerts"),
    ("PATCH", "settings/alerts"), ("GET", "storage"), ("POST", "storage/copy-all/proofs"),
])
def test_report_endpoints_require_admin(client, method, path):
    assert client.request(method, f"/api/admin/{path}", json={}).status_code == 401


def test_sales_by_event(admin_client, db_session, test_event, test_photos):
    now = datetime.now(timezone.utc)
    _order(db_session, "a", test_photos[:2], OrderStatus.READY, paid_at=now,
           stripe_amount_paid_pence=900, stripe_amount_refunded_pence=100)
    _order(db_session, "b", test_photos[:1], OrderStatus.READY, paid_at=now)  # not synced with Stripe
    _order(db_session, "c", test_photos[2:], OrderStatus.READY, paid_at=now, stripe_amount_paid_pence=0)
    _order(db_session, "d", test_photos[2:])
    row = next(r for r in admin_client.get("/api/admin/sales").json() if r["event_id"] == test_event.id)
    assert (row["paid_orders"], row["free_orders"], row["estimated_orders"]) == (2, 1, 1)
    assert (row["photo_count"], row["photos_sold"], row["different_photos_sold"]) == (3, 3, 2)
    assert row["money"] == [{"currency": "GBP", "taken_pence": 1400, "refunded_pence": 100}]


def test_order_waits_for_originals_then_releases(client, db_session, test_photos, monkeypatch):
    from photostore.config import settings
    from photostore.fulfillment import mark_order_ready
    from photostore.fulfillment import release_waiting_order
    from app.order_access import create_order_access_token
    monkeypatch.setattr(settings, "EMAIL_ENABLED", True)
    path = _remove_original(test_photos[0])
    order = _order(db_session, "waiting", test_photos)
    comm = db_session.get(Communication, mark_order_ready(order, db_session))
    db_session.flush()
    assert comm.kind == CommunicationKind.ORDER_CONFIRMED
    assert order.status == OrderStatus.PAID and order.originals_waiting_since
    assert db_session.query(Delivery).filter_by(order_id=order.id).count() == 0

    headers = {"X-Order-Access": create_order_access_token(order.id)[0]}
    body = client.get(f"/api/orders/{order.id}", headers=headers).json()
    assert body["awaiting_originals"] is True and body["items"] == []
    assert client.post(f"/api/orders/{order.id}/zip", headers=headers).status_code == 409
    assert order.status == OrderStatus.PAID
    assert release_waiting_order(order, db_session) == (False, None)
    # A repeated payment confirmation neither releases nor emails again.
    assert mark_order_ready(order, db_session) is None

    # Released even after a long wait, with a fresh access period.
    order.paid_at = datetime.now(timezone.utc) - timedelta(days=60)
    path.write_bytes(b"ARRIVED")
    released, communication_id = release_waiting_order(order, db_session)
    db_session.flush()
    assert released and order.status == OrderStatus.READY and order.originals_waiting_since is None
    assert db_session.get(Communication, communication_id).kind == CommunicationKind.DOWNLOAD_READY
    delivery = db_session.query(Delivery).filter_by(order_id=order.id).one()
    assert delivery.expires_at > datetime.now(timezone.utc) + timedelta(days=1)


def test_refunded_waiting_order_is_not_released(db_session, test_photos):
    from photostore.fulfillment import mark_order_ready
    from photostore.fulfillment import release_waiting_order
    path = _remove_original(test_photos[0])
    order = _order(db_session, "refunded", test_photos)
    mark_order_ready(order, db_session)
    order.stripe_amount_refunded_pence = 500
    path.write_bytes(b"ARRIVED")
    assert release_waiting_order(order, db_session) == (False, None)
    assert order.status == OrderStatus.PAID


def test_delivered_order_is_never_put_back_to_waiting(db_session, test_photos):
    from photostore.fulfillment import mark_order_ready
    order = _order(db_session, "delivered", test_photos)
    mark_order_ready(order, db_session)
    assert order.status == OrderStatus.READY
    _remove_original(test_photos[0])
    mark_order_ready(order, db_session)
    assert order.status == OrderStatus.READY


def test_admin_cannot_bypass_waiting_order(admin_client, db_session, test_photos):
    from photostore.fulfillment import mark_order_ready
    _remove_original(test_photos[0])
    order = _order(db_session, "bypass", test_photos)
    mark_order_ready(order, db_session)
    db_session.flush()
    assert admin_client.post(f"/api/admin/orders/{order.id}/rebuild-zip").status_code == 409
    sent = admin_client.post(f"/api/admin/orders/{order.id}/communications/send", json={"kind": "DOWNLOAD_READY"})
    assert sent.status_code == 409


def _kinds(admin_client, include_dismissed=False):
    body = admin_client.get("/api/admin/attention").json()
    return [issue["kind"] for issue in body["issues"] if include_dismissed or not issue["dismissed"]]


def test_attention_lists_real_problems_and_can_dismiss(admin_client, db_session, test_event, test_photos):
    assert _kinds(admin_client) == []
    order = _order(db_session, "zip", test_photos[:1], OrderStatus.READY, paid_at=datetime.now(timezone.utc))
    db_session.add(Delivery(order_id=order.id, token="zip-token", event_slug=test_event.slug,
                            expires_at=datetime.now(timezone.utc) + timedelta(days=5),
                            zip_status=DeliveryZipStatus.FAILED, zip_error="Original unavailable"))
    bounced = Communication(order_id=order.id, kind=CommunicationKind.DOWNLOAD_READY, provider="brevo",
                            recipient_email="runner@example.com", subject="Ready", template_key="DOWNLOAD_READY",
                            status=CommunicationStatus.BOUNCED)
    db_session.add_all([bounced, EventAssetMigration(
        event_id=test_event.id, asset_type=AssetType.PROOFS, status=AssetMigrationStatus.FAILED)])
    _remove_original(test_photos[1])
    db_session.flush()
    assert sorted(_kinds(admin_client)) == ["copy", "email", "files", "zip"]
    assert "runner@example.com" not in admin_client.get("/api/admin/attention").text

    key = f"zip:{order.id}"
    assert admin_client.post("/api/admin/attention/dismiss", json={"key": key}).json()["open_count"] == 3
    assert sorted(_kinds(admin_client)) == ["copy", "email", "files"]
    assert "zip" in _kinds(admin_client, include_dismissed=True)
    admin_client.post("/api/admin/attention/dismiss", json={"key": key, "dismissed": False})
    assert "zip" in _kinds(admin_client)

    # A later successful email settles the bounce; drafts are still being prepared.
    db_session.add(Communication(order_id=order.id, kind=CommunicationKind.DOWNLOAD_READY, provider="brevo",
                                 recipient_email="new@example.com", subject="Ready", template_key="DOWNLOAD_READY",
                                 status=CommunicationStatus.SENT))
    test_event.status = EventStatus.DRAFT
    db_session.flush()
    assert sorted(_kinds(admin_client)) == ["copy", "zip"]


def test_alert_address(admin_client):
    from photostore.config import settings
    url = "/api/admin/settings/alerts"
    assert admin_client.get(url).json()["alert_email"] is None
    assert admin_client.patch(url, json={"alert_email": "one@example.com, two@example.com"}).status_code == 400
    assert admin_client.patch(url, json={"alert_email": " owner@example.com "}).json()["alert_email"] == "owner@example.com"
    assert admin_client.patch(url, json={"alert_email": ""}).json()["alert_email"] is None


def test_copy_all_queues_only_what_needs_it(
    admin_client, db_session, test_event, test_photos, mock_celery_send_task, monkeypatch
):
    url = "/api/admin/storage/copy-all"
    assert admin_client.get("/api/admin/storage").json()["r2_configured"] is False
    assert admin_client.post(f"{url}/proofs").status_code == 409
    from app.routes import admin_reports
    monkeypatch.setattr(admin_reports, "_r2_configured", lambda: True)

    assert admin_client.post(f"{url}/originals").json() == {"queued": 0, "skipped": [test_event.name]}
    assert admin_client.post(f"{url}/proofs").json() == {"queued": 1, "skipped": []}
    assert admin_client.post(f"{url}/proofs").json()["queued"] == 0  # already running
    row = db_session.query(EventAssetMigration).one()
    row.status = AssetMigrationStatus.READY
    db_session.flush()
    assert admin_client.post(f"{url}/proofs").json()["queued"] == 0

    upload = admin_client.post(f"/api/admin/events/{test_event.id}/photos",
                               data={"photo_id": test_photos[0].id, "kind": "proof"},
                               files={"file": ("p.jpg", b"REPLACED", "image/jpeg")})
    assert upload.status_code == 200
    db_session.expire_all()
    event = admin_client.get("/api/admin/storage").json()["events"][0]
    assert event["previews"]["needs_recheck"] is True and event["originals"]["needs_recheck"] is False
    assert admin_client.post(f"{url}/proofs").json()["queued"] == 1


def test_stalled_copy_can_be_restarted(admin_client, db_session, test_event, test_photos, mock_celery_send_task):
    row = EventAssetMigration(event_id=test_event.id, asset_type=AssetType.PROOFS,
                              status=AssetMigrationStatus.RUNNING, heartbeat_at=datetime.now(timezone.utc))
    db_session.add(row)
    db_session.flush()
    url = f"/api/admin/events/{test_event.id}/storage-migrations/proofs"
    assert admin_client.post(url).status_code == 409
    row.heartbeat_at = datetime.now(timezone.utc) - timedelta(hours=1)
    db_session.flush()
    assert admin_client.post(url).status_code == 200


def test_order_waits_when_a_ready_photo_has_lost_its_file(db_session, test_photos):
    from photostore.fulfillment import mark_order_ready
    _remove_original(test_photos[0])
    test_photos[0].state = PhotoState.READY
    order = _order(db_session, "lost", test_photos)
    mark_order_ready(order, db_session)
    assert order.status == OrderStatus.PAID and order.originals_waiting_since


@pytest.mark.parametrize("state, missing", [(PhotoState.READY, 0), (PhotoState.MISSING, 1)])
def test_storage_outage_does_not_count_a_ready_photo_as_lost(db_session, test_photos, monkeypatch, state, missing):
    from photostore import fulfillment

    class Unreachable:
        is_local = False

        def exists(self, key):
            raise ConnectionError

    monkeypatch.setattr(fulfillment, "get_original_storage_backend", Unreachable)
    _remove_original(test_photos[0])
    test_photos[0].state = state
    order = _order(db_session, "outage", test_photos)
    assert fulfillment.missing_original_count(order.id, db_session) == missing


def test_part_refunded_waiting_order_is_listed_and_can_be_released(
    admin_client, db_session, test_photos, mock_celery_send_task, monkeypatch
):
    from photostore.config import settings
    from photostore.fulfillment import mark_order_ready
    _remove_original(test_photos[0])
    order = _order(db_session, "part-refund", test_photos, stripe_amount_paid_pence=1500)
    mark_order_ready(order, db_session)
    url = f"/api/admin/orders/{order.id}/release"
    assert admin_client.post(url).status_code == 409  # Nothing refunded, so it is sent automatically.

    order.stripe_amount_refunded_pence = 500
    db_session.flush()
    issue = next(i for i in admin_client.get("/api/admin/attention").json()["issues"] if i["kind"] == "waiting")
    assert issue["order_id"] == order.id and "refund" in issue["title"]

    assert admin_client.get(f"/api/admin/orders/{order.id}").json()["refund_hold"] is True

    monkeypatch.setattr(settings, "EMAIL_ENABLED", True)
    released = admin_client.post(url)
    assert released.status_code == 200 and released.json()["status"] == "READY"
    assert released.json()["originals_waiting_since"] is None
    email = db_session.query(Communication).filter_by(order_id=order.id, kind=CommunicationKind.DOWNLOAD_READY).one()
    assert email.metadata_json == {"refund_approved": True}
    assert "waiting" not in _kinds(admin_client)
    assert admin_client.post(url).status_code == 409


def test_fully_refunded_waiting_order_is_not_a_problem(admin_client, db_session, test_photos):
    from photostore.fulfillment import mark_order_ready
    _remove_original(test_photos[0])
    order = _order(db_session, "full-refund", test_photos, stripe_amount_paid_pence=1500)
    mark_order_ready(order, db_session)
    order.stripe_amount_refunded_pence = 1500
    db_session.flush()
    assert "waiting" not in _kinds(admin_client)


def test_attention_lists_locked_out_customers_and_stuck_payments(admin_client, db_session, test_event, test_photos):
    now = datetime.now(timezone.utc)
    locked = _order(db_session, "locked", test_photos[:1], OrderStatus.READY, paid_at=now)
    delivery = Delivery(order_id=locked.id, token="locked-token", event_slug=test_event.slug,
                        expires_at=now + timedelta(days=5), max_downloads=5, download_count=5)
    db_session.add(delivery)
    stuck = _order(db_session, "stuck", test_photos[:1], created_at=now - timedelta(days=2))
    _order(db_session, "recent", test_photos[:1])
    db_session.flush()
    issues = admin_client.get("/api/admin/attention").json()["issues"]
    assert {(i["kind"], i["order_id"]) for i in issues} == {("limit", locked.id), ("payment", stuck.id)}
    delivery.expires_at = now - timedelta(days=1)  # An ended access period is expected.
    db_session.flush()
    assert _kinds(admin_client) == ["payment"]


def test_file_sizes_survive_an_upload_finishing_mid_scan(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from photostore import storage
    from photostore.config import settings
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(tmp_path))
    assert storage.server_file_sizes("proofs", "race") == {}
    folder = tmp_path / "proofs" / "race"
    folder.mkdir(parents=True)
    (folder / "a.jpg").write_bytes(b"four")
    (folder / "b.tmp").write_bytes(b"partial")

    def gone():
        raise FileNotFoundError

    scandir = storage.os.scandir

    class Scan:
        def __init__(self, path):
            self.entries = [SimpleNamespace(name="gone.jpg", is_file=lambda: True, stat=gone), *scandir(path)]

        def __enter__(self):
            return iter(self.entries)

        def __exit__(self, *exc):
            return None

    monkeypatch.setattr(storage.os, "scandir", Scan)
    assert storage.server_file_sizes("proofs", "race") == {"proofs/race/a.jpg": 4}
