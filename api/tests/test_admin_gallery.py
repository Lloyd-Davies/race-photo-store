import pytest

from photostore.models import (
    AssetMigrationStatus, AssetType, Event, EventAssetMigration, EventStatus,
    Order, OrderItem, OrderStatus, Photo, PhotoState, PhotoTag,
)


def _base(event):
    return f"/api/admin/events/{event.id}"


def _order(db, *photos, **fields):
    order = Order(stripe_session_id=f"cs_gallery_{photos[0].id}", email="runner@example.com",
                  status=OrderStatus.READY, **fields)
    db.add(order)
    db.flush()
    for photo in photos:
        db.add(OrderItem(order_id=order.id, photo_id=photo.id, unit_price_pence=500))
    db.flush()
    return order


def test_gallery_endpoints_require_admin(client, test_event, test_photos):
    assert client.get(f"{_base(test_event)}/gallery").status_code == 401
    for method, path, body in [
        ("POST", "gallery/visibility", {"photo_ids": ["photo-001"], "hidden": True}),
        ("POST", "gallery/delete", {"photo_ids": ["photo-001"]}),
        ("PUT", "photos/photo-001/bibs", {"bibs": ["1"]}),
    ]:
        assert client.request(method, f"{_base(test_event)}/{path}", json=body).status_code == 401


def test_hidden_photo_leaves_every_public_route_but_stays_for_admin(
    admin_client, db_session, test_event, test_photos
):
    hidden = admin_client.post(f"{_base(test_event)}/gallery/visibility",
                               json={"photo_ids": ["photo-001"], "hidden": True})
    assert hidden.status_code == 200 and hidden.json()[0]["is_hidden"] is True

    public = admin_client.get(f"/api/events/{test_event.slug}/photos").json()
    assert public["total"] == 2
    assert "photo-001" not in [photo["photo_id"] for photo in public["photos"]]
    assert admin_client.get(f"/proofs/{test_event.slug}/photo-001.jpg").status_code == 404
    assert admin_client.get(f"/api/events/{test_event.slug}/photos/photo-001/proof").status_code == 404
    cart = admin_client.post("/api/carts", json={"event_id": test_event.id, "photo_ids": ["photo-001"]})
    assert cart.status_code == 400 and "photo-001" in cart.json()["detail"]

    gallery = admin_client.get(f"{_base(test_event)}/gallery?show=hidden").json()
    assert gallery["total"] == 1 and gallery["hidden_count"] == 1
    assert admin_client.get(gallery["photos"][0]["preview_url"]).status_code == 200

    admin_client.post(f"{_base(test_event)}/gallery/visibility",
                      json={"photo_ids": ["photo-001"], "hidden": False})
    assert admin_client.get(f"/api/events/{test_event.slug}/photos").json()["total"] == 3


def test_checkout_refuses_photos_hidden_after_cart(client, db_session, test_cart, test_photos):
    test_photos[1].is_hidden = True
    db_session.flush()
    response = client.post("/api/checkout", json={"cart_id": str(test_cart.id), "email": "a@example.com"})
    assert response.status_code == 409
    assert test_photos[1].id in response.json()["detail"]
    assert db_session.query(Order).count() == 0


def test_buyer_keeps_download_when_photo_is_hidden(admin_client, db_session, test_event, test_photos):
    from datetime import datetime, timezone
    from photostore.delivery import ensure_delivery_for_order
    order = _order(db_session, test_photos[0], paid_at=datetime.now(timezone.utc))
    delivery = ensure_delivery_for_order(order, db_session)
    test_photos[0].is_hidden = True
    db_session.flush()
    assert admin_client.get(f"/d/{delivery.token}/photos/{test_photos[0].id}").status_code == 200


def test_event_password_token_is_not_an_admin_preview(client, db_session, test_event, test_photos):
    from app.event_access import create_event_access_token
    test_photos[0].is_hidden = True
    db_session.flush()
    token, _ = create_event_access_token(test_event.id)
    url = f"/api/events/{test_event.slug}/photos/{test_photos[0].id}/proof?access_token={token}"
    assert client.get(url).status_code == 404


def test_draft_is_private_and_can_be_published(admin_client, db_session, tmp_path, monkeypatch):
    from photostore.config import settings
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(tmp_path))
    created = admin_client.post("/api/admin/events", json={
        "slug": "draft-race", "name": "Draft Race", "date": "2026-07-01T00:00:00Z", "status": "DRAFT"})
    event = db_session.get(Event, created.json()["id"])
    assert event.status == EventStatus.DRAFT
    upload = admin_client.post(f"{_base(event)}/photos", data={"photo_id": "d-1", "kind": "proof"},
                               files={"file": ("d-1.jpg", b"FAKE", "image/jpeg")})
    assert upload.status_code == 200

    assert "draft-race" not in [row["slug"] for row in admin_client.get("/api/events").json()]
    for path in ("/api/events/draft-race", "/proofs/draft-race/d-1.jpg", "/api/events/draft-race/cover"):
        assert admin_client.get(path).status_code == 404
    assert "draft-race" not in admin_client.get("/sitemap.xml").text
    assert "Draft Race" not in admin_client.get("/").text
    assert admin_client.post("/api/carts", json={"event_id": event.id, "photo_ids": ["d-1"]}).status_code == 400
    preview = admin_client.get(f"{_base(event)}/gallery").json()["photos"][0]
    assert preview["has_original"] is False
    assert admin_client.get(preview["preview_url"]).status_code == 200

    assert admin_client.patch(_base(event), json={"status": "ACTIVE"}).status_code == 200
    assert admin_client.get("/api/events/draft-race").status_code == 200


def test_draft_cover_is_visible_to_admin_only(admin_client, db_session, test_event, tmp_path, monkeypatch):
    from photostore.config import settings
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(tmp_path))
    cover = tmp_path / "covers" / test_event.slug / "cover.jpg"
    cover.parent.mkdir(parents=True)
    cover.write_bytes(b"cover")
    test_event.cover_path = f"covers/{test_event.slug}/cover.jpg"
    test_event.status = EventStatus.DRAFT
    db_session.flush()
    response = admin_client.get(f"/api/events/{test_event.slug}/cover")
    assert response.status_code == 200 and response.headers["cache-control"] == "private, no-store"
    del admin_client.headers["Authorization"]
    assert admin_client.get(f"/api/events/{test_event.slug}/cover").status_code == 404


def test_bib_correction_survives_automatic_upload(admin_client, db_session, test_event, test_photos):
    def tags(photo_id):
        return sorted(row.value for row in db_session.query(PhotoTag).filter_by(photo_id=photo_id))

    for photo_id in ("photo-001", "photo-002"):
        db_session.add(PhotoTag(photo_id=photo_id, tag_type="bib", value="17"))
    db_session.flush()
    edited = admin_client.put(f"{_base(test_event)}/photos/photo-001/bibs", json={"bibs": [" 71 ", "71", "", "8"]})
    assert edited.status_code == 200 and edited.json()["bibs"] == ["71", "8"]
    assert admin_client.get(f"{_base(test_event)}/gallery?bib=71").json()["total"] == 1
    assert admin_client.get(f"{_base(test_event)}/gallery?show=no_bib").json()["total"] == 1

    again = admin_client.post(f"{_base(test_event)}/tags/bibs", json={
        "replace": True, "tags": [{"photo_id": "photo-001", "bib": "17"}, {"photo_id": "photo-002", "bib": "99"}]})
    assert again.json() == {"added": 1, "skipped_deleted": 0}
    assert tags("photo-001") == ["71", "8"] and tags("photo-002") == ["99"]


def test_delete_removes_files_but_keeps_ordered_photos(admin_client, db_session, test_event, test_photos):
    from photostore.config import settings
    _order(db_session, test_photos[0])
    storage = settings.STORAGE_ROOT
    response = admin_client.post(f"{_base(test_event)}/gallery/delete",
                                 json={"photo_ids": ["photo-001", "photo-002"]})
    assert response.json() == {"deleted": ["photo-002"], "kept_with_orders": ["photo-001"]}
    from pathlib import Path
    for kind in ("proofs", "originals"):
        assert not Path(storage, kind, test_event.slug, "photo-002.jpg").exists()
        assert Path(storage, kind, test_event.slug, "photo-001.jpg").exists()
    assert {row.id for row in db_session.query(Photo.id)} == {"photo-001", "photo-003"}


def test_delete_stops_when_cloud_copy_cannot_be_removed(
    admin_client, db_session, test_event, test_photos, monkeypatch
):
    from app.routes import admin_gallery

    class BrokenR2:
        def delete(self, key):
            raise ConnectionError

    monkeypatch.setattr(admin_gallery, "R2StorageBackend", BrokenR2)
    db_session.add(EventAssetMigration(event_id=test_event.id, asset_type=AssetType.PROOFS,
                                       status=AssetMigrationStatus.READY))
    db_session.flush()
    response = admin_client.post(f"{_base(test_event)}/gallery/delete", json={"photo_ids": ["photo-002"]})
    assert response.status_code == 503
    assert db_session.get(Photo, "photo-002") is not None


def test_selection_from_another_event_is_rejected(admin_client, db_session, test_event, test_photos):
    from datetime import datetime, timezone
    other = Event(slug="other", name="Other", date=datetime(2026, 1, 1, tzinfo=timezone.utc))
    db_session.add(other)
    db_session.flush()
    for path, body in [("gallery/delete", {}), ("gallery/visibility", {"hidden": True})]:
        response = admin_client.post(f"{_base(other)}/{path}", json={"photo_ids": ["photo-001"], **body})
        assert response.status_code == 404


def test_deleted_photo_is_not_brought_back_by_the_desktop_app(admin_client, db_session, test_event, test_photos):
    from pathlib import Path
    from photostore.config import settings
    base = _base(test_event)
    preview = Path(settings.STORAGE_ROOT, "proofs", test_event.slug, "photo-002.jpg")

    def upload():
        return admin_client.post(f"{base}/photos", data={"photo_id": "photo-002", "kind": "proof"},
                                 files={"file": ("photo-002.jpg", b"AGAIN", "image/jpeg")})

    admin_client.post(f"{base}/gallery/delete", json={"photo_ids": ["photo-002"]})
    assert admin_client.get(f"{base}/gallery").json()["deleted_count"] == 1

    # Each check the app makes reports the photo as done, so it is never queued.
    assert "photo-002" in admin_client.get(f"{base}/photo_ids").json()["photo_ids"]
    rows = {row["photo_id"]: row for row in admin_client.get(f"{base}/photos/upload_status").json()["photos"]}
    assert rows["photo-002"]["record_exists"] is True
    check = {"photo_id": "photo-002", "kind": "proof", "expected_size": 5, "expected_sha256": "0" * 64}
    assert admin_client.post(f"{base}/photos/verify", json=check).json()["status"] == "matching"
    assert admin_client.post(f"{base}/photos/verify", json={**check, "photo_id": "never-seen"}).json()["status"] == "missing"

    # An upload that is sent anyway is accepted but not kept, and nor is a folder scan.
    response = upload()
    assert response.status_code == 200 and response.json()["created"] is False
    assert not preview.exists()
    preview.write_bytes(b"AGAIN")
    assert admin_client.post(f"{base}/ingest").json()["ingested"] == 0
    assert db_session.get(Photo, "photo-002") is None

    assert admin_client.post(f"{base}/gallery/allow-deleted").json() == {"allowed": 1}
    assert upload().json()["created"] is True


def test_deleted_photo_does_not_block_bib_upload(admin_client, db_session, test_event, test_photos):
    base = _base(test_event)
    admin_client.post(f"{base}/gallery/delete", json={"photo_ids": ["photo-002"]})
    tags = [{"photo_id": "photo-001", "bib": "17"}, {"photo_id": "photo-002", "bib": "99"}]
    assert admin_client.post(f"{base}/tags/bibs", json={"tags": tags}).json() == {"added": 1, "skipped_deleted": 1}
    unknown = admin_client.post(f"{base}/tags/bibs", json={"tags": [{"photo_id": "never-seen", "bib": "1"}]})
    assert unknown.status_code == 400


def test_event_with_deleted_photos_can_be_removed(admin_client, db_session, test_event, test_photos):
    admin_client.post(f"{_base(test_event)}/gallery/delete", json={"photo_ids": ["photo-002"]})
    assert admin_client.delete(f"/api/admin/events/{test_event.id}").status_code == 200


def test_public_previews_leave_caches_within_an_hour(admin_client, test_event, test_photos):
    from pathlib import Path
    response = admin_client.get(f"/proofs/{test_event.slug}/photo-001.jpg")
    assert response.headers["cache-control"] == "public, max-age=3600"
    config = Path(__file__).parents[2] / "nginx/nginx.conf"
    block = config.read_text(encoding="utf-8").split("location ^~ /_internal_proofs/")[1].split("}")[0]
    assert '"public, max-age=3600"' in block
