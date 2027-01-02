import hashlib

import pytest


PART = 8 * 1024 * 1024


class Missing(Exception):
    response = {"Error": {"Code": "404"}}


class FakeClient:
    head = None

    def head_object(self, **_):
        if self.head is None:
            raise Missing
        return self.head

    def upload_file(self, source, bucket, key, ExtraArgs):
        self.extra = ExtraArgs


@pytest.fixture()
def r2():
    from photostore.storage import R2StorageBackend
    backend = R2StorageBackend("bucket", "https://r2.example.test", "id", "secret")
    backend._client = FakeClient()
    return backend


def test_upload_records_checksum_used_for_matching(r2, tmp_path):
    source = tmp_path / "a.jpg"
    source.write_bytes(b"photo")
    assert r2.matches(source, "proofs/e/a.jpg") is False
    r2.upload_file(source, "proofs/e/a.jpg", content_type="image/jpeg")
    assert r2.client.extra["ContentType"] == "image/jpeg"
    r2.client.head = {"ContentLength": 5, "Metadata": r2.client.extra["Metadata"]}
    assert r2.matches(source, "proofs/e/a.jpg")
    source.write_bytes(b"other")  # same size, different content
    assert not r2.matches(source, "proofs/e/a.jpg")
    source.write_bytes(b"longer photo")
    assert not r2.matches(source, "proofs/e/a.jpg")


@pytest.mark.parametrize("size", [5, PART, PART + 7])
def test_older_objects_match_by_etag(r2, tmp_path, size):
    data = b"x" * size
    source = tmp_path / "a.jpg"
    source.write_bytes(data)
    parts = [hashlib.md5(data[i:i + PART]) for i in range(0, size, PART)]
    multipart = hashlib.md5(b"".join(p.digest() for p in parts)).hexdigest() + f"-{len(parts)}"
    for etag in (hashlib.md5(data).hexdigest(), multipart):
        r2.client.head = {"ContentLength": size, "ETag": f'"{etag}"'}
        assert r2.matches(source, "proofs/e/a.jpg")
    r2.client.head = {"ContentLength": size, "ETag": '"0000"'}
    assert not r2.matches(source, "proofs/e/a.jpg")


def test_provider_errors_are_not_mistaken_for_missing(r2, tmp_path):
    source = tmp_path / "a.jpg"
    source.write_bytes(b"photo")

    def fail(**_):
        raise ConnectionError

    r2.client.head_object = fail
    with pytest.raises(ConnectionError):
        r2.matches(source, "proofs/e/a.jpg")
