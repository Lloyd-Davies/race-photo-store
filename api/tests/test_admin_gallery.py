import hashlib
import io
from pathlib import Path

import pytest
from PIL import Image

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
    from app import photo_identity

    class BrokenR2:
        def delete(self, key):
            raise ConnectionError

    monkeypatch.setattr(photo_identity, "R2StorageBackend", BrokenR2)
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


def _file(event, kind, photo_id):
    from photostore.config import settings
    return Path(settings.STORAGE_ROOT, f"{kind}s", event.slug, f"{photo_id}.jpg")


def _jpeg(colour, taken=None, subsec=None):
    image, exif = Image.new("RGB", (40, 30), colour), Image.Exif()
    if taken:
        exif[0x8769] = {0x9003: taken, **({0x9291: subsec} if subsec else {})}
    out = io.BytesIO()
    image.save(out, "JPEG", exif=exif)
    return out.getvalue()


@pytest.fixture()
def desktop(admin_client, test_event):
    """Sends and checks files the way the desktop app does."""
    base = _base(test_event)

    class Desktop:
        def send(self, photo_id, kind, content):
            return admin_client.post(f"{base}/photos", data={"photo_id": photo_id, "kind": kind},
                                     files={"file": (f"{photo_id}.jpg", content, "image/jpeg")})

        def check(self, photo_id, kind, content):
            return admin_client.post(f"{base}/photos/verify", json={
                "photo_id": photo_id, "kind": kind, "expected_size": len(content),
                "expected_sha256": hashlib.sha256(content).hexdigest()}).json()["status"]

        def known(self):
            return {row["photo_id"] for row in
                    admin_client.get(f"{base}/photos/upload_status").json()["photos"] if row["record_exists"]}

        def delete(self, photo_id, preview=b"OLD-PREVIEW", original=b"OLD-ORIGINAL"):
            _file(test_event, "proof", photo_id).write_bytes(preview)
            _file(test_event, "original", photo_id).write_bytes(original)
            response = admin_client.post(f"{base}/gallery/delete", json={"photo_ids": [photo_id]})
            assert response.json()["deleted"] == [photo_id]

        def public(self):
            return {photo["photo_id"] for photo in
                    admin_client.get(f"/api/events/{test_event.slug}/photos").json()["photos"]}

    return Desktop()


def test_deleted_picture_is_not_brought_back(admin_client, db_session, test_event, test_photos, desktop):
    desktop.delete("photo-002")
    assert admin_client.get(f"{_base(test_event)}/gallery").json()["deleted_count"] == 1
    assert "photo-002" in desktop.known()

    # The same number, then the number it gets after the photos are renumbered.
    for number in ("photo-002", "photo-009"):
        assert desktop.check(number, "proof", b"OLD-PREVIEW") == "matching"
        for kind, content in (("proof", b"OLD-PREVIEW"), ("original", b"OLD-ORIGINAL")):
            response = desktop.send(number, kind, content)
            assert response.status_code == 200 and response.json()["created"] is False
            assert not _file(test_event, kind, number).exists()
            assert desktop.check(number, kind, content) == "matching"
        assert number in desktop.known() and db_session.get(Photo, number) is None

    _file(test_event, "proof", "photo-002").write_bytes(b"OLD-PREVIEW")
    assert admin_client.post(f"{_base(test_event)}/ingest").json()["ingested"] == 0


def test_another_picture_can_use_a_deleted_number(admin_client, test_event, test_photos, desktop):
    desktop.delete("photo-002")
    assert desktop.check("photo-002", "proof", b"NEW-PREVIEW") == "missing"
    assert desktop.check("photo-002", "original", b"NEW-ORIGINAL") == "missing"

    # Hidden until the original proves it is not the deleted picture.
    assert desktop.send("photo-002", "proof", b"NEW-PREVIEW").json()["created"] is True
    assert "photo-002" not in desktop.public()
    hidden = admin_client.get(f"{_base(test_event)}/gallery?show=hidden").json()["photos"]
    assert [photo["hidden_until_original"] for photo in hidden] == [True]
    desktop.send("photo-002", "original", b"NEW-ORIGINAL")
    assert "photo-002" in desktop.public()


@pytest.mark.parametrize("step", ["send", "check"])
def test_deleted_picture_with_a_new_watermark_stays_offline(db_session, test_event, test_photos, desktop, step):
    desktop.delete("photo-002")
    desktop.send("photo-002", "proof", b"NEW-WATERMARK")
    assert "photo-002" not in desktop.public()
    getattr(desktop, step)("photo-002", "original", b"OLD-ORIGINAL")
    assert db_session.query(Photo).filter_by(id="photo-002").first() is None
    assert not _file(test_event, "proof", "photo-002").exists()
    assert desktop.check("photo-002", "proof", b"NEW-WATERMARK") == "matching"
    assert desktop.check("photo-002", "original", b"OLD-ORIGINAL") == "matching"


def test_operator_choice_replaces_the_automatic_hiding(admin_client, test_event, test_photos, desktop):
    base = _base(test_event)
    desktop.delete("photo-002")
    desktop.send("photo-002", "proof", b"NEW-PREVIEW")
    admin_client.post(f"{base}/gallery/visibility", json={"photo_ids": ["photo-002"], "hidden": True})
    desktop.send("photo-002", "original", b"NEW-ORIGINAL")
    assert "photo-002" not in desktop.public()


def test_allow_deleted_lets_photos_return(admin_client, test_event, test_photos, desktop):
    desktop.delete("photo-002")
    desktop.send("photo-009", "proof", b"OLD-PREVIEW")
    desktop.delete("photo-003", b"THIRD-PREVIEW", b"THIRD-ORIGINAL")
    desktop.send("photo-003", "proof", b"NEW-PREVIEW")
    admin_client.post(f"{_base(test_event)}/gallery/allow-deleted")
    assert "photo-003" in desktop.public()
    assert desktop.send("photo-002", "proof", b"OLD-PREVIEW").json()["created"] is True
    assert "photo-002" in desktop.public()


def test_number_taken_by_a_deleted_picture_is_removed(db_session, test_event, test_photos, desktop):
    desktop.delete("photo-002")
    _file(test_event, "original", "photo-003").write_bytes(b"THIRD-ORIGINAL")
    assert desktop.check("photo-003", "original", b"OLD-ORIGINAL") == "mismatched"
    assert desktop.send("photo-003", "proof", b"OLD-PREVIEW").json()["created"] is False
    assert _file(test_event, "proof", "photo-003").read_bytes() == b"FAKEJPEG"
    desktop.send("photo-003", "original", b"OLD-ORIGINAL")
    assert db_session.query(Photo).filter_by(id="photo-003").first() is None


def test_identical_copy_the_operator_kept_is_left_alone(db_session, test_event, test_photos, desktop):
    desktop.delete("photo-002", b"FAKEJPEG", b"FAKEJPEG")
    desktop.send("photo-001", "original", b"FAKEJPEG")
    assert db_session.query(Photo).filter_by(id="photo-001").one()
    assert _file(test_event, "original", "photo-001").exists()


def test_ordered_photo_keeps_its_original(db_session, test_event, test_photos, desktop):
    _order(db_session, test_photos[0])
    stored = _file(test_event, "original", "photo-001")
    response = desktop.send("photo-001", "original", b"ANOTHER PICTURE")
    assert response.status_code == 409 and "photo-001 has been ordered" in response.json()["detail"]
    assert stored.read_bytes() == b"FAKEJPEG" and not list(stored.parent.glob("*.tmp"))
    assert desktop.send("photo-001", "original", b"FAKEJPEG").status_code == 200
    assert desktop.send("photo-003", "original", b"ANOTHER PICTURE").status_code == 200


def test_ordered_photo_preview_can_be_remade_but_not_swapped(db_session, test_event, test_photos, desktop):
    _order(db_session, test_photos[0])
    taken = "2026:02:18 10:00:00"
    assert desktop.send("photo-001", "proof", _jpeg("blue")).status_code == 409
    _file(test_event, "proof", "photo-001").write_bytes(_jpeg("red", taken, "10"))
    assert desktop.send("photo-001", "proof", _jpeg("maroon", taken, "10")).status_code == 200
    assert desktop.send("photo-001", "proof", _jpeg("blue", taken, "55")).status_code == 409
    assert desktop.send("photo-001", "proof", _jpeg("blue", "2026:02:18 10:07:00")).status_code == 409


def test_late_original_must_match_the_ordered_preview(db_session, test_event, test_photos, desktop):
    photo = test_photos[0]
    _order(db_session, photo)
    photo.state = PhotoState.MISSING
    db_session.flush()
    _file(test_event, "original", "photo-001").unlink()
    _file(test_event, "proof", "photo-001").write_bytes(_jpeg("red", "2026:02:18 10:00:00"))
    assert desktop.send("photo-001", "original", _jpeg("blue", "2026:02:18 10:07:00")).status_code == 409
    assert desktop.send("photo-001", "original", _jpeg("red", "2026:02:18 10:00:00")).status_code == 200


def test_cloud_checksum_uses_the_recorded_value(monkeypatch):
    from types import SimpleNamespace
    from photostore.storage import R2StorageBackend

    class Missing(Exception):
        response = {"Error": {"Code": "404"}}

    def head(Bucket, Key):
        if Key == "gone":
            raise Missing
        return {"Metadata": {"sha256": "recorded"} if Key == "new" else {}}

    backend = R2StorageBackend("bucket", "https://storage.example.com", "id", "secret")
    backend._client = SimpleNamespace(
        head_object=head, get_object=lambda Bucket, Key: {"Body": io.BytesIO(b"old upload")})
    assert backend.checksum("new") == "recorded"
    assert backend.checksum("old") == hashlib.sha256(b"old upload").hexdigest()
    with pytest.raises(FileNotFoundError):
        backend.checksum("gone")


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
