"""Tests for the send_email Celery task.

Tasks are invoked via .apply() for synchronous eager execution.
SessionLocal is monkeypatched to return the test's transactional session.
The Brevo HTTP provider is mocked so no real network calls are made.
"""

import importlib
import re
import sys
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlparse
from unittest.mock import MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _get_se_module():
    if "worker.tasks.send_email" not in sys.modules:
        importlib.import_module("worker.tasks.send_email")
    return sys.modules["worker.tasks.send_email"]


def _get_send_email_task():
    return _get_se_module().send_email


def _seed_order_and_communication(db_session, kind="ORDER_CONFIRMED", with_delivery=False):
    from photostore.models import (
        Communication, CommunicationKind, CommunicationStatus, Delivery,
        Event, Order, OrderStatus,
    )

    event = Event(
        slug="email-test",
        name="Email Test Race",
        date=datetime(2026, 3, 9, tzinfo=timezone.utc),
    )
    db_session.add(event)
    db_session.flush()

    order = Order(
        stripe_session_id=f"cs_test_email_{kind}",
        email="runner@example.com",
        status=OrderStatus.PAID,
    )
    db_session.add(order)
    db_session.flush()

    comm = Communication(
        order_id=order.id,
        kind=CommunicationKind(kind),
        provider="brevo",
        recipient_email=order.email,
        subject="Test subject",
        template_key=kind,
        status=CommunicationStatus.QUEUED,
        initiated_by="system",
        dedupe_key=f"order:{order.id}:{kind}:v1",
    )
    db_session.add(comm)
    db_session.flush()

    if with_delivery:
        db_session.add(Delivery(
            order_id=order.id,
            token="download-token-123",
            zip_path=f"zips/order-{order.id}.zip",
            event_slug=event.slug,
            expires_at=datetime.now(timezone.utc) + timedelta(days=30),
            max_downloads=5,
            download_count=0,
        ))
        db_session.flush()

    return order, comm


# ---------------------------------------------------------------------------
# Happy path
# ---------------------------------------------------------------------------

def test_send_email_creates_sent_communication_row(db_session, monkeypatch):
    from photostore.models import Communication, CommunicationStatus

    se_module = _get_se_module()

    order, comm = _seed_order_and_communication(db_session)

    mock_provider = MagicMock()
    mock_provider.send.return_value = "msg-brevo-123"

    monkeypatch.setattr(se_module, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(se_module, "_get_provider", lambda: mock_provider)

    _get_send_email_task().apply(args=[comm.id])

    db_session.refresh(comm)
    assert comm.status == CommunicationStatus.SENT
    assert comm.provider_message_id == "msg-brevo-123"
    assert comm.sent_at is not None
    assert comm.body_html is not None
    assert comm.body_text is not None


def test_send_email_stores_rendered_bodies(db_session, monkeypatch):
    se_module = _get_se_module()
    order, comm = _seed_order_and_communication(db_session)

    mock_provider = MagicMock()
    mock_provider.send.return_value = "msg-brevo-456"

    monkeypatch.setattr(se_module, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(se_module, "_get_provider", lambda: mock_provider)

    _get_send_email_task().apply(args=[comm.id])

    db_session.refresh(comm)
    assert "<html" in comm.body_html.lower() or len(comm.body_html) > 10
    assert len(comm.body_text) > 10


def test_send_email_order_status_link_includes_valid_access_token(db_session, monkeypatch):
    from photostore.order_access import verify_order_access_token

    se_module = _get_se_module()
    order, comm = _seed_order_and_communication(db_session)

    mock_provider = MagicMock()
    mock_provider.send.return_value = "msg-status-link"

    monkeypatch.setattr(se_module, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(se_module, "_get_provider", lambda: mock_provider)

    _get_send_email_task().apply(args=[comm.id])

    db_session.refresh(comm)
    match = re.search(r"http://testserver/orders/\d+\?access_token=[^\"<\s]+", comm.body_html)
    assert match is not None
    parsed = urlparse(match.group(0))
    token = parse_qs(parsed.query)["access_token"][0]
    assert parsed.path == f"/orders/{order.id}"
    assert verify_order_access_token(token, order.id)


def test_send_email_download_ready_links_to_order_page_not_direct_zip(db_session, monkeypatch):
    se_module = _get_se_module()
    order, comm = _seed_order_and_communication(
        db_session,
        kind="DOWNLOAD_READY",
        with_delivery=True,
    )

    mock_provider = MagicMock()
    mock_provider.send.return_value = "msg-download-link"

    monkeypatch.setattr(se_module, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(se_module, "_get_provider", lambda: mock_provider)

    _get_send_email_task().apply(args=[comm.id])

    db_session.refresh(comm)
    assert f"http://testserver/orders/{order.id}?access_token=" in comm.body_html
    assert f"Open your order: http://testserver/orders/{order.id}?access_token=" in comm.body_text
    assert "http://testserver/d/download-token-123" not in comm.body_html
    assert "http://testserver/d/download-token-123" not in comm.body_text
    assert "prepare a ZIP" in comm.body_html
    assert "/download/download-token-123" not in comm.body_html


# ---------------------------------------------------------------------------
# Failure handling
# ---------------------------------------------------------------------------

def test_send_email_provider_failure_sets_failed(db_session, monkeypatch):
    from photostore.models import CommunicationStatus

    se_module = _get_se_module()
    order, comm = _seed_order_and_communication(db_session, kind="DOWNLOAD_READY")

    mock_provider = MagicMock()
    mock_provider.send.side_effect = Exception("Brevo returned 500")

    monkeypatch.setattr(se_module, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(se_module, "_get_provider", lambda: mock_provider)

    # apply() with throw=False so we can inspect the result without raising
    result = _get_send_email_task().apply(args=[comm.id], throw=False)

    db_session.refresh(comm)
    assert comm.status == CommunicationStatus.FAILED
    assert comm.error_message == "Exception"


def test_send_email_retry_updates_existing_row_not_creates_new(db_session, monkeypatch):
    """Retries must update the existing communication row, not insert a new one."""
    from photostore.models import Communication, CommunicationStatus

    se_module = _get_se_module()
    order, comm = _seed_order_and_communication(db_session)

    call_count = {"n": 0}

    def _flaky_send(msg):
        call_count["n"] += 1
        if call_count["n"] < 2:
            raise Exception("transient failure")
        return "msg-retry-success"

    mock_provider = MagicMock()
    mock_provider.send.side_effect = _flaky_send

    monkeypatch.setattr(se_module, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(se_module, "_get_provider", lambda: mock_provider)

    # Patch retry to call task again immediately (no real Celery broker)
    original_task = _get_send_email_task()

    with patch.object(original_task, "retry", side_effect=lambda exc, countdown: original_task.apply(args=[comm.id]).get()):
        _get_send_email_task().apply(args=[comm.id])

    total_comm_rows = db_session.query(Communication).filter(
        Communication.order_id == order.id
    ).count()
    assert total_comm_rows == 1


def test_send_email_missing_communication_row_raises(db_session, monkeypatch):
    se_module = _get_se_module()

    monkeypatch.setattr(se_module, "SessionLocal", lambda: db_session)

    result = _get_send_email_task().apply(args=[999999], throw=False)
    assert result.failed()


@pytest.mark.parametrize("approved", [True, False])
def test_refunded_order_is_emailed_only_when_released_by_admin(db_session, monkeypatch, approved):
    se_module = _get_se_module()
    provider = MagicMock()
    provider.send.return_value = "msg-refund"
    monkeypatch.setattr(se_module, "SessionLocal", lambda: db_session)
    monkeypatch.setattr(se_module, "_get_provider", lambda: provider)
    order, comm = _seed_order_and_communication(db_session, kind="DOWNLOAD_READY", with_delivery=True)
    order.stripe_amount_refunded_pence = 100
    comm.metadata_json = {"refund_approved": True} if approved else None
    db_session.flush()
    _get_send_email_task().apply(args=[comm.id])
    assert provider.send.call_count == (1 if approved else 0)
