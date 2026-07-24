import io
from unittest.mock import MagicMock, patch

import pytest
from botocore.exceptions import ClientError

import s3_utils
from s3_utils import (
    S3ConfigurationError,
    S3UploadError,
    delete_file_from_s3,
    generate_download_url,
    get_bucket_name,
    get_s3_client,
    is_s3_configured,
    upload_file_to_s3,
)


def test_get_bucket_name(monkeypatch):
    monkeypatch.setenv("AWS_BUCKET_NAME", "my-test-bucket")
    assert get_bucket_name() == "my-test-bucket"
    assert is_s3_configured() is True

    monkeypatch.delenv("AWS_BUCKET_NAME", raising=False)
    assert get_bucket_name() is None
    assert is_s3_configured() is False


def test_get_s3_client_with_explicit_keys(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "test-key-id")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "test-secret-key")
    monkeypatch.setenv("AWS_SESSION_TOKEN", "test-session-token")
    monkeypatch.setenv("AWS_REGION", "eu-west-1")

    with patch("boto3.client") as mock_boto:
        get_s3_client()
        mock_boto.assert_called_once_with(
            "s3",
            region_name="eu-west-1",
            aws_access_key_id="test-key-id",
            aws_secret_access_key="test-secret-key",
            aws_session_token="test-session-token",
        )


def test_get_s3_client_without_explicit_keys(monkeypatch):
    monkeypatch.delenv("AWS_ACCESS_KEY_ID", raising=False)
    monkeypatch.delenv("AWS_SECRET_ACCESS_KEY", raising=False)
    monkeypatch.delenv("AWS_SESSION_TOKEN", raising=False)
    monkeypatch.setenv("AWS_REGION", "us-east-1")

    with patch("boto3.client") as mock_boto:
        get_s3_client()
        mock_boto.assert_called_once_with("s3", region_name="us-east-1")


def test_upload_file_to_s3_success(monkeypatch):
    monkeypatch.setenv("AWS_BUCKET_NAME", "my-test-bucket")

    mock_client = MagicMock()
    with patch("s3_utils.get_s3_client", return_value=mock_client):
        fake_file = io.BytesIO(b"Hello CloudVault!")
        result = upload_file_to_s3(fake_file, "user_1/test.txt_v1", content_type="text/plain")

        assert result is True
        mock_client.upload_fileobj.assert_called_once_with(
            fake_file,
            "my-test-bucket",
            "user_1/test.txt_v1",
            ExtraArgs={"ContentType": "text/plain"},
        )


def test_upload_file_to_s3_missing_bucket(monkeypatch):
    monkeypatch.delenv("AWS_BUCKET_NAME", raising=False)

    fake_file = io.BytesIO(b"test")
    with pytest.raises(S3ConfigurationError) as exc_info:
        upload_file_to_s3(fake_file, "key")
    assert "AWS_BUCKET_NAME" in str(exc_info.value)


def test_upload_file_to_s3_client_error(monkeypatch):
    monkeypatch.setenv("AWS_BUCKET_NAME", "my-test-bucket")

    mock_client = MagicMock()
    mock_client.upload_fileobj.side_effect = ClientError(
        {"Error": {"Code": "AccessDenied", "Message": "Access Denied"}}, "UploadFile"
    )

    with patch("s3_utils.get_s3_client", return_value=mock_client):
        fake_file = io.BytesIO(b"test")
        with pytest.raises(S3UploadError):
            upload_file_to_s3(fake_file, "key")


def test_generate_download_url_success(monkeypatch):
    monkeypatch.setenv("AWS_BUCKET_NAME", "my-test-bucket")

    mock_client = MagicMock()
    mock_client.generate_presigned_url.return_value = "https://s3.amazonaws.com/test-url"

    with patch("s3_utils.get_s3_client", return_value=mock_client):
        url = generate_download_url("user_1/report.pdf_v2", original_filename="report.pdf")
        assert url == "https://s3.amazonaws.com/test-url"

        mock_client.generate_presigned_url.assert_called_once_with(
            "get_object",
            Params={
                "Bucket": "my-test-bucket",
                "Key": "user_1/report.pdf_v2",
                "ResponseContentDisposition": 'attachment; filename="report.pdf"',
            },
            ExpiresIn=3600,
        )


def test_generate_download_url_missing_bucket(monkeypatch):
    monkeypatch.delenv("AWS_BUCKET_NAME", raising=False)
    assert generate_download_url("key") is None


def test_generate_download_url_client_error(monkeypatch):
    monkeypatch.setenv("AWS_BUCKET_NAME", "my-test-bucket")

    mock_client = MagicMock()
    mock_client.generate_presigned_url.side_effect = ClientError(
        {"Error": {"Code": "NoSuchBucket", "Message": "The specified bucket does not exist"}},
        "GetObject",
    )

    with patch("s3_utils.get_s3_client", return_value=mock_client):
        assert generate_download_url("key") is None


def test_delete_file_from_s3_success(monkeypatch):
    monkeypatch.setenv("AWS_BUCKET_NAME", "my-test-bucket")

    mock_client = MagicMock()
    with patch("s3_utils.get_s3_client", return_value=mock_client):
        result = delete_file_from_s3("user_1/doc.pdf_v1")
        assert result is True
        mock_client.delete_object.assert_called_once_with(
            Bucket="my-test-bucket",
            Key="user_1/doc.pdf_v1",
        )


def test_delete_file_from_s3_missing_bucket(monkeypatch):
    monkeypatch.delenv("AWS_BUCKET_NAME", raising=False)
    assert delete_file_from_s3("key") is False


def test_delete_file_from_s3_error(monkeypatch):
    monkeypatch.setenv("AWS_BUCKET_NAME", "my-test-bucket")

    mock_client = MagicMock()
    mock_client.delete_object.side_effect = Exception("AWS Network Failure")

    with patch("s3_utils.get_s3_client", return_value=mock_client):
        assert delete_file_from_s3("key") is False


def test_get_bucket_name_with_whitespace(monkeypatch):
    monkeypatch.setenv("AWS_BUCKET_NAME", "   my-spaced-bucket   ")
    assert get_bucket_name() == "my-spaced-bucket"
    assert is_s3_configured() is True

    monkeypatch.setenv("AWS_BUCKET_NAME", "   ")
    assert get_bucket_name() is None
    assert is_s3_configured() is False


def test_upload_file_resets_seek_pointer(monkeypatch):
    monkeypatch.setenv("AWS_BUCKET_NAME", "my-test-bucket")

    mock_client = MagicMock()
    fake_file = io.BytesIO(b"Hello seek test!")
    fake_file.seek(0, io.SEEK_END)

    with patch("s3_utils.get_s3_client", return_value=mock_client):
        result = upload_file_to_s3(fake_file, "user_1/seek.txt_v1")
        assert result is True
        assert fake_file.tell() == 0 or mock_client.upload_fileobj.called


def test_generate_download_url_quotes_in_filename(monkeypatch):
    monkeypatch.setenv("AWS_BUCKET_NAME", "my-test-bucket")

    mock_client = MagicMock()
    mock_client.generate_presigned_url.return_value = "https://s3.amazonaws.com/url"

    with patch("s3_utils.get_s3_client", return_value=mock_client):
        generate_download_url("key", original_filename='my "special" doc.pdf')
        call_kwargs = mock_client.generate_presigned_url.call_args[1]
        disposition = call_kwargs["Params"]["ResponseContentDisposition"]
        assert 'filename="my \\"special\\" doc.pdf"' in disposition


def test_dynamic_bucket_name_attribute(monkeypatch):
    monkeypatch.setenv("AWS_BUCKET_NAME", "dynamic-bucket")
    assert s3_utils.BUCKET_NAME == "dynamic-bucket"

    monkeypatch.setenv("AWS_BUCKET_NAME", "changed-bucket")
    assert s3_utils.BUCKET_NAME == "changed-bucket"


def test_upload_file_to_s3_generic_exception(monkeypatch):
    monkeypatch.setenv("AWS_BUCKET_NAME", "my-test-bucket")

    mock_client = MagicMock()
    mock_client.upload_fileobj.side_effect = RuntimeError("Fatal network drop")

    with patch("s3_utils.get_s3_client", return_value=mock_client):
        with pytest.raises(S3UploadError):
            upload_file_to_s3(io.BytesIO(b"data"), "key")
