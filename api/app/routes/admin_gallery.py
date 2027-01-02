"""Per-photo admin work: hide, delete and correct bib numbers."""
import math

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.deps import get_db, require_admin
from app.event_access import create_admin_preview_token
from app.photo_identity import remove_photos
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
    DeletedPhoto,
    Event,
    OrderItem,
    Photo,
    PhotoState,
    PhotoTag,
)

router = APIRouter(prefix="/api/admin/events/{event_id}", tags=["admin"],
                   dependencies=[Depends(require_admin)])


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
            hidden_until_original=photo.hidden_until_original,
            has_original=photo.state != PhotoState.MISSING,
            has_orders=photo.id in ordered,
            bibs=bibs[photo.id],
        )
        for photo in photos
    ]


def _deleted_count(event_id: int, db: Session) -> int:
    """Pictures, not numbers: one picture can be remembered under several."""
    picture = func.coalesce(DeletedPhoto.original_sha256, DeletedPhoto.proof_sha256, DeletedPhoto.photo_id)
    return db.query(func.count(picture.distinct())).filter(DeletedPhoto.event_id == event_id).scalar()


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
        deleted_count=_deleted_count(event_id, db),
    )


@router.post("/gallery/visibility", response_model=list[AdminGalleryPhotoOut])
def set_photo_visibility(event_id: int, req: PhotoVisibilityRequest,
                         db: Session = Depends(get_db)) -> list[AdminGalleryPhotoOut]:
    event = _event(event_id, db)
    photos = _selected_photos(event_id, req.photo_ids, db)
    for photo in photos:
        photo.is_hidden = req.hidden
        photo.hidden_until_original = False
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

    deleted = [photo.id for photo in doomed]
    remove_photos(event_id, doomed, db)
    return DeletePhotosOut(deleted=deleted, kept_with_orders=sorted(ordered))


@router.post("/gallery/allow-deleted")
def allow_deleted_photos(event_id: int, db: Session = Depends(get_db)) -> dict[str, int]:
    """Forget which photos were deleted, so the desktop app can upload them again."""
    _event(event_id, db)
    allowed = _deleted_count(event_id, db)
    db.query(DeletedPhoto).filter(DeletedPhoto.event_id == event_id).delete(synchronize_session=False)
    db.query(Photo).filter(Photo.event_id == event_id, Photo.hidden_until_original.is_(True)).update(
        {Photo.is_hidden: False, Photo.hidden_until_original: False}, synchronize_session=False)
    db.commit()
    return {"allowed": allowed}
