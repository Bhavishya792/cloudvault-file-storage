import logging
import os

import boto3
from dotenv import load_dotenv

load_dotenv()

logger = logging.getLogger(__name__)


class S3Error(Exception):
    pass


class S3ConfigurationError(S3Error):
    pass


class S3UploadError(S3Error):
    pass


def get_bucket_name():
    val = os.getenv("AWS_BUCKET_NAME")
    return val.strip() if val and val.strip() else None


def get_s3_client():
    region = (os.getenv("AWS_REGION") or "us-east-1").strip()
    access_key = os.getenv("AWS_ACCESS_KEY_ID")
    secret_key = os.getenv("AWS_SECRET_ACCESS_KEY")
    session_token = os.getenv("AWS_SESSION_TOKEN")

    access_key = access_key.strip() if access_key else None
    secret_key = secret_key.strip() if secret_key else None
    session_token = session_token.strip() if session_token else None

    client_kwargs = {"region_name": region}
    if access_key and secret_key:
        client_kwargs["aws_access_key_id"] = access_key
        client_kwargs["aws_secret_access_key"] = secret_key
        if session_token:
            client_kwargs["aws_session_token"] = session_token

    return boto3.client("s3", **client_kwargs)


def is_s3_configured():
    return bool(get_bucket_name())


def upload_file_to_s3(file_obj, s3_key, content_type=None):
    bucket = get_bucket_name()
    if not bucket:
        raise S3ConfigurationError("AWS_BUCKET_NAME environment variable is not configured.")

    if hasattr(file_obj, "seek"):
        try:
            file_obj.seek(0)
        except Exception:
            pass

    extra_args = {}
    if content_type:
        extra_args["ContentType"] = content_type

    try:
        client = get_s3_client()
        if extra_args:
            client.upload_fileobj(file_obj, bucket, s3_key, ExtraArgs=extra_args)
        else:
            client.upload_fileobj(file_obj, bucket, s3_key)
        return True
    except S3ConfigurationError:
        raise
    except Exception as e:
        logger.error("S3 upload error for key '%s' in bucket '%s': %s", s3_key, bucket, e)
        raise S3UploadError(f"AWS S3 upload failed: {e}") from e


def generate_download_url(s3_key, original_filename=None, expires_in=3600):
    bucket = get_bucket_name()
    if not bucket:
        logger.warning("Cannot generate download URL: AWS_BUCKET_NAME is not set.")
        return None

    try:
        expires_in = int(expires_in)
        if expires_in <= 0:
            expires_in = 3600
    except (ValueError, TypeError):
        expires_in = 3600

    try:
        client = get_s3_client()
        params = {
            "Bucket": bucket,
            "Key": s3_key,
        }
        if original_filename:
            safe_filename = str(original_filename).replace('"', '\\"')
            params["ResponseContentDisposition"] = f'attachment; filename="{safe_filename}"'

        return client.generate_presigned_url(
            "get_object",
            Params=params,
            ExpiresIn=expires_in,
        )
    except Exception as e:
        logger.error("Failed to generate presigned URL for '%s': %s", s3_key, e)
        return None


def delete_file_from_s3(s3_key):
    bucket = get_bucket_name()
    if not bucket:
        logger.warning("Cannot delete S3 object: AWS_BUCKET_NAME is not set.")
        return False

    try:
        client = get_s3_client()
        client.delete_object(Bucket=bucket, Key=s3_key)
        return True
    except Exception as e:
        logger.error("Failed to delete '%s' from bucket '%s': %s", s3_key, bucket, e)
        return False


class _LazyS3Client:
    def __getattr__(self, name):
        return getattr(get_s3_client(), name)


s3 = _LazyS3Client()


def __getattr__(name):
    if name == "BUCKET_NAME":
        return get_bucket_name()
    raise AttributeError(f"module '{__name__}' has no attribute '{name}'")
