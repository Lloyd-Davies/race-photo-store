def test_list_events_empty(client):
    resp = client.get("/api/events")
    assert resp.status_code == 200
    assert resp.json() == []


def test_list_events(client, test_event):
    resp = client.get("/api/events")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data) == 1
    assert data[0]["slug"] == test_event.slug
    assert data[0]["name"] == test_event.name


def test_get_event_by_slug(client, test_event):
    resp = client.get(f"/api/events/{test_event.slug}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["id"] == test_event.id
    assert data["slug"] == test_event.slug
    assert data["name"] == test_event.name
    assert data["cover_url"] is None


def test_event_cover_fields_and_endpoint(client, db_session, test_event, tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from photostore.config import settings

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))
    cover = storage / "covers" / test_event.slug / "cover.jpg"
    cover.parent.mkdir(parents=True, exist_ok=True)
    cover.write_bytes(b"FAKEJPEG")

    updated_at = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    test_event.cover_path = f"covers/{test_event.slug}/cover.jpg"
    test_event.cover_updated_at = updated_at
    db_session.flush()
    expected_url = f"/covers/{test_event.slug}.jpg?v={int(updated_at.timestamp())}"

    listed = client.get("/api/events")
    assert listed.status_code == 200
    event = listed.json()[0]
    assert "cover_photo_id" not in event
    assert event["cover_url"] == expected_url

    detail = client.get(f"/api/events/{test_event.slug}")
    assert detail.status_code == 200
    assert detail.json()["cover_url"] == expected_url

    cover_resp = client.get(f"/api/events/{test_event.slug}/cover")
    assert cover_resp.status_code == 200
    assert cover_resp.headers["X-Accel-Redirect"].endswith(f"/{test_event.slug}/cover.jpg")
    assert cover_resp.headers["Cache-Control"] == "public, max-age=2592000, immutable"

    public_cover = client.get(f"/covers/{test_event.slug}.jpg")
    assert public_cover.status_code == 200
    assert public_cover.headers["X-Accel-Redirect"].endswith(f"/{test_event.slug}/cover.jpg")


def test_get_event_by_legacy_id_alias(client, test_event):
    resp = client.get(f"/api/events/{test_event.id}")
    assert resp.status_code == 200
    data = resp.json()
    assert data["id"] == test_event.id
    assert data["slug"] == test_event.slug


def test_list_events_enforces_visibility_windows(client, db_session):
    from datetime import datetime, timedelta, timezone

    from photostore.models import Event, EventStatus

    now = datetime.now(timezone.utc)
    visible = Event(
        slug="visible-event",
        name="Visible Event",
        date=now,
        status=EventStatus.ACTIVE,
        public_until=now + timedelta(days=2),
        archive_after=now + timedelta(days=7),
    )
    expired_public = Event(
        slug="expired-public-event",
        name="Expired Public",
        date=now,
        status=EventStatus.ACTIVE,
        public_until=now - timedelta(minutes=1),
    )
    archived_status = Event(
        slug="archived-status-event",
        name="Archived Status",
        date=now,
        status=EventStatus.ARCHIVED,
    )
    archived_by_window = Event(
        slug="archive-window-event",
        name="Archive Window",
        date=now,
        status=EventStatus.ACTIVE,
        archive_after=now - timedelta(minutes=1),
    )
    db_session.add_all([visible, expired_public, archived_status, archived_by_window])
    db_session.flush()

    resp = client.get("/api/events")
    assert resp.status_code == 200
    slugs = {event["slug"] for event in resp.json()}
    assert "visible-event" in slugs
    assert "expired-public-event" not in slugs
    assert "archived-status-event" not in slugs
    assert "archive-window-event" not in slugs


def test_get_event_enforces_visibility_windows(client, db_session):
    from datetime import datetime, timedelta, timezone

    from photostore.models import Event, EventStatus, Photo

    now = datetime.now(timezone.utc)
    expired = Event(
        slug="expired-detail-event",
        name="Expired Detail",
        date=now,
        status=EventStatus.ACTIVE,
        public_until=now - timedelta(minutes=1),
    )
    archived = Event(
        slug="archived-detail-event",
        name="Archived Detail",
        date=now,
        status=EventStatus.ARCHIVED,
    )
    db_session.add_all([expired, archived])
    db_session.flush()

    assert client.get("/api/events/expired-detail-event").status_code == 404
    assert client.get("/api/events/archived-detail-event").status_code == 404
    assert client.get("/api/events/missing-detail-event").status_code == 404


def test_list_photos(client, test_event, test_photos):
    resp = client.get(f"/api/events/{test_event.id}/photos")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 3
    assert len(data["photos"]) == 3
    # Public events use cache-friendly canonical slug proof URLs.
    for photo in data["photos"]:
        assert photo["proof_url"] == f"/proofs/{test_event.slug}/{photo['photo_id']}.jpg"
        assert "photo_id" in photo


def test_list_photos_orders_by_captured_at(client, db_session, test_event, test_photos):
    from datetime import datetime, timezone

    test_photos[0].captured_at = datetime(2026, 2, 18, 10, 15, tzinfo=timezone.utc)
    test_photos[1].captured_at = datetime(2026, 2, 18, 9, 5, tzinfo=timezone.utc)
    test_photos[2].captured_at = datetime(2026, 2, 18, 9, 45, tzinfo=timezone.utc)
    db_session.flush()

    resp = client.get(f"/api/events/{test_event.id}/photos")
    assert resp.status_code == 200

    ids = [photo["photo_id"] for photo in resp.json()["photos"]]
    assert ids == [test_photos[1].id, test_photos[2].id, test_photos[0].id]


def test_list_photos_by_slug(client, test_event, test_photos):
    resp = client.get(f"/api/events/{test_event.slug}/photos")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 3
    assert len(data["photos"]) == 3


def test_list_photos_pagination(client, test_event, test_photos):
    resp = client.get(f"/api/events/{test_event.id}/photos?page=1&page_size=2")
    assert resp.status_code == 200
    data = resp.json()
    assert len(data["photos"]) == 2
    assert data["total"] == 3
    assert data["pages"] == 2


def test_list_photos_bib_filter(client, db_session, test_event, test_photos):
    from photostore.models import PhotoTag

    db_session.add(PhotoTag(
        photo_id=test_photos[0].id,
        tag_type="bib",
        value="42",
        confidence=0.99,
    ))
    db_session.flush()

    resp = client.get(f"/api/events/{test_event.id}/photos?bib=42")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 1
    assert data["photos"][0]["photo_id"] == test_photos[0].id


def test_list_photos_bib_filter_matches_trimmed_and_zero_padded_values(client, db_session, test_event, test_photos):
    from photostore.models import PhotoTag

    db_session.add(PhotoTag(
        photo_id=test_photos[0].id,
        tag_type="bib",
        value=" 0042 ",
        confidence=0.99,
    ))
    db_session.flush()

    resp = client.get(f"/api/events/{test_event.id}/photos?bib=42")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 1
    assert data["photos"][0]["photo_id"] == test_photos[0].id


def test_list_photos_unknown_event(client):
    resp = client.get("/api/events/99999/photos")
    assert resp.status_code == 200
    assert resp.json()["total"] == 0


def test_list_photos_hidden_event_returns_empty(client, db_session):
    from datetime import datetime, timezone

    from photostore.models import Event, EventStatus, Photo

    event = Event(
        slug="hidden-event",
        name="Hidden Event",
        date=datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc),
        status=EventStatus.ARCHIVED,
    )
    db_session.add(event)
    db_session.flush()

    db_session.add(Photo(
        id="hidden-001",
        event_id=event.id,
        proof_path=f"proofs/{event.slug}/hidden-001.jpg",
        original_path=f"originals/{event.slug}/hidden-001.jpg",
    ))
    db_session.flush()

    resp = client.get(f"/api/events/{event.id}/photos")
    assert resp.status_code == 200
    assert resp.json()["total"] == 0


def test_list_photos_time_filter(client, db_session, test_event, test_photos):
    from datetime import datetime, timezone

    test_photos[0].captured_at = datetime(2026, 2, 18, 9, 5, tzinfo=timezone.utc)
    test_photos[1].captured_at = datetime(2026, 2, 18, 9, 45, tzinfo=timezone.utc)
    test_photos[2].captured_at = datetime(2026, 2, 18, 10, 15, tzinfo=timezone.utc)
    db_session.flush()

    resp = client.get(f"/api/events/{test_event.id}/photos?start_time=09:30&end_time=10:00")
    assert resp.status_code == 200
    data = resp.json()
    assert data["total"] == 1
    assert data["photos"][0]["photo_id"] == test_photos[1].id


def test_list_photos_time_filter_invalid_format(client, test_event, test_photos):
    resp = client.get(f"/api/events/{test_event.id}/photos?start_time=9am")
    assert resp.status_code == 400


def test_list_photos_locked_requires_unlock(client, db_session):
    from datetime import datetime, timezone

    from app.event_access import hash_event_password
    from photostore.models import Event, Photo

    event = Event(
        slug="locked-event",
        name="Locked Event",
        date=datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc),
        is_password_protected=True,
        access_password_hash=hash_event_password("secret123"),
        access_hint="Team name",
    )
    db_session.add(event)
    db_session.flush()

    db_session.add(Photo(
        id="locked-001",
        event_id=event.id,
        proof_path=f"proofs/{event.slug}/locked-001.jpg",
        original_path=f"originals/{event.slug}/locked-001.jpg",
    ))
    db_session.flush()

    resp = client.get(f"/api/events/{event.id}/photos")
    assert resp.status_code == 401


def test_unlock_event_and_list_photos(client, db_session):
    from datetime import datetime, timezone

    from app.event_access import hash_event_password
    from photostore.models import Event, Photo

    event = Event(
        slug="locked-event-2",
        name="Locked Event 2",
        date=datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc),
        is_password_protected=True,
        access_password_hash=hash_event_password("secret123"),
    )
    db_session.add(event)
    db_session.flush()

    db_session.add(Photo(
        id="locked-002",
        event_id=event.id,
        proof_path=f"proofs/{event.slug}/locked-002.jpg",
        original_path=f"originals/{event.slug}/locked-002.jpg",
    ))
    db_session.flush()

    bad = client.post(f"/api/events/{event.slug}/unlock", json={"password": "wrong"})
    assert bad.status_code == 401

    unlock = client.post(f"/api/events/{event.slug}/unlock", json={"secret": "secret123"})
    assert unlock.status_code == 200
    token = unlock.json()["access_token"]

    resp = client.get(
        f"/api/events/{event.slug}/photos",
        headers={"X-Event-Access": token},
    )
    assert resp.status_code == 200
    assert resp.json()["total"] == 1
    proof_url = resp.json()["photos"][0]["proof_url"]
    assert f"access_token={token}" in proof_url


def test_get_event_proof_unlocked_event(client, test_event, test_photos):
    photo_id = test_photos[0].id
    resp = client.get(f"/api/events/{test_event.id}/photos/{photo_id}/proof")
    assert resp.status_code == 200
    assert "X-Accel-Redirect" in resp.headers
    assert resp.headers["X-Accel-Redirect"].endswith(f"/{test_event.slug}/{photo_id}.jpg")
    assert resp.headers["Cache-Control"] == "no-store"


def test_event_proof_redirects_to_private_r2_after_validation(
    client, test_event, test_photos, monkeypatch
):
    from app.routes import events as events_module

    class FakeStorage:
        is_local = False

        def exists(self, key):
            return True

        def presigned_get_url(self, key, **kwargs):
            assert kwargs["response_content_type"] == "image/jpeg"
            return f"https://r2.example.test/{key}?signed=1"

    monkeypatch.setattr(events_module, "get_proof_storage_backend", lambda: FakeStorage())
    photo = test_photos[0]
    response = client.get(
        f"/api/events/{test_event.slug}/photos/{photo.id}/proof",
        follow_redirects=False,
    )
    assert response.status_code == 302
    assert response.headers["location"].endswith(f"{photo.proof_path}?signed=1")


def test_event_proof_falls_back_to_local_when_r2_object_missing(
    client, test_event, test_photos, monkeypatch
):
    from app.routes import events as events_module

    class MissingStorage:
        is_local = False

        def exists(self, key):
            return False

    monkeypatch.setattr(events_module, "get_proof_storage_backend", lambda: MissingStorage())
    photo = test_photos[0]
    response = client.get(f"/proofs/{test_event.slug}/{photo.id}.jpg")
    assert response.status_code == 200
    assert "x-accel-redirect" in response.headers


def test_get_public_proof_cacheable(client, test_event, test_photos):
    photo_id = test_photos[0].id
    resp = client.get(f"/proofs/{test_event.slug}/{photo_id}.jpg")
    assert resp.status_code == 200
    assert resp.headers["X-Accel-Redirect"].endswith(f"/{test_event.slug}/{photo_id}.jpg")
    assert resp.headers["Content-Type"] == "image/jpeg"
    assert resp.headers["Cache-Control"] == "public, max-age=2592000, immutable"


def test_get_public_proof_legacy_id_alias(client, test_event, test_photos):
    photo_id = test_photos[0].id
    resp = client.get(f"/proofs/{test_event.id}/{photo_id}.jpg")
    assert resp.status_code == 200
    assert resp.headers["X-Accel-Redirect"].endswith(f"/{test_event.slug}/{photo_id}.jpg")


def test_get_public_proof_hidden_event_returns_not_found(client, db_session, tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from photostore.config import settings
    from photostore.models import Event, EventStatus, Photo

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    event = Event(
        slug="hidden-public-proof-event",
        name="Hidden Public Proof Event",
        date=datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc),
        status=EventStatus.ARCHIVED,
    )
    db_session.add(event)
    db_session.flush()

    db_session.add(Photo(
        id="hidden-public-proof-001",
        event_id=event.id,
        proof_path=f"proofs/{event.slug}/hidden-public-proof-001.jpg",
        original_path=f"originals/{event.slug}/hidden-public-proof-001.jpg",
    ))
    db_session.flush()

    proof = storage / "proofs" / event.slug / "hidden-public-proof-001.jpg"
    proof.parent.mkdir(parents=True, exist_ok=True)
    proof.write_bytes(b"FAKEJPEG")

    resp = client.get(f"/proofs/{event.id}/hidden-public-proof-001.jpg")
    assert resp.status_code == 404


def test_get_public_proof_expired_event_returns_not_found(client, db_session, tmp_path, monkeypatch):
    from datetime import datetime, timedelta, timezone

    from photostore.config import settings
    from photostore.models import Event, Photo

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    event = Event(
        slug="expired-public-proof",
        name="Expired Public Proof",
        date=datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc),
        public_until=datetime.now(timezone.utc) - timedelta(minutes=1),
    )
    db_session.add(event)
    db_session.flush()

    db_session.add(Photo(
        id="expired-public-proof-001",
        event_id=event.id,
        proof_path=f"proofs/{event.slug}/expired-public-proof-001.jpg",
        original_path=f"originals/{event.slug}/expired-public-proof-001.jpg",
    ))
    db_session.flush()

    proof = storage / "proofs" / event.slug / "expired-public-proof-001.jpg"
    proof.parent.mkdir(parents=True, exist_ok=True)
    proof.write_bytes(b"FAKEJPEG")

    resp = client.get(f"/proofs/{event.id}/expired-public-proof-001.jpg")
    assert resp.status_code == 404


def test_get_event_cover_hidden_event_returns_not_found(client, db_session, tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from photostore.config import settings
    from photostore.models import Event, EventStatus, Photo

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    event = Event(
        slug="hidden-cover",
        name="Hidden Cover",
        date=datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc),
        status=EventStatus.ARCHIVED,
    )
    db_session.add(event)
    db_session.flush()

    event.cover_path = f"covers/{event.slug}/cover.jpg"
    event.cover_updated_at = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    db_session.flush()

    cover = storage / "covers" / event.slug / "cover.jpg"
    cover.parent.mkdir(parents=True, exist_ok=True)
    cover.write_bytes(b"FAKEJPEG")

    resp = client.get(f"/api/events/{event.slug}/cover")
    assert resp.status_code == 404


def test_get_public_proof_locked_event_returns_not_found(client, db_session, tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from app.event_access import hash_event_password
    from photostore.config import settings
    from photostore.models import Event, Photo

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    event = Event(
        slug="locked-public-proof",
        name="Locked Public Proof",
        date=datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc),
        is_password_protected=True,
        access_password_hash=hash_event_password("secret123"),
    )
    db_session.add(event)
    db_session.flush()

    db_session.add(Photo(
        id="locked-public-proof-001",
        event_id=event.id,
        proof_path=f"proofs/{event.slug}/locked-public-proof-001.jpg",
        original_path=f"originals/{event.slug}/locked-public-proof-001.jpg",
    ))
    db_session.flush()

    proof = storage / "proofs" / event.slug / "locked-public-proof-001.jpg"
    proof.parent.mkdir(parents=True, exist_ok=True)
    proof.write_bytes(b"FAKEJPEG")

    resp = client.get(f"/proofs/{event.id}/locked-public-proof-001.jpg")
    assert resp.status_code == 404


def test_get_event_cover_locked_event_requires_access(client, db_session, tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from app.event_access import hash_event_password
    from photostore.config import settings
    from photostore.models import Event

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    event = Event(
        slug="locked-cover",
        name="Locked Cover",
        date=datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc),
        is_password_protected=True,
        access_password_hash=hash_event_password("secret123"),
    )
    db_session.add(event)
    db_session.flush()

    event.cover_path = f"covers/{event.slug}/cover.jpg"
    event.cover_updated_at = datetime(2026, 6, 1, 12, 0, tzinfo=timezone.utc)
    db_session.flush()

    cover_file = storage / "covers" / event.slug / "cover.jpg"
    cover_file.parent.mkdir(parents=True, exist_ok=True)
    cover_file.write_bytes(b"FAKEJPEG")

    path = f"/api/events/{event.slug}/cover"
    assert client.get(path).status_code == 401
    assert client.get(f"/covers/{event.slug}.jpg").status_code == 404
    assert client.get(f"/api/events/{event.slug}/photos").status_code == 401
    assert client.get(f"/api/events/{event.slug}").json()["cover_url"] is None
    from app.event_access import create_event_access_token
    cover = client.get(path, headers={"X-Event-Access": create_event_access_token(event.id)[0]})
    assert cover.content == b"FAKEJPEG"
    assert cover.headers["Cache-Control"] == "private, no-store"
    token = client.post("/api/admin/login", json={"admin_token": "test-admin-token"}).json()["access_token"]
    assert client.get(path, headers={"Authorization": f"Bearer {token}"}).content == b"FAKEJPEG"

    photos = client.get(f"/api/events/{event.slug}/photos")
    assert photos.status_code == 401


def test_get_public_proof_missing_file_returns_not_found(client, db_session, tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from photostore.config import settings
    from photostore.models import Event, Photo

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    event = Event(
        slug="missing-public-proof",
        name="Missing Public Proof",
        date=datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc),
    )
    db_session.add(event)
    db_session.flush()

    db_session.add(Photo(
        id="missing-public-proof-001",
        event_id=event.id,
        proof_path=f"proofs/{event.slug}/missing-public-proof-001.jpg",
        original_path=f"originals/{event.slug}/missing-public-proof-001.jpg",
    ))
    db_session.flush()

    resp = client.get(f"/proofs/{event.id}/missing-public-proof-001.jpg")
    assert resp.status_code == 404


def test_get_public_proof_rejects_path_outside_proofs(client, db_session, tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from photostore.config import settings
    from photostore.models import Event, Photo

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    event = Event(
        slug="invalid-public-proof",
        name="Invalid Public Proof",
        date=datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc),
    )
    db_session.add(event)
    db_session.flush()

    db_session.add(Photo(
        id="invalid-public-proof-001",
        event_id=event.id,
        proof_path=f"originals/{event.slug}/invalid-public-proof-001.jpg",
        original_path=f"originals/{event.slug}/invalid-public-proof-001.jpg",
    ))
    db_session.flush()

    resp = client.get(f"/proofs/{event.id}/invalid-public-proof-001.jpg")
    assert resp.status_code == 500


def test_get_event_proof_locked_requires_token(client, db_session, tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from app.event_access import hash_event_password
    from photostore.config import settings
    from photostore.models import Event, Photo

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    event = Event(
        slug="locked-proof",
        name="Locked Proof",
        date=datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc),
        is_password_protected=True,
        access_password_hash=hash_event_password("secret123"),
    )
    db_session.add(event)
    db_session.flush()

    db_session.add(Photo(
        id="locked-proof-001",
        event_id=event.id,
        proof_path=f"proofs/{event.slug}/locked-proof-001.jpg",
        original_path=f"originals/{event.slug}/locked-proof-001.jpg",
    ))
    db_session.flush()

    proof = storage / "proofs" / event.slug / "locked-proof-001.jpg"
    proof.parent.mkdir(parents=True, exist_ok=True)
    proof.write_bytes(b"FAKEJPEG")

    locked = client.get(f"/api/events/{event.id}/photos/locked-proof-001/proof")
    assert locked.status_code == 401

    unlock = client.post(f"/api/events/{event.id}/unlock", json={"password": "secret123"})
    assert unlock.status_code == 200
    token = unlock.json()["access_token"]

    unlocked = client.get(
        f"/api/events/{event.id}/photos/locked-proof-001/proof",
        headers={"X-Event-Access": token},
    )
    assert unlocked.status_code == 200
    assert "X-Accel-Redirect" in unlocked.headers

    unlocked_query = client.get(
        f"/api/events/{event.id}/photos/locked-proof-001/proof?access_token={token}",
    )
    assert unlocked_query.status_code == 200


def test_get_event_proof_uses_stored_proof_path_for_accel_redirect(client, db_session, tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from photostore.config import settings
    from photostore.models import Event, Photo

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    event = Event(
        slug="proof-path-event",
        name="Proof Path Event",
        date=datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc),
    )
    db_session.add(event)
    db_session.flush()

    proof_rel = f"proofs/{event.slug}/subdir/custom-proof-name.jpeg"
    db_session.add(Photo(
        id="proof-path-001",
        event_id=event.id,
        proof_path=proof_rel,
        original_path=f"originals/{event.slug}/proof-path-001.jpg",
    ))
    db_session.flush()

    proof = storage / proof_rel
    proof.parent.mkdir(parents=True, exist_ok=True)
    proof.write_bytes(b"FAKEJPEG")

    resp = client.get(f"/api/events/{event.id}/photos/proof-path-001/proof")
    assert resp.status_code == 200
    assert resp.headers["X-Accel-Redirect"] == f"/_internal_proofs/{event.slug}/subdir/custom-proof-name.jpeg"


def test_unlock_hidden_event_returns_not_found(client, db_session):
    from datetime import datetime, timedelta, timezone

    from app.event_access import hash_event_password
    from photostore.models import Event

    now = datetime.now(timezone.utc)
    event = Event(
        slug="hidden-locked-event",
        name="Hidden Locked Event",
        date=now,
        is_password_protected=True,
        access_password_hash=hash_event_password("secret123"),
        public_until=now - timedelta(minutes=1),
    )
    db_session.add(event)
    db_session.flush()

    resp = client.post(f"/api/events/{event.id}/unlock", json={"secret": "secret123"})
    assert resp.status_code == 404


def test_get_event_proof_hidden_event_returns_not_found(client, db_session, tmp_path, monkeypatch):
    from datetime import datetime, timezone

    from photostore.config import settings
    from photostore.models import Event, EventStatus, Photo

    storage = tmp_path / "photos"
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))

    event = Event(
        slug="hidden-proof-event",
        name="Hidden Proof Event",
        date=datetime(2026, 3, 1, 10, 0, tzinfo=timezone.utc),
        status=EventStatus.ARCHIVED,
    )
    db_session.add(event)
    db_session.flush()

    db_session.add(Photo(
        id="hidden-proof-001",
        event_id=event.id,
        proof_path=f"proofs/{event.slug}/hidden-proof-001.jpg",
        original_path=f"originals/{event.slug}/hidden-proof-001.jpg",
    ))
    db_session.flush()

    proof = storage / "proofs" / event.slug / "hidden-proof-001.jpg"
    proof.parent.mkdir(parents=True, exist_ok=True)
    proof.write_bytes(b"FAKEJPEG")

    resp = client.get(f"/api/events/{event.id}/photos/hidden-proof-001/proof")
    assert resp.status_code == 404


def test_gallery_minute_boundaries(client, db_session, test_event, test_photos):
    from datetime import datetime, timezone

    for photo, (minute, second) in zip(test_photos, [(4, 0), (4, 59), (5, 0)]):
        photo.captured_at = datetime(2026, 12, 31, 12, minute, second, 999999, tzinfo=timezone.utc)
    db_session.flush()
    base = f"/api/events/{test_event.slug}"
    assert client.get(f"{base}/photo-times").json() == [
        {"start_minute": 720, "count": 2}, {"start_minute": 725, "count": 1},
    ]
    for query, expected in [
        ("start_time=12:04&end_time=12:04", 2), ("end_time=12:04", 2),
        ("start_time=12:05", 1), ("start_time=12:00&end_time=12:04", 2),
    ]:
        assert client.get(f"{base}/photos?{query}").json()["total"] == expected


def test_gallery_time_dst_and_midnight(client, db_session, test_event, test_photos):
    from datetime import datetime
    from sqlalchemy import text

    db_session.execute(text("SET LOCAL TIME ZONE 'America/New_York'"))
    base = f"/api/events/{test_event.id}"
    for instants, expected in [
        (["2026-03-29T00:59:59", "2026-03-29T01:00:00"], [(55, 1), (120, 1)]),
        (["2026-10-25T00:01:00", "2026-10-25T01:01:00"], [(60, 2)]),
        (["2026-07-01T22:59:59", "2026-07-01T23:00:00"], [(0, 1), (1435, 1)]),
    ]:
        for photo, iso in zip(test_photos, instants):
            photo.captured_at = datetime.fromisoformat(iso + "+00:00")
        db_session.flush()
        assert client.get(f"{base}/photo-times").json() == [
            {"start_minute": start, "count": count} for start, count in expected
        ]
    assert client.get(f"{base}/photos?start_time=23:59&end_time=00:00").json()["total"] == 2
    assert client.get(f"{base}/photos?end_time=00:00").json()["total"] == 1
    assert client.get(f"{base}/photos").json()["total"] == 3


def test_timeline_bib_visibility_and_missing_times(client, db_session, test_event, test_photos):
    from datetime import datetime, timezone
    from photostore.models import PhotoTag

    base = f"/api/events/{test_event.slug}"
    assert client.get(f"{base}/photo-times").json() == []
    for photo in test_photos[:2]:
        photo.captured_at = datetime(2026, 7, 1, 12, 1, tzinfo=timezone.utc)
    for value in ("42", "0042"):
        db_session.add(PhotoTag(photo_id=test_photos[0].id, tag_type="bib", value=value, confidence=1))
    db_session.flush()
    assert client.get(f"{base}/photo-times?bib=042").json() == [{"start_minute": 780, "count": 1}]
    assert client.get(f"{base}/photos?bib=042&start_time=13:00&end_time=13:04").json()["total"] == 1
    assert client.get("/api/events/unknown-race/photo-times").json() == []
    test_event.is_password_protected = True
    db_session.flush()
    assert client.get(f"{base}/photo-times").status_code == 401
