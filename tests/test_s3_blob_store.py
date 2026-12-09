import io

import pytest
from botocore.exceptions import ClientError

from t3.checkpointing.domain.checkpoint import BlobNotFound
from t3.checkpointing.infrastructure.s3_blob_store import BlobStoreError, S3BlobStore


def client_error(code, operation):
    return ClientError({"Error": {"Code": code}}, operation)


class Body:
    def __init__(self, data):
        self.stream = io.BytesIO(data)

    def iter_chunks(self, size):
        while chunk := self.stream.read(size):
            yield chunk


class FakeS3:
    def __init__(self):
        self.buckets = {}

    def create_bucket(self, Bucket):
        if Bucket in self.buckets:
            raise client_error("BucketAlreadyOwnedByYou", "CreateBucket")
        self.buckets[Bucket] = {}

    def put_object(self, Bucket, Key, Body):
        if Bucket not in self.buckets:
            raise client_error("NoSuchBucket", "PutObject")
        self.buckets[Bucket][Key] = Body.read()

    def get_object(self, Bucket, Key):
        if Key not in self.buckets.get(Bucket, {}):
            raise client_error("NoSuchKey", "GetObject")
        return {"Body": Body(self.buckets[Bucket][Key])}


def test_upload_creates_bucket_then_round_trips(tmp_path):
    s3 = FakeS3()
    source = tmp_path / "n1-slot0.bin"
    source.write_bytes(b"kv" * 3_000_000)

    store = S3BlobStore("http://unused", "kv-cache", client=s3)
    assert store.upload("n1-slot0.bin", source) == 6_000_000

    target = tmp_path / "restored.bin"
    store.download("n1-slot0.bin", target)
    assert target.read_bytes() == source.read_bytes()
    assert list(s3.buckets) == ["kv-cache"]
    assert not (tmp_path / "restored.bin.part").exists()


def test_missing_blob_or_bucket_is_not_found(tmp_path):
    store = S3BlobStore("http://unused", "kv-cache", client=FakeS3())

    with pytest.raises(BlobNotFound):
        store.download("n1-slot0.bin", tmp_path / "out.bin")


def test_other_errors_become_blob_store_errors(tmp_path):
    s3 = FakeS3()

    def denied(**kwargs):
        raise client_error("AccessDenied", "PutObject")

    s3.put_object = denied
    source = tmp_path / "blob.bin"
    source.write_bytes(b"x")

    with pytest.raises(BlobStoreError):
        S3BlobStore("http://unused", "kv-cache", client=s3).upload("blob.bin", source)
