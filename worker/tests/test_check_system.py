import importlib
from datetime import timedelta
from unittest.mock import MagicMock

import pytest

from photostore.models import AssetMigrationStatus, AttentionNotice, Order, OrderStatus, PhotoState
from photostore.recovery import now, task_lock
from .test_migrate_event_assets import FakeR2, _module as copy_module, _seed


@pytest.fixture()
def checker(db_session, tmp_path, monkeypatch):
    from photostore.config import settings
    from photostore.pricing import get_app_settings
    module = importlib.import_module("worker.tasks.check_system")
    provider = MagicMock()
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(tmp_path / "photos"))
    monkeypatch.setattr(settings, "EMAIL_ENABLED", True)
    monkeypatch.setattr(module, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(module, "get_provider", lambda: provider)
    monkeypatch.setattr(module.celery_app, "send_task", MagicMock())
    get_app_settings(db_session).alert_email = "owner@example.com"
    event, migration = _seed(db_session, tmp_path / "photos")
    event.name = "Race <One>"
    migration.status = AssetMigrationStatus.FAILED
    db_session.flush()
    return module, provider, event, migration


def test_new_problem_is_emailed_once(checker, db_session):
    module, provider, event, migration = checker
    assert module.check_system.run() == 1
    message = provider.send.call_args.args[0]
    assert message.to_email == "owner@example.com"
    assert "Race &lt;One&gt;" in message.html_body and "Race <One>" in message.text_body
    assert module.check_system.run() == 0
    assert provider.send.call_count == 1


def test_failed_alert_is_retried(checker, db_session):
    module, provider, *_ = checker
    provider.send.side_effect = ConnectionError
    with pytest.raises(ConnectionError):
        module.check_system.run()
    provider.send.side_effect = None
    assert module.check_system.run() == 1


def test_dismissed_or_unaddressed_problems_are_not_emailed(checker, db_session):
    from photostore.pricing import get_app_settings
    module, provider, event, migration = checker
    get_app_settings(db_session).alert_email = None
    assert module.check_system.run() == 0
    get_app_settings(db_session).alert_email = "owner@example.com"
    db_session.get(AttentionNotice, f"copy:{migration.id}").dismissed_at = now()
    db_session.flush()
    assert module.check_system.run() == 0
    provider.send.assert_not_called()


def test_missing_files_get_a_day_before_alerting(checker, db_session, tmp_path):
    module, provider, event, migration = checker
    migration.status = AssetMigrationStatus.READY
    (tmp_path / "photos" / f"originals/{event.slug}/asset-0.jpg").unlink()
    db_session.flush()
    assert module.check_system.run() == 0
    db_session.query(AttentionNotice).update({AttentionNotice.first_seen_at: now() - timedelta(hours=25)})
    assert module.check_system.run() == 1


def test_stalled_copy_is_restarted(checker, db_session):
    module, _, event, migration = checker
    migration.status, migration.heartbeat_at = AssetMigrationStatus.RUNNING, now()
    db_session.flush()
    module.restart_stalled_copies(db_session)
    module.celery_app.send_task.assert_not_called()
    migration.heartbeat_at = now() - timedelta(minutes=20)
    db_session.flush()
    module.restart_stalled_copies(db_session)
    module.celery_app.send_task.assert_called_once()


@pytest.fixture()
def copier(db_session, tmp_path, monkeypatch):
    from photostore.config import settings
    module = copy_module()
    storage, r2 = tmp_path / "photos", FakeR2()
    event, migration = _seed(db_session, storage)
    monkeypatch.setattr(settings, "STORAGE_ROOT", str(storage))
    monkeypatch.setattr(module, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(module, "R2StorageBackend", lambda: r2)
    monkeypatch.setattr(module.celery_app, "send_task", MagicMock())
    return module, r2, storage, event, migration


def test_replaced_photo_is_copied_again(copier, db_session):
    module, r2, storage, event, migration = copier
    module.migrate_event_assets.run(event.id, "PROOFS")
    key = f"proofs/{event.slug}/asset-0.jpg"
    (storage / key).write_bytes(b"new edit")
    migration.status = AssetMigrationStatus.QUEUED
    db_session.flush()
    module.migrate_event_assets.run(event.id, "PROOFS")
    assert (migration.migrated_count, migration.skipped_count) == (1, 1)
    assert r2.content[key] == b"new edit"


def test_long_copy_continues_in_a_new_message(copier, db_session, monkeypatch):
    module, r2, storage, event, migration = copier
    clock = iter([0, 0, 1000])
    monkeypatch.setattr(module, "monotonic", lambda: next(clock))
    module.migrate_event_assets.run(event.id, "PROOFS")
    assert migration.status == AssetMigrationStatus.RUNNING and migration.migrated_count == 1
    module.celery_app.send_task.assert_called_once_with(module.TASK_NAME, args=[event.id, "PROOFS"], countdown=0)
    monkeypatch.setattr(module, "monotonic", lambda: 0)
    module.migrate_event_assets.run(event.id, "PROOFS")
    assert migration.status == AssetMigrationStatus.READY and migration.migrated_count == 2
    assert len(r2.uploads) == 2


def test_second_copy_waits_its_turn(copier, db_session):
    module, r2, storage, event, migration = copier
    with task_lock(db_session, 7213, 0) as acquired:
        assert acquired
        module.migrate_event_assets.run(event.id, "PROOFS")
    assert migration.status == AssetMigrationStatus.QUEUED and not r2.uploads
    assert module.celery_app.send_task.call_args.kwargs["countdown"] == module.BUSY_RETRY_SECONDS


def test_remote_only_photo_counts_as_copied(copier, db_session):
    module, r2, storage, event, migration = copier
    module.migrate_event_assets.run(event.id, "PROOFS")
    (storage / f"proofs/{event.slug}/asset-0.jpg").unlink()
    migration.status = AssetMigrationStatus.QUEUED
    db_session.flush()
    module.migrate_event_assets.run(event.id, "PROOFS")
    assert migration.status == AssetMigrationStatus.READY and migration.skipped_count == 2


def test_recovery_releases_order_when_originals_arrive(copier, db_session, monkeypatch):
    from photostore.fulfillment import mark_order_ready
    from photostore.models import OrderActivity, OrderItem, Photo
    _, _, storage, event, _ = copier
    module = importlib.import_module("worker.tasks.recover_orders")
    monkeypatch.setattr(module, "SessionLocal", lambda: db_session)
    photo = db_session.get(Photo, "asset-0")
    original = storage / photo.original_path
    original.unlink()
    photo.state = PhotoState.MISSING
    order = Order(stripe_session_id="free_waiting", email="runner@example.com", status=OrderStatus.PENDING)
    db_session.add(order)
    db_session.flush()
    db_session.add(OrderItem(order_id=order.id, photo_id=photo.id, unit_price_pence=0))
    db_session.flush()
    mark_order_ready(order, db_session)
    module.recover_orders.run()
    assert order.status == OrderStatus.PAID
    original.write_bytes(b"ARRIVED")
    module.recover_orders.run()
    assert order.status == OrderStatus.READY
    assert db_session.query(OrderActivity).filter_by(order_id=order.id, action="ORIGINALS_ARRIVED").count() == 1


def test_checking_previews_again_does_not_stop_an_originals_copy(copier, db_session, monkeypatch):
    from photostore.models import AssetType, EventAssetMigration
    module, r2, storage, event, previews = copier  # Previews are queued for another check.
    originals = EventAssetMigration(event_id=event.id, asset_type=AssetType.ORIGINALS,
                                    status=AssetMigrationStatus.QUEUED)
    db_session.add(originals)
    db_session.flush()
    clock = iter([0, 0, 1000])
    monkeypatch.setattr(module, "monotonic", lambda: next(clock))
    module.migrate_event_assets.run(event.id, "ORIGINALS")
    assert originals.status == AssetMigrationStatus.RUNNING
    previews.status = AssetMigrationStatus.FAILED  # Nor does a failed check once the copy has started.
    db_session.flush()
    monkeypatch.setattr(module, "monotonic", lambda: 0)
    module.migrate_event_assets.run(event.id, "ORIGINALS")
    assert originals.status == AssetMigrationStatus.READY and originals.migrated_count == 2


def test_originals_copy_still_needs_previews_first(copier, db_session):
    from photostore.models import AssetType, EventAssetMigration
    module, r2, storage, event, previews = copier
    previews.status = AssetMigrationStatus.FAILED
    originals = EventAssetMigration(event_id=event.id, asset_type=AssetType.ORIGINALS,
                                    status=AssetMigrationStatus.QUEUED)
    db_session.add(originals)
    db_session.flush()
    with pytest.raises(ValueError, match="Proof migration"):
        module.migrate_event_assets.run(event.id, "ORIGINALS")
    assert originals.status == AssetMigrationStatus.FAILED and not r2.uploads
