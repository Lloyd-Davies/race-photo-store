"""Per-photo admin work: hide, delete and correct bib numbers."""
import logging
import math
from datetime import datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.deps import get_db, require_admin
from app.event_access import create_admin_preview_token
from app.routes.events import gallery_order, photos_with_bib
from app.schemas import (
    AdminGalleryOut,
    AdminGalleryPhotoOut,
    DeletePhotosOut,
    PhotoBibsRequest,
    PhotoSelectionRequest,
    PhotoVisibilityRequest,
)
from photostore.models import (
    AssetMigrationStatus,
    AssetType,
    DeletedPhoto,
    Event,
    EventAssetMigration,
    OrderItem,
    Photo,
    PhotoState,
    PhotoTag,
)
from photostore.storage import (
    LocalStorageBackend,
    R2StorageBackend,
    get_original_storage_backend_name,
    get_proof_storage_backend_name,
)

router = APIRouter(prefix="/api/admin/events/{event_id}", tags=["admin"],
                   dependencies=[Depends(require_admin)])
logger = logging.getLogger(__name__)


def _event(event_id: int, db: Session) -> Event:
    event = db.query(Event).filter(Event.id == event_id).first()
    if not event:
        raise HTTPException(404, "Event not found")
    return event


def _selected_photos(event_id: int, photo_ids: list[str], db: Session) -> list[Photo]:
    wanted = set(photo_ids)
    photos = (db.query(Photo).filter(Photo.event_id == event_id, Photo.id.in_(wanted))
              .order_by(Photo.id).with_for_update().all())
    if len(photos) != len(wanted):
        raise HTTPException(404, "Some of these photos are no longer in this event. Reload the gallery.")
    return photos


def _photos_out(photos: list[Photo], event: Event, db: Session) -> list[AdminGalleryPhotoOut]:
    ids = [photo.id for photo in photos]
    bibs: dict[str, list[str]] = {photo_id: [] for photo_id in ids}
    for photo_id, value in db.query(PhotoTag.photo_id, PhotoTag.value).filter(
        PhotoTag.photo_id.in_(ids), PhotoTag.tag_type == "bib"
    ).order_by(PhotoTag.id):
        bibs[photo_id].append(value)
    ordered = {row[0] for row in db.query(OrderItem.photo_id).filter(OrderItem.photo_id.in_(ids)).distinct()}
    token = create_admin_preview_token(event.id)
    return [
        AdminGalleryPhotoOut(
            photo_id=photo.id,
            preview_url=f"/api/events/{event.slug}/photos/{photo.id}/proof?access_token={token}",
            captured_at=photo.captured_at,
            preview_width=photo.preview_width,
            preview_height=photo.preview_height,
            is_hidden=photo.is_hidden,
            has_original=photo.state != PhotoState.MISSING,
            has_orders=photo.id in ordered,
            bibs=bibs[photo.id],
        )
        for photo in photos
    ]


@router.get("/gallery", response_model=AdminGalleryOut)
def list_gallery(
    event_id: int,
    page: int = Query(1, ge=1),
    page_size: int = Query(60, ge=1, le=200),
    bib: str | None = Query(None),
    show: str = Query("all", pattern="^(all|hidden|no_bib|no_original)$"),
    db: Session = Depends(get_db),
) -> AdminGalleryOut:
    event = _event(event_id, db)
    photos = db.query(Photo).filter(Photo.event_id == event_id)
    if bib and bib.strip():
        photos = photos.filter(Photo.id.in_(photos_with_bib(bib)))
    if show == "hidden":
        photos = photos.filter(Photo.is_hidden.is_(True))
    elif show == "no_bib":
        photos = photos.filter(~Photo.id.in_(
            db.query(PhotoTag.photo_id).filter(PhotoTag.tag_type == "bib")))
    elif show == "no_original":
        photos = photos.filter(Photo.state == PhotoState.MISSING)

    total = photos.count()
    rows = photos.order_by(*gallery_order()).offset((page - 1) * page_size).limit(page_size).all()
    return AdminGalleryOut(
        photos=_photos_out(rows, event, db),
        total=total,
        page=page,
        pages=max(1, math.ceil(total / page_size)),
        hidden_count=db.query(func.count(Photo.id)).filter(
            Photo.event_id == event_id, Photo.is_hidden.is_(True)).scalar(),
        deleted_count=db.query(func.count(DeletedPhoto.photo_id)).filter(
            DeletedPhoto.event_id == event_id).scalar(),
    )


@router.post("/gallery/visibility", response_model=list[AdminGalleryPhotoOut])
def set_photo_visibility(event_id: int, req: PhotoVisibilityRequest,
                         db: Session = Depends(get_db)) -> list[AdminGalleryPhotoOut]:
    event = _event(event_id, db)
    photos = _selected_photos(event_id, req.photo_ids, db)
    for photo in photos:
        photo.is_hidden = req.hidden
    db.commit()
    return _photos_out(photos, event, db)


@router.put("/photos/{photo_id}/bibs", response_model=AdminGalleryPhotoOut)
def set_photo_bibs(event_id: int, photo_id: str, req: PhotoBibsRequest,
                   db: Session = Depends(get_db)) -> AdminGalleryPhotoOut:
    event = _event(event_id, db)
    photo = _selected_photos(event_id, [photo_id], db)[0]
    wanted = list(dict.fromkeys(value.strip() for value in req.bibs if value.strip()))
    if any(len(value) > 32 for value in wanted):
        raise HTTPException(400, "Bib numbers must be 32 characters or fewer")

    existing = {tag.value: tag for tag in db.query(PhotoTag).filter(
        PhotoTag.photo_id == photo_id, PhotoTag.tag_type == "bib")}
    for value, tag in existing.items():
        if value not in wanted:
            db.delete(tag)
    for value in wanted:
        if value not in existing:
            db.add(PhotoTag(photo_id=photo_id, tag_type="bib", value=value, confidence=1.0))
    photo.bibs_edited = True
    db.commit()
    return _photos_out([photo], event, db)[0]


@router.post("/gallery/delete", response_model=DeletePhotosOut)
def delete_photos(event_id: int, req: PhotoSelectionRequest,
                  db: Session = Depends(get_db)) -> DeletePhotosOut:
    """Permanently delete photos nobody has ordered; ordered ones are left untouched."""
    _event(event_id, db)
    photos = _selected_photos(event_id, req.photo_ids, db)
    ordered = {row[0] for row in db.query(OrderItem.photo_id).filter(
        OrderItem.photo_id.in_([photo.id for photo in photos])).distinct()}
    doomed = [photo for photo in photos if photo.id not in ordered]

    migrations = {row.asset_type: row.status for row in db.query(EventAssetMigration).filter(
        EventAssetMigration.event_id == event_id)}
    remote_keys = []
    for asset_type, backend, attribute in (
        (AssetType.PROOFS, get_proof_storage_backend_name(), "proof_path"),
        (AssetType.ORIGINALS, get_original_storage_backend_name(), "original_path"),
    ):
        status = migrations.get(asset_type, AssetMigrationStatus.NOT_STARTED)
        if status in {AssetMigrationStatus.QUEUED, AssetMigrationStatus.RUNNING}:
            raise HTTPException(409, "Wait for the cloud copy to finish before deleting photos")
        if backend != "local" or status != AssetMigrationStatus.NOT_STARTED:
            remote_keys += [getattr(photo, attribute) for photo in doomed]
    if remote_keys:
        try:
            remote = R2StorageBackend()
            for key in remote_keys:
                remote.delete(key)
        except Exception as exc:
            logger.warning("photo_delete_remote_failed error_type=%s", type(exc).__name__)
            raise HTTPException(503, "Could not delete the cloud copies. Nothing was removed from the store; "
                                     "try again.") from None

    deleted = [photo.id for photo in doomed]
    local_keys = [key for photo in doomed for key in (photo.proof_path, photo.original_path)]
    db.query(PhotoTag).filter(PhotoTag.photo_id.in_(deleted)).delete(synchronize_session=False)
    db.query(Photo).filter(Photo.id.in_(deleted)).delete(synchronize_session=False)
    if deleted:
        now = datetime.now(timezone.utc)
        db.execute(insert(DeletedPhoto).values([
            {"event_id": event_id, "photo_id": photo_id, "deleted_at": now} for photo_id in deleted
        ]).on_conflict_do_nothing())
    db.commit()

    local = LocalStorageBackend()
    for key in local_keys:
        try:
            local.delete(key)
        except OSError as exc:
            logger.warning("photo_delete_local_failed error_type=%s", type(exc).__name__)
    return DeletePhotosOut(deleted=deleted, kept_with_orders=sorted(ordered))


@router.post("/gallery/allow-deleted")
def allow_deleted_photos(event_id: int, db: Session = Depends(get_db)) -> dict[str, int]:
    """Forget which photos were deleted, so the desktop app can upload them again."""
    _event(event_id, db)
    allowed = db.query(DeletedPhoto).filter(DeletedPhoto.event_id == event_id).delete(synchronize_session=False)
    db.commit()
    return {"allowed": allowed}
