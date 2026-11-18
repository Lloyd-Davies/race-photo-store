import hashlib
from io import BytesIO
from unittest.mock import Mock, patch

import pytest


def payload(data=b'original', kind='original'):
    return dict(photo_id='synthetic-check', kind=kind, expected_size=len(data),
                expected_sha256=hashlib.sha256(data).hexdigest())


def upload(client, event, data=b'original', **extra):
    return client.post(f'/api/admin/events/{event.id}/photos',
                       data=dict(photo_id='synthetic-check', kind='original', **extra),
                       files={'file': ('synthetic.jpg', data, 'image/jpeg')})


@pytest.mark.parametrize('replacement,extra', [
    (b'', {}), (b'bad', {'expected_size': 8}),
    (b'badbytes', {'expected_sha256': hashlib.sha256(b'original').hexdigest()}),
])
def test_invalid_replacement_preserves_original(admin_client, test_event, replacement, extra):
    assert upload(admin_client, test_event).status_code == 200
    assert upload(admin_client, test_event, replacement, **extra).status_code == 422
    result = admin_client.post(f'/api/admin/events/{test_event.id}/photos/verify', json=payload())
    assert result.json() == {'status': 'matching'}


def test_verification_reads_bytes_and_requires_record(admin_client, test_event):
    endpoint = f'/api/admin/events/{test_event.id}/photos/verify'
    assert admin_client.post(endpoint, json=payload()).json()['status'] == 'missing'
    assert upload(admin_client, test_event).status_code == 200
    assert admin_client.post(endpoint, json=payload(b'altered!')).json()['status'] == 'mismatched'
    assert admin_client.post(endpoint, json=payload()).json()['status'] == 'matching'


def test_verification_uses_active_backend_and_sanitizes_failure(admin_client, test_event):
    assert upload(admin_client, test_event).status_code == 200
    endpoint = f'/api/admin/events/{test_event.id}/photos/verify'
    backend = Mock()
    with patch('app.routes.admin.get_original_storage_backend', return_value=backend):
        backend.fingerprint.return_value = (0, hashlib.sha256(b'').hexdigest())
        assert admin_client.post(endpoint, json=payload()).json()['status'] == 'mismatched'
        backend.fingerprint.side_effect = FileNotFoundError()
        assert admin_client.post(endpoint, json=payload()).json()['status'] == 'missing'
        backend.fingerprint.side_effect = RuntimeError('private provider details')
        assert admin_client.post(endpoint, json=payload()).json() == {'status': 'unavailable'}
    with patch('app.routes.admin.get_original_storage_backend', side_effect=RuntimeError('private configuration')):
        assert admin_client.post(endpoint, json=payload()).json() == {'status': 'unavailable'}


def test_valid_expected_upload_is_backwards_compatible(admin_client, test_event):
    expected = payload()
    response = upload(admin_client, test_event, expected_size=expected['expected_size'],
                      expected_sha256=expected['expected_sha256'].upper())
    assert response.status_code == 200
    assert response.json()['size_bytes'] == expected['expected_size']
    assert admin_client.get(f'/api/admin/events/{test_event.id}/photos/upload_status').status_code == 200


def test_storage_failure_preserves_previous_local_file(admin_client, test_event):
    assert upload(admin_client, test_event).status_code == 200
    backend = Mock(is_local=False)
    backend.upload_file.side_effect = RuntimeError('private provider details')
    with patch('app.routes.admin.get_original_storage_backend', return_value=backend):
        response = upload(admin_client, test_event, b'replacement')
        assert response.status_code == 503 and 'private provider' not in response.text
    assert admin_client.post(f'/api/admin/events/{test_event.id}/photos/verify', json=payload()).json()['status'] == 'matching'


def test_verify_requires_auth(client, test_event):
    endpoint = f'/api/admin/events/{test_event.id}/photos/verify'
    assert client.post(endpoint, json=payload()).status_code == 401


def test_verify_validates_scope(admin_client, test_event):
    endpoint = f'/api/admin/events/{test_event.id}/photos/verify'
    assert admin_client.post(endpoint, json={**payload(), 'photo_id': '../escape'}).status_code == 422
    assert admin_client.post(endpoint, json={**payload(), 'expected_size': 0}).status_code == 422


def test_r2_fingerprint_reads_body_not_etag():
    from photostore.storage import R2StorageBackend
    backend = R2StorageBackend(bucket='synthetic', endpoint_url='https://example.com',
                              access_key_id='synthetic', secret_access_key='synthetic')
    backend._client = Mock()
    body = BytesIO(b'actual stored bytes')
    backend._client.get_object.return_value = {'Body': body, 'ETag': 'untrusted'}
    assert backend.fingerprint('originals/synthetic/a.jpg') == (
        19, hashlib.sha256(b'actual stored bytes').hexdigest())
    assert body.closed


def test_bounded_batch_keeps_per_file_results(admin_client, test_event):
    assert upload(admin_client, test_event).status_code == 200
    endpoint = f'/api/admin/events/{test_event.id}/photos/verify-batch'
    photos = [payload(), payload(b'altered!'), {**payload(), 'photo_id': 'synthetic-absent'}]
    response = admin_client.post(endpoint, json={'photos': photos})
    assert response.status_code == 200
    assert [row['status'] for row in response.json()['photos']] == ['matching', 'mismatched', 'missing']
    assert admin_client.post(endpoint, json={'photos': photos * 4}).status_code == 422
    assert admin_client.post(endpoint, json={'photos': []}).status_code == 422
