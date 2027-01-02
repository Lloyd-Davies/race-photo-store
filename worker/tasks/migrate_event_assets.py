"""Copy one event's previews or originals to R2, in short resumable slices.

Slices keep long copies from occupying a worker that customers' ZIPs and emails
need, and keep each message well inside the broker's redelivery window.
"""
from datetime import datetime, timezone
from time import monotonic

from photostore.celery_app import celery_app
from photostore.db import SessionLocal
from photostore.models import (
    AssetMigrationStatus,
    AssetType,
    Event,
    EventAssetMigration,
    EventStatus,
    Photo,
)
from photostore.recovery import task_lock
from photostore.storage import LocalStorageBackend, R2StorageBackend

MIGRATION_ERROR_MAX_LENGTH = 1000
SLICE_SECONDS = 120
BUSY_RETRY_SECONDS = 60
TASK_NAME = "tasks.migrate_event_assets.migrate_event_assets"
ACTIVE = {AssetMigrationStatus.QUEUED, AssetMigrationStatus.RUNNING}


def _migration_path(photo: Photo, asset_type: AssetType) -> str:
    return photo.proof_path if asset_type == AssetType.PROOFS else photo.original_path


def _check_previews_copied(db, event: Event) -> None:
    proofs = (
        db.query(EventAssetMigration)
        .filter(
            EventAssetMigration.event_id == event.id,
            EventAssetMigration.asset_type == AssetType.PROOFS,
        )
        .first()
    )
    # A preview copy that is being checked again was already complete once.
    if not proofs or proofs.status not in {AssetMigrationStatus.READY, *ACTIVE}:
        raise ValueError("Proof migration must be ready before originals")


def _copy_photo(local_storage, r2_storage, key: str) -> bool:
    """Return True when uploaded, False when R2 already holds the same content."""
    local_path = local_storage.local_path(key)
    if not local_path.exists():
        if r2_storage.exists(key):
            return False  # R2 holds the only copy.
        raise FileNotFoundError(f"Local source not found: {key}")
    if r2_storage.matches(local_path, key):
        return False
    r2_storage.upload_file(local_path, key, content_type="image/jpeg")
    if not r2_storage.matches(local_path, key):
        raise RuntimeError(f"Object verification failed: {key}")
    return True


def _run_slice(db, migration: EventAssetMigration, event: Event) -> bool:
    """Copy photos until finished or out of time. Returns True when finished."""
    asset_type = migration.asset_type
    if asset_type == AssetType.ORIGINALS:
        if event.status == EventStatus.ARCHIVED:
            raise ValueError("Archived events must be restored before migrating originals")
        if migration.status == AssetMigrationStatus.QUEUED:
            _check_previews_copied(db, event)

    now = datetime.now(timezone.utc)
    if migration.status == AssetMigrationStatus.QUEUED:
        migration.status = AssetMigrationStatus.RUNNING
        migration.started_at = now
        migration.completed_at = None
        migration.last_photo_id = None
        migration.total_count = db.query(Photo).filter(Photo.event_id == event.id).count()
        migration.migrated_count = migration.skipped_count = migration.failed_count = 0
        migration.error = None
    migration.heartbeat_at = now
    db.commit()

    local_storage = LocalStorageBackend()
    r2_storage = R2StorageBackend()
    photos = db.query(Photo).filter(Photo.event_id == event.id)
    if migration.last_photo_id is not None:
        photos = photos.filter(Photo.id > migration.last_photo_id)

    deadline = monotonic() + SLICE_SECONDS
    for photo in photos.order_by(Photo.id.asc()).all():
        if monotonic() >= deadline:
            return False
        photo_id = photo.id
        try:
            if _copy_photo(local_storage, r2_storage, _migration_path(photo, asset_type)):
                migration.migrated_count += 1
            else:
                migration.skipped_count += 1
        except Exception as exc:
            migration.failed_count += 1
            if migration.failed_count <= 5:
                message = f"{photo_id}: {exc}"
                migration.error = "; ".join(filter(None, [migration.error, message]))[
                    :MIGRATION_ERROR_MAX_LENGTH
                ]
        migration.last_photo_id = photo_id
        migration.heartbeat_at = datetime.now(timezone.utc)
        db.commit()

    migration.completed_at = datetime.now(timezone.utc)
    migration.status = (
        AssetMigrationStatus.FAILED if migration.failed_count else AssetMigrationStatus.READY
    )
    db.commit()
    return True


@celery_app.task(name=TASK_NAME)
def migrate_event_assets(event_id: int, asset_type_value: str) -> None:
    db = SessionLocal()
    migration = None
    try:
        asset_type = AssetType(asset_type_value)
        event = db.query(Event).filter(Event.id == event_id).first()
        if not event:
            raise ValueError(f"Event {event_id} not found")
        migration = (
            db.query(EventAssetMigration)
            .filter(
                EventAssetMigration.event_id == event_id,
                EventAssetMigration.asset_type == asset_type,
            )
            .first()
        )
        if not migration:
            raise ValueError(f"Migration {event_id}/{asset_type.value} not found")

        # One copy at a time. The lock also makes redelivered messages harmless.
        with task_lock(db, 7213, 0) as acquired:
            db.refresh(migration)
            if migration.status not in ACTIVE:
                return
            if acquired:
                delay = None if _run_slice(db, migration, event) else 0
            else:
                migration.heartbeat_at = datetime.now(timezone.utc)
                db.commit()
                delay = BUSY_RETRY_SECONDS
        if delay is not None:
            celery_app.send_task(TASK_NAME, args=[event_id, asset_type.value], countdown=delay)

    except Exception as exc:
        if migration is not None:
            migration.status = AssetMigrationStatus.FAILED
            migration.completed_at = datetime.now(timezone.utc)
            migration.error = str(exc)[:MIGRATION_ERROR_MAX_LENGTH]
            db.commit()
        raise
    finally:
        db.close()
