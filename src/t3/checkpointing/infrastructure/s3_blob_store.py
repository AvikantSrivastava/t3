import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from t3.checkpointing.domain.checkpoint import BlobNotFound, CheckpointError

CHUNK_BYTES = 1 << 20
MISSING_CODES = {"404", "NoSuchKey", "NoSuchBucket", "NotFound"}
BUCKET_EXISTS_CODES = {"BucketAlreadyOwnedByYou", "BucketAlreadyExists"}


class BlobStoreError(CheckpointError):
    pass


def error_code(exc):

    return exc.response.get("Error", {}).get("Code")


def s3_client(endpoint_url):

    return boto3.client(
        "s3",
        endpoint_url=endpoint_url,
        config=Config(
            s3={"addressing_style": "path"},
            request_checksum_calculation="when_required",
            response_checksum_validation="when_required",
            retries={"max_attempts": 3, "mode": "standard"},
        ),
    )


class S3BlobStore:
    def __init__(self, endpoint_url, bucket, client=None):

        self.bucket = bucket
        self.client = client or s3_client(endpoint_url)
        self.bucket_ready = False

    def upload(self, name, path):

        try:
            self._ensure_bucket()

            with path.open("rb") as file:
                self.client.put_object(Bucket=self.bucket, Key=name, Body=file)

            return path.stat().st_size

        except (BotoCoreError, ClientError, OSError) as exc:
            raise BlobStoreError(f"Uploading {name} failed") from exc

    def download(self, name, path):

        partial_path = path.with_name(f"{path.name}.part")

        try:
            response = self.client.get_object(Bucket=self.bucket, Key=name)

            with partial_path.open("wb") as file:
                for chunk in response["Body"].iter_chunks(CHUNK_BYTES):
                    file.write(chunk)

            partial_path.replace(path)

        except ClientError as exc:
            if error_code(exc) in MISSING_CODES:
                raise BlobNotFound(f"No checkpoint {name}") from exc
            raise BlobStoreError(f"Downloading {name} failed") from exc

        except (BotoCoreError, OSError) as exc:
            raise BlobStoreError(f"Downloading {name} failed") from exc

        finally:
            partial_path.unlink(missing_ok=True)

    def _ensure_bucket(self):

        if self.bucket_ready:
            return

        try:
            self.client.create_bucket(Bucket=self.bucket)
        except ClientError as exc:
            if error_code(exc) not in BUCKET_EXISTS_CODES:
                raise

        self.bucket_ready = True
