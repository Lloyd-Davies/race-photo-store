import math
import logging
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import FileResponse, RedirectResponse, Response, StreamingResponse
from sqlalchemy.orm import Session
from sqlalchemy import extract, func, or_, select

from app.deps import get_db, require_admin
from app.event_access import (
    create_event_access_token,
    verify_admin_preview_token,
    verify_event_access_token,
    verify_event_password,
)
from app.rate_limit import enforce_rate_limit
from app.schemas import EventOut, EventUnlockOut, EventUnlockRequest, PhotoListOut, PhotoOut, PhotoTimeBucket
from photostore.config import settings
from photostore.models import Event, EventStatus, Photo, PhotoState, PhotoTag
from photostore.pricing import effective_photo_price_pence, get_app_settings
from photostore.storage import R2StorageBackend, get_proof_storage_backend

router = APIRouter(prefix="/api", tags=["events"])
public_router = APIRouter(tags=["events"])
logger = logging.getLogger(__name__)

# Short, so a hidden or deleted photo also leaves browser and CDN caches.
# Keep in step with /_internal_proofs/ in nginx.conf.
PUBLIC_PROOF_CACHE_CONTROL = "public, max-age=3600"
PUBLIC_COVER_CACHE_CONTROL = "public, max-age=2592000, immutable"
LEGACY_PROOF_CACHE_CONTROL = "no-store"


def _is_event_publicly_visible(event: Event, now: datetime | None = None) -> bool:
    check_time = now or datetime.now(timezone.utc)
    if event.status != EventStatus.ACTIVE:
        return False
    if event.public_until and event.public_until < check_time:
        return False
    if event.archive_after and event.archive_after <= check_time:
        return False
    return True


def _event_out(event: Event, app_settings) -> EventOut:
    cover_url = None
    if event.cover_path and not event.is_password_protected:
        version = ""
        if event.cover_updated_at:
            updated_at = event.cover_updated_at
            if updated_at.tzinfo is None:
                updated_at = updated_at.replace(tzinfo=timezone.utc)
            version = f"?v={int(updated_at.timestamp())}"
        cover_url = f"/covers/{event.slug}.jpg{version}"

    return EventOut(
        id=event.id,
        slug=event.slug,
        name=event.name,
        date=event.date,
        location=event.location,
        status=event.status,
        is_password_protected=event.is_password_protected,
        access_hint=event.access_hint,
        public_until=event.public_until,
        archive_after=event.archive_after,
        photo_price_pence=event.photo_price_pence,
        effective_photo_price_pence=effective_photo_price_pence(event, app_settings),
        currency=app_settings.currency,
        cover_url=cover_url,
    )


def _resolve_event_ref(event_ref: str, db: Session) -> Event | None:
    event = db.query(Event).filter(Event.slug == event_ref).first()
    if event:
        return event
    if event_ref.isdigit():
        return db.query(Event).filter(Event.id == int(event_ref)).first()
    return None


def _resolve_visible_event_ref(event_ref: str, db: Session) -> Event | None:
    event = _resolve_event_ref(event_ref, db)
    if not event or not _is_event_publicly_visible(event):
        return None
    return event


def _proof_accel_path(photo: Photo) -> tuple[Path, str]:
    proof_abs = (Path(settings.STORAGE_ROOT) / photo.proof_path).resolve()
    proofs_root = (Path(settings.STORAGE_ROOT) / "proofs").resolve()

    try:
        proof_rel = proof_abs.relative_to(proofs_root)
    except ValueError:
        raise HTTPException(500, "Invalid proof image path")

    if not proof_abs.exists():
        raise HTTPException(404, "Proof image not found")

    return proof_abs, f"/_internal_proofs/{proof_rel.as_posix()}"


def _photo_proof_response(photo: Photo, cache_control: str) -> Response:
    storage = get_proof_storage_backend()
    if not storage.is_local:
        try:
            if storage.exists(photo.proof_path):
                return RedirectResponse(
                    storage.presigned_get_url(
                        photo.proof_path,
                        response_content_type="image/jpeg",
                    ),
                    status_code=302,
                    headers={"Cache-Control": "private, no-store"},
                )
        except Exception:
            logger.warning("Proof R2 read failed; using local fallback", exc_info=True)
    _, accel_path = _proof_accel_path(photo)
    return Response(
        status_code=200,
        headers={
            "X-Accel-Redirect": accel_path,
            "Content-Type": "image/jpeg",
            "Cache-Control": cache_control,
        },
    )


def _public_photo_proof_response(photo: Photo) -> Response:
    """Serve a crawlable preview without revealing an expiring signed URL."""
    storage = get_proof_storage_backend()
    if storage.is_local:
        return _photo_proof_response(photo, PUBLIC_PROOF_CACHE_CONTROL)

    if not isinstance(storage, R2StorageBackend):
        return _photo_proof_response(photo, PUBLIC_PROOF_CACHE_CONTROL)
    try:
        if not storage.exists(photo.proof_path):
            return _photo_proof_response(photo, PUBLIC_PROOF_CACHE_CONTROL)
        source = storage.client.get_object(
            Bucket=storage.bucket,
            Key=photo.proof_path.strip("/"),
        )["Body"]
        return StreamingResponse(
            source.iter_chunks(chunk_size=256 * 1024),
            media_type="image/jpeg",
            headers={"Cache-Control": PUBLIC_PROOF_CACHE_CONTROL},
        )
    except HTTPException:
        raise
    except Exception:
        logger.exception("Public proof R2 read failed")
        raise HTTPException(503, "Proof image temporarily unavailable")


def _event_cover_response(event: Event, private: bool = False) -> Response:
    if not event.cover_path:
        raise HTTPException(404, "Cover image not found")

    cover_abs = (Path(settings.STORAGE_ROOT) / event.cover_path).resolve()
    covers_root = (Path(settings.STORAGE_ROOT) / "covers").resolve()

    try:
        cover_rel = cover_abs.relative_to(covers_root)
    except ValueError:
        raise HTTPException(500, "Invalid cover image path")

    if not cover_abs.exists():
        raise HTTPException(404, "Cover image not found")

    if private or event.is_password_protected:
        # The internal nginx cover location always emits public cache headers.
        return FileResponse(cover_abs, media_type="image/jpeg", headers={"Cache-Control": "private, no-store"})

    return Response(
        status_code=200,
        headers={
            "X-Accel-Redirect": f"/_internal_covers/{cover_rel.as_posix()}",
            "Content-Type": "image/jpeg",
            "Cache-Control": PUBLIC_COVER_CACHE_CONTROL,
        },
    )


@router.get("/events", response_model=list[EventOut])
def list_events(db: Session = Depends(get_db)) -> list[EventOut]:
    now = datetime.now(timezone.utc)
    app_settings = get_app_settings(db)
    events = (
        db.query(Event)
        .filter(Event.status == EventStatus.ACTIVE)
        .filter(or_(Event.public_until.is_(None), Event.public_until >= now))
        .filter(or_(Event.archive_after.is_(None), Event.archive_after > now))
        .order_by(Event.date.desc())
        .all()
    )
    return [_event_out(event, app_settings) for event in events]


@router.get("/events/{event_ref}", response_model=EventOut)
def get_event(event_ref: str, db: Session = Depends(get_db)) -> EventOut:
    event = _resolve_visible_event_ref(event_ref, db)
    if not event:
        raise HTTPException(404, "Event not found")
    return _event_out(event, get_app_settings(db))


def _gallery_event(event_ref: str, x_event_access: str | None, db: Session) -> Event | None:
    event = _resolve_visible_event_ref(event_ref, db)
    if event and event.is_password_protected and not verify_event_access_token(x_event_access, event.id):
        raise HTTPException(401, "Event is locked. Unlock required.")
    return event


def photos_with_bib(bib: str):
    bib_value = bib.strip()
    tag_value = func.trim(PhotoTag.value)
    tags = select(PhotoTag.photo_id).where(PhotoTag.tag_type == "bib")
    if bib_value.isdigit():
        normalized_digits = bib_value.lstrip("0") or "0"
        return tags.where(
            or_(
                tag_value == bib_value,
                func.ltrim(tag_value, "0") == normalized_digits,
            )
        )
    return tags.where(tag_value == bib_value)


def gallery_order():
    return Photo.captured_at.asc().nullslast(), Photo.id.asc()


def _gallery_photos(db: Session, event: Event, bib: str | None):
    q = db.query(Photo).filter(Photo.event_id == event.id, Photo.is_hidden.is_(False))
    if bib is not None:
        q = q.filter(Photo.id.in_(photos_with_bib(bib)))
    return q


def _capture_minute():
    # Convert each UTC instant before extracting the clock time. This works
    # across UK clock changes regardless of the database session timezone.
    local = func.timezone("Europe/London", Photo.captured_at)
    return extract("hour", local) * 60 + extract("minute", local)


def _parse_minute(value: str) -> int:
    try:
        parsed = datetime.strptime(value, "%H:%M")
    except ValueError:
        raise HTTPException(400, "Invalid time format. Use HH:MM")
    return parsed.hour * 60 + parsed.minute


@router.get("/events/{event_ref}/photo-times", response_model=list[PhotoTimeBucket])
def photo_times(
    event_ref: str,
    bib: Optional[str] = Query(None),
    x_event_access: Optional[str] = Header(None),
    db: Session = Depends(get_db),
) -> list[PhotoTimeBucket]:
    """Nonempty five-minute UK time slots for the whole gallery or applied bib."""
    event = _gallery_event(event_ref, x_event_access, db)
    if not event:
        return []

    bucket = func.floor(_capture_minute() / 5).label("bucket")
    rows = (
        _gallery_photos(db, event, bib)
        .filter(Photo.captured_at.is_not(None))
        .with_entities(bucket, func.count(Photo.id))
        .group_by("bucket")
        .order_by("bucket")
        .all()
    )
    return [PhotoTimeBucket(start_minute=int(index) * 5, count=count) for index, count in rows]


@router.get("/events/{event_ref}/photos", response_model=PhotoListOut)
def list_photos(
    event_ref: str,
    page: int = Query(1, ge=1),
    bib: Optional[str] = Query(None),
    start_time: Optional[str] = Query(None, description="First UK minute, inclusive (HH:MM)"),
    end_time: Optional[str] = Query(None, description="Last UK minute, inclusive (HH:MM)"),
    page_size: int = Query(50, ge=1, le=200),
    x_event_access: Optional[str] = Header(None),
    db: Session = Depends(get_db),
) -> PhotoListOut:
    event = _gallery_event(event_ref, x_event_access, db)
    if not event:
        return PhotoListOut(photos=[], total=0, page=page, pages=1)

    q = _gallery_photos(db, event, bib)
    if start_time or end_time:
        minute = _capture_minute()
        start = _parse_minute(start_time) if start_time else 0
        end = _parse_minute(end_time) if end_time else 1439
        if start > end:  # A range spanning midnight, e.g. 23:55 through 00:04.
            q = q.filter(or_(minute >= start, minute <= end))
        else:
            q = q.filter(minute.between(start, end))

    total = q.count()
    photos = q.order_by(*gallery_order()).offset((page - 1) * page_size).limit(page_size).all()

    return PhotoListOut(
        photos=[
            PhotoOut(
                photo_id=p.id,
                proof_url=(
                    f"/api/events/{event.slug}/photos/{p.id}/proof?access_token={x_event_access}"
                    if event.is_password_protected and x_event_access
                    else f"/proofs/{event.slug}/{p.id}.jpg"
                ),
                captured_at=p.captured_at,
                preview_width=p.preview_width,
                preview_height=p.preview_height,
                original_pending=p.state == PhotoState.MISSING,
            )
            for p in photos
        ],
        total=total,
        page=page,
        pages=max(1, math.ceil(total / page_size)),
    )


@router.post("/events/{event_ref}/unlock", response_model=EventUnlockOut)
def unlock_event(
    event_ref: str,
    req: EventUnlockRequest,
    request: Request,
    db: Session = Depends(get_db),
) -> EventUnlockOut:
    event = _resolve_visible_event_ref(event_ref, db)
    if not event:
        raise HTTPException(404, "Event not found")

    enforce_rate_limit(request, scope="event-unlock", limit=15, window_seconds=60, suffix=str(event.id))

    if not event.is_password_protected:
        raise HTTPException(400, "Event is not password protected")

    access_secret = (req.secret or req.password or "").strip()
    if not access_secret:
        raise HTTPException(400, "Event secret is required")

    if not verify_event_password(access_secret, event.access_password_hash):
        raise HTTPException(401, "Invalid event secret")

    token, expires_at = create_event_access_token(event.id)
    return EventUnlockOut(access_token=token, expires_at=expires_at)


@router.get("/events/{event_ref}/cover")
def get_event_cover(
    event_ref: str,
    request: Request,
    authorization: Optional[str] = Header(None),
    x_admin_session: Optional[str] = Header(None),
    x_event_access: Optional[str] = Header(None),
    db: Session = Depends(get_db),
) -> Response:
    event = _resolve_event_ref(event_ref, db)
    if not event:
        raise HTTPException(404, "Cover image not found")
    if not _is_event_publicly_visible(event):
        # Drafts and archived events keep their cover in the admin area only.
        try:
            require_admin(request, authorization, x_admin_session)
        except HTTPException:
            raise HTTPException(404, "Cover image not found") from None
        return _event_cover_response(event, private=True)

    if event.is_password_protected and not verify_event_access_token(x_event_access, event.id):
        require_admin(request, authorization, x_admin_session)
    return _event_cover_response(event)


@router.get("/events/{event_ref}/photos/{photo_id}/proof")
def get_event_proof(
    event_ref: str,
    photo_id: str,
    x_event_access: Optional[str] = Header(None),
    access_token: Optional[str] = Query(None),
    db: Session = Depends(get_db),
) -> Response:
    provided_access = x_event_access or access_token
    event = _resolve_event_ref(event_ref, db)
    admin_preview = event is not None and verify_admin_preview_token(provided_access, event.id)
    if not event or not (admin_preview or _is_event_publicly_visible(event)):
        raise HTTPException(404, "Event not found")

    photo = (
        db.query(Photo)
        .filter(Photo.id == photo_id, Photo.event_id == event.id)
        .first()
    )
    if not photo or (photo.is_hidden and not admin_preview):
        raise HTTPException(404, "Photo not found")

    if event.is_password_protected and not verify_event_access_token(provided_access, event.id):
        raise HTTPException(401, "Event is locked. Unlock required.")

    return _photo_proof_response(photo, LEGACY_PROOF_CACHE_CONTROL)


@public_router.get("/proofs/{event_ref}/{photo_id}.jpg")
def get_public_proof(
    event_ref: str,
    photo_id: str,
    db: Session = Depends(get_db),
) -> Response:
    event = _resolve_visible_event_ref(event_ref, db)
    if (
        not event
        or event.is_password_protected
    ):
        raise HTTPException(404, "Proof image not found")

    photo = (
        db.query(Photo)
        .filter(Photo.id == photo_id, Photo.event_id == event.id)
        .first()
    )
    if not photo or photo.is_hidden:
        raise HTTPException(404, "Proof image not found")

    return _public_photo_proof_response(photo)


@public_router.get("/covers/{event_ref}.jpg")
def get_public_event_cover(
    event_ref: str,
    db: Session = Depends(get_db),
) -> Response:
    event = _resolve_visible_event_ref(event_ref, db)
    if not event or event.is_password_protected:
        raise HTTPException(404, "Cover image not found")
    return _event_cover_response(event)
