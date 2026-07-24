import io
from unittest.mock import patch

from models import Activity, File, User, db


def upload_test_file(client, filename="test.txt", content=b"CloudVault file content"):
    data = {
        "file": (io.BytesIO(content), filename),
    }
    return client.post(
        "/upload",
        data=data,
        content_type="multipart/form-data",
        follow_redirects=True,
    )


def test_upload_file_success(auth, client, app):
    auth.register(username="uploader", email="uploader@example.com")
    auth.login(identifier="uploader")

    with patch("app.upload_file_to_s3", return_value=True) as mock_s3_upload:
        response = upload_test_file(client, filename="document.pdf", content=b"%PDF-sample")
        assert response.status_code == 200
        assert b"uploaded successfully" in response.data

        mock_s3_upload.assert_called_once()
        args, _ = mock_s3_upload.call_args
        assert "document.pdf_v1" in args[1]

    with app.app_context():
        user = User.query.filter_by(username="uploader").first()
        files = File.query.filter_by(user_id=user.id).all()
        assert len(files) == 1
        f = files[0]
        assert f.filename == "document.pdf"
        assert f.version == 1
        assert f.file_size == len(b"%PDF-sample")
        assert f.s3_key == f"user_{user.id}/document.pdf_v1"

        activities = Activity.query.filter_by(user_id=user.id).all()
        actions = [a.action for a in activities]
        assert any("Uploaded document.pdf (v1)" in act for act in actions)


def test_upload_file_versioning_monotonic(auth, client, app):
    auth.register(username="versioner", email="versioner@example.com")
    auth.login(identifier="versioner")

    with patch("app.upload_file_to_s3", return_value=True):
        upload_test_file(client, filename="report.txt", content=b"revision 1")
        upload_test_file(client, filename="report.txt", content=b"revision 2")
        upload_test_file(client, filename="report.txt", content=b"revision 3")

    with app.app_context():
        user = User.query.filter_by(username="versioner").first()
        revisions = (
            File.query.filter_by(filename="report.txt", user_id=user.id)
            .order_by(File.version.asc())
            .all()
        )
        assert len(revisions) == 3
        assert [r.version for r in revisions] == [1, 2, 3]
        assert revisions[0].s3_key == f"user_{user.id}/report.txt_v1"
        assert revisions[1].s3_key == f"user_{user.id}/report.txt_v2"
        assert revisions[2].s3_key == f"user_{user.id}/report.txt_v3"


def test_upload_versioning_after_deletion(auth, client, app):
    auth.register(username="deleter_user", email="deleter@example.com")
    auth.login(identifier="deleter_user")

    with patch("app.upload_file_to_s3", return_value=True), patch("app.delete_file_from_s3", return_value=True):
        upload_test_file(client, filename="notes.txt", content=b"version 1")
        upload_test_file(client, filename="notes.txt", content=b"version 2")

        with app.app_context():
            user = User.query.filter_by(username="deleter_user").first()
            v1_file = File.query.filter_by(filename="notes.txt", version=1, user_id=user.id).first()
            v1_id = v1_file.id

        client.get(f"/delete/{v1_id}", follow_redirects=True)
        upload_test_file(client, filename="notes.txt", content=b"version 3")

        with app.app_context():
            revisions = (
                File.query.filter_by(filename="notes.txt", user_id=user.id)
                .order_by(File.version.asc())
                .all()
            )
            assert len(revisions) == 2
            assert [r.version for r in revisions] == [2, 3]


def test_upload_no_file_selected(auth, client):
    auth.register(username="empty_uploader", email="empty@example.com")
    auth.login(identifier="empty_uploader")

    response = client.post("/upload", data={}, follow_redirects=True)
    assert b"No file selected" in response.data


def test_upload_invalid_filename(auth, client):
    auth.register(username="bad_filename_user", email="badname@example.com")
    auth.login(identifier="bad_filename_user")

    data = {"file": (io.BytesIO(b"content"), "///")}
    response = client.post("/upload", data=data, content_type="multipart/form-data", follow_redirects=True)
    assert b"Invalid filename" in response.data


def test_upload_s3_error_does_not_save_metadata(auth, client, app):
    from s3_utils import S3UploadError

    auth.register(username="fail_uploader", email="fail@example.com")
    auth.login(identifier="fail_uploader")

    with patch("app.upload_file_to_s3", side_effect=S3UploadError("S3 Error")):
        response = upload_test_file(client, filename="failed.txt", content=b"should not save")
        assert b"Failed to upload file to Amazon S3" in response.data

    with app.app_context():
        user = User.query.filter_by(username="fail_uploader").first()
        assert len(File.query.filter_by(user_id=user.id).all()) == 0
        activities = Activity.query.filter_by(user_id=user.id).all()
        assert not any("failed.txt" in a.action for a in activities)


def test_download_file_success(auth, client, app):
    auth.register(username="downloader", email="down@example.com")
    auth.login(identifier="downloader")

    with patch("app.upload_file_to_s3", return_value=True):
        upload_test_file(client, filename="download_me.png", content=b"pngdata")

    with app.app_context():
        user = User.query.filter_by(username="downloader").first()
        file_rec = File.query.filter_by(user_id=user.id, filename="download_me.png").first()
        file_id = file_rec.id

    with patch("app.generate_download_url", return_value="https://s3.amazonaws.com/presigned-download-url") as mock_url:
        response = client.get(f"/download/{file_id}")
        assert response.status_code == 302
        assert response.headers["Location"] == "https://s3.amazonaws.com/presigned-download-url"
        mock_url.assert_called_once_with(file_rec.s3_key, original_filename="download_me.png")

    with app.app_context():
        download_activity = Activity.query.filter(
            Activity.user_id == user.id,
            Activity.action.contains("Downloaded download_me.png"),
        ).first()
        assert download_activity is not None


def test_download_file_unauthorized(auth, client, app):
    auth.register(username="usera", email="usera@example.com")
    auth.login(identifier="usera")
    with patch("app.upload_file_to_s3", return_value=True):
        upload_test_file(client, filename="private_a.txt", content=b"private data")

    with app.app_context():
        user_a = User.query.filter_by(username="usera").first()
        file_a_id = File.query.filter_by(user_id=user_a.id).first().id

    auth.logout()

    auth.register(username="userb", email="userb@example.com")
    auth.login(identifier="userb")

    response = client.get(f"/download/{file_a_id}", follow_redirects=True)
    assert b"Access denied" in response.data


def test_download_file_s3_url_failure(auth, client, app):
    auth.register(username="s3failuser", email="s3fail@example.com")
    auth.login(identifier="s3failuser")

    with patch("app.upload_file_to_s3", return_value=True):
        upload_test_file(client, filename="test_fail.txt", content=b"data")

    with app.app_context():
        user = User.query.filter_by(username="s3failuser").first()
        file_id = File.query.filter_by(user_id=user.id).first().id

    with patch("app.generate_download_url", return_value=None):
        response = client.get(f"/download/{file_id}", follow_redirects=True)
        assert b"Unable to generate download link" in response.data


def test_share_file_success(auth, client, app):
    auth.register(username="sharer", email="sharer@example.com")
    auth.login(identifier="sharer")

    with patch("app.upload_file_to_s3", return_value=True):
        upload_test_file(client, filename="shared_file.pdf", content=b"pdf")

    with app.app_context():
        user = User.query.filter_by(username="sharer").first()
        file_id = File.query.filter_by(user_id=user.id).first().id

    with patch("app.generate_download_url", return_value="https://s3.amazonaws.com/share-link"):
        response = client.get(f"/share/{file_id}")
        assert response.status_code == 200
        assert b"https://s3.amazonaws.com/share-link" in response.data
        assert b"shared_file.pdf" in response.data

    with app.app_context():
        share_act = Activity.query.filter(
            Activity.user_id == user.id,
            Activity.action.contains("Generated share link for shared_file.pdf"),
        ).first()
        assert share_act is not None


def test_share_file_unauthorized(auth, client, app):
    auth.register(username="owner_user", email="owner@example.com")
    auth.login(identifier="owner_user")
    with patch("app.upload_file_to_s3", return_value=True):
        upload_test_file(client, filename="owner.txt", content=b"content")

    with app.app_context():
        file_id = File.query.first().id

    auth.logout()

    auth.register(username="intruder", email="intruder@example.com")
    auth.login(identifier="intruder")

    response = client.get(f"/share/{file_id}", follow_redirects=True)
    assert b"Access denied" in response.data


def test_delete_file_success(auth, client, app):
    auth.register(username="file_deleter", email="deleter2@example.com")
    auth.login(identifier="file_deleter")

    with patch("app.upload_file_to_s3", return_value=True):
        upload_test_file(client, filename="to_delete.txt", content=b"bye bye")

    with app.app_context():
        user = User.query.filter_by(username="file_deleter").first()
        file_rec = File.query.filter_by(user_id=user.id).first()
        file_id = file_rec.id
        s3_key = file_rec.s3_key

    with patch("app.delete_file_from_s3", return_value=True) as mock_delete:
        response = client.get(f"/delete/{file_id}", follow_redirects=True)
        assert response.status_code == 200
        assert b"deleted successfully" in response.data
        mock_delete.assert_called_once_with(s3_key)

    with app.app_context():
        assert db.session.get(File, file_id) is None
        del_act = Activity.query.filter(
            Activity.user_id == user.id,
            Activity.action.contains("Deleted to_delete.txt"),
        ).first()
        assert del_act is not None


def test_delete_file_unauthorized(auth, client, app):
    auth.register(username="user1_del", email="u1del@example.com")
    auth.login(identifier="user1_del")
    with patch("app.upload_file_to_s3", return_value=True):
        upload_test_file(client, filename="u1_file.txt", content=b"content")

    with app.app_context():
        file_id = File.query.first().id

    auth.logout()

    auth.register(username="user2_del", email="u2del@example.com")
    auth.login(identifier="user2_del")

    response = client.get(f"/delete/{file_id}", follow_redirects=True)
    assert b"Access denied" in response.data

    with app.app_context():
        assert db.session.get(File, file_id) is not None


def test_versions_route_success(auth, client):
    auth.register(username="history_user", email="hist@example.com")
    auth.login(identifier="history_user")

    with patch("app.upload_file_to_s3", return_value=True):
        upload_test_file(client, filename="design.fig", content=b"v1")
        upload_test_file(client, filename="design.fig", content=b"v2")

    response = client.get("/versions/design.fig")
    assert response.status_code == 200
    assert b"Revisions for: <strong>design.fig</strong>" in response.data
    assert b"Version 1" in response.data
    assert b"Version 2" in response.data
    assert b"Current / Latest" in response.data


def test_versions_route_nonexistent_file(auth, client):
    auth.register(username="nonexistent_user", email="none@example.com")
    auth.login(identifier="nonexistent_user")

    response = client.get("/versions/missing_file.zip", follow_redirects=True)
    assert b"missing_file.zip" in response.data
    assert b"No versions found for file" in response.data


def test_dashboard_search_and_metrics(auth, client):
    auth.register(username="stats_user", email="stats@example.com")
    auth.login(identifier="stats_user")

    with patch("app.upload_file_to_s3", return_value=True):
        upload_test_file(client, filename="presentation.pptx", content=b"p" * 1024 * 1024)
        upload_test_file(client, filename="presentation.pptx", content=b"p" * 1024 * 1024)
        upload_test_file(client, filename="notes.txt", content=b"notes content")

    response = client.get("/dashboard")
    assert response.status_code == 200
    assert b"presentation.pptx" in response.data
    assert b"notes.txt" in response.data

    search_response = client.get("/dashboard?search=present")
    assert b"presentation.pptx" in search_response.data
    assert b"Filtered by \"present\"" in search_response.data

    files_section = search_response.data.split(b'id="files-section"')[1].split(b"</section>")[0]
    assert b"presentation.pptx" in files_section
    assert b"notes.txt" not in files_section


def test_models_helper_properties(app):
    with app.app_context():
        f1 = File(filename="test.txt", s3_key="k1", file_size=500, user_id=1)
        assert f1.formatted_size == "500 B"
        assert f1.file_extension == "txt"

        f2 = File(filename="archive.tar.gz", s3_key="k2", file_size=2048, user_id=1)
        assert f2.formatted_size == "2.0 KB"
        assert f2.file_extension == "gz"

        f3 = File(filename="movie.mp4", s3_key="k3", file_size=5 * 1024 * 1024, user_id=1)
        assert f3.formatted_size == "5.00 MB"
        assert f3.file_extension == "mp4"

        f4 = File(filename="no_ext", s3_key="k4", file_size=0, user_id=1)
        assert f4.formatted_size == "0 B"
        assert f4.file_extension == ""


def test_delete_file_s3_failure_preserves_metadata_and_alerts(auth, client, app):
    auth.register(username="safe_deleter", email="safedel@example.com")
    auth.login(identifier="safe_deleter")

    with patch("app.upload_file_to_s3", return_value=True):
        upload_test_file(client, filename="critical.docx", content=b"content")

    with app.app_context():
        user = User.query.filter_by(username="safe_deleter").first()
        file_id = File.query.filter_by(user_id=user.id, filename="critical.docx").first().id

    with patch("app.delete_file_from_s3", return_value=False):
        response = client.get(f"/delete/{file_id}", follow_redirects=True)
        assert b"Failed to delete" in response.data
        assert b"deleted successfully" not in response.data

    with app.app_context():
        assert db.session.get(File, file_id) is not None
        del_acts = Activity.query.filter(
            Activity.user_id == user.id,
            Activity.action.contains("Deleted critical.docx"),
        ).all()
        assert len(del_acts) == 0


def test_upload_database_commit_failure_rolls_back_and_cleans_s3(auth, client):
    auth.register(username="rollback_user", email="rollback@example.com")
    auth.login(identifier="rollback_user")

    with patch("app.upload_file_to_s3", return_value=True), \
         patch("app.delete_file_from_s3", return_value=True) as mock_cleanup, \
         patch.object(db.session, "commit", side_effect=Exception("DB Error")):
        response = upload_test_file(client, filename="fail_commit.txt", content=b"data")
        assert b"Failed to save file metadata" in response.data
        mock_cleanup.assert_called_once()


def test_delete_file_redirect_to_versions_via_query_param(auth, client, app):
    auth.register(username="param_user", email="param@example.com")
    auth.login(identifier="param_user")

    with patch("app.upload_file_to_s3", return_value=True):
        upload_test_file(client, filename="multi.txt", content=b"v1")
        upload_test_file(client, filename="multi.txt", content=b"v2")

    with app.app_context():
        user = User.query.filter_by(username="param_user").first()
        v2_id = File.query.filter_by(filename="multi.txt", version=2, user_id=user.id).first().id

    with patch("app.delete_file_from_s3", return_value=True):
        response = client.get(f"/delete/{v2_id}?next=versions", follow_redirects=False)
        assert response.status_code == 302
        assert "/versions/multi.txt" in response.headers["Location"]


def test_file_too_large_413_redirect_handler(app):
    from werkzeug.exceptions import RequestEntityTooLarge

    with app.test_request_context():
        handler = app.error_handler_spec[None][413][RequestEntityTooLarge]
        resp = handler(RequestEntityTooLarge())
        assert resp.status_code == 302
        assert resp.headers["Location"] == "/dashboard"


def test_dashboard_storage_display_small_files(auth, client):
    auth.register(username="small_user", email="small@example.com")
    auth.login(identifier="small_user")

    with patch("app.upload_file_to_s3", return_value=True):
        upload_test_file(client, filename="small.txt", content=b"x" * 500)

    response = client.get("/dashboard")
    assert response.status_code == 200
    assert b"500 B" in response.data
    assert b"0.0 MB" not in response.data


def test_dashboard_search_header_matching_count(auth, client):
    auth.register(username="count_user", email="count@example.com")
    auth.login(identifier="count_user")

    with patch("app.upload_file_to_s3", return_value=True):
        upload_test_file(client, filename="alpha.txt", content=b"a")
        upload_test_file(client, filename="beta.txt", content=b"b")

    response = client.get("/dashboard?search=alpha")
    assert response.status_code == 200
    assert b"Showing 1 of 2 unique files" in response.data
