"""Recognise photos by their contents.

The desktop app numbers photos again on every run, so the same photo_id can later
belong to a different picture. Checksums decide what was deleted and whether an
upload would swap the picture a customer bought.
"""
import logging
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException
from sqlalchemy.orm import Session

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
    fingerprint_stream,
    get_original_storage_backend,
    get_original_storage_backend_name,
    get_proof_storage_backend,
    get_proof_storage_backend_name,
)

logger = logging.getLogger(__name__)


def file_checksum(path: Path) -> str:
    with path.open("rb") as stream:
        return fingerprint_stream(stream)[1]


def deleted_photo_ids(event_id: int, db: Session) -> set[str]:
    return {row[0] for row in db.query(DeletedPhoto.photo_id).filter(DeletedPhoto.event_id == event_id)}


def is_deleted_content(event_id: int, kind: str, checksum: str, db: Session) -> bool:
    column = DeletedPhoto.proof_sha256 if kind == "proof" else DeletedPhoto.original_sha256
    return db.query(DeletedPhoto.id).filter(
        DeletedPhoto.event_id == event_id, column == checksum.lower()).first() is not None


def _stored_checksum(key: str, kind: str) -> str | None:
    """Checksum of the stored file, or None when there is no file."""
    backend = get_proof_storage_backend() if kind == "proof" else get_original_storage_backend()
    local = LocalStorageBackend()
    try:
        # The server copy is written with every upload and is quicker to read.
        return (local if local.exists(key) else backend).checksum(key)
    except FileNotFoundError:
        return None


def _capture_stamp(path: Path) -> tuple[str, str] | None:
    """Capture time and sub-seconds, which previews keep from the camera file."""
    from PIL import Image

    try:
        with Image.open(path) as image:
            exif = image.getexif()
            details = exif.get_ifd(0x8769) or {}
    except Exception:
        return None
    taken = details.get(0x9003) or details.get(0x9004) or exif.get(0x0132)
    return (str(taken).strip("\x00 "), str(details.get(0x9291) or "").strip("\x00 ")) if taken else None


def _stored_preview_stamp(photo: Photo) -> tuple[str, str] | None:
    local = LocalStorageBackend()
    if local.exists(photo.proof_path):
        return _capture_stamp(local.local_path(photo.proof_path))
    backend = get_proof_storage_backend()
    if backend.is_local or not backend.exists(photo.proof_path):
        return None
    with TemporaryDirectory() as folder:
        copy = Path(folder, "preview.jpg")
        backend.download_to_file(photo.proof_path, copy)
        return _capture_stamp(copy)


def _is_ordered(photo: Photo, db: Session) -> bool:
    return db.query(OrderItem.id).filter(OrderItem.photo_id == photo.id).first() is not None


def _refuse_different_picture(photo: Photo, kind: str, upload: Path, checksum: str) -> None:
    refusal = HTTPException(409, f"{photo.id} has been ordered, and this file does not match it. "
                                 "The store kept the one the customer chose.")
    stored = _stored_checksum(photo.original_path if kind == "original" else photo.proof_path, kind)
    if stored == checksum:
        return
    if kind == "original" and photo.state == PhotoState.READY and stored is not None:
        raise refusal
    # A preview may be remade, and a missing original sent late, if the camera
    # recorded the same moment.
    before, after = _stored_preview_stamp(photo), _capture_stamp(upload)
    if not (before and after):
        # Without camera times, a late original must still reach the customer, but
        # a preview that may show another picture is not worth the risk.
        if kind == "proof" and stored is not None:
            raise refusal
        return
    if (before[0] != after[0] or (before[1] and after[1] and before[1] != after[1])):
        raise refusal


def discard_upload(event: Event, photo: Photo | None, photo_id: str, kind: str,
                   upload: Path, checksum: str, db: Session) -> bool:
    """Whether to drop an upload because the operator deleted that picture.

    Raises 409 when it would replace the picture in a customer's order.
    """
    try:
        if photo is not None and _is_ordered(photo, db):
            _refuse_different_picture(photo, kind, upload, checksum)
            return False
        if not is_deleted_content(event.id, kind, checksum, db):
            return False
        if photo is None:
            # Also remember this number, so the desktop app counts it as sent.
            db.add(DeletedPhoto(event_id=event.id, photo_id=photo_id, **{f"{kind}_sha256": checksum}))
            db.commit()
            return True
        if _stored_checksum(photo.original_path if kind == "original" else photo.proof_path, kind) == checksum:
            return False  # An identical copy the operator kept.
    except (HTTPException, FileNotFoundError):
        raise
    except Exception as exc:
        logger.warning("photo_identity_check_failed error_type=%s", type(exc).__name__)
        raise HTTPException(503, "Photo storage unavailable; retry this upload") from None
    if kind == "original":
        # The number now belongs to a deleted picture, so nothing stays under it.
        remove_photos(event.id, [photo], db, original_sha256=checksum)
    return True


def remove_photos(event_id: int, photos: list[Photo], db: Session, *, original_sha256: str | None = None) -> None:
    """Delete photos and their files, and remember their contents. Commits."""
    if not photos:
        return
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
            remote_keys += [getattr(photo, attribute) for photo in photos]
    try:
        records = [DeletedPhoto(
            event_id=event_id,
            photo_id=photo.id,
            proof_sha256=_stored_checksum(photo.proof_path, "proof"),
            original_sha256=original_sha256 or _stored_checksum(photo.original_path, "original"),
        ) for photo in photos]
        if remote_keys:
            remote = R2StorageBackend()
            for key in remote_keys:
                remote.delete(key)
    except Exception as exc:
        logger.warning("photo_delete_storage_failed error_type=%s", type(exc).__name__)
        raise HTTPException(503, "Could not reach the stored photos. Nothing was removed from the store; "
                                 "try again.") from None

    ids = [photo.id for photo in photos]
    local_keys = [key for photo in photos for key in (photo.proof_path, photo.original_path)]
    db.query(PhotoTag).filter(PhotoTag.photo_id.in_(ids)).delete(synchronize_session=False)
    db.query(Photo).filter(Photo.id.in_(ids)).delete(synchronize_session=False)
    db.add_all(records)
    db.commit()

    local = LocalStorageBackend()
    for key in local_keys:
        try:
            local.delete(key)
        except OSError as exc:
            logger.warning("photo_delete_local_failed error_type=%s", type(exc).__name__)
