import logging
import os
from datetime import datetime

from dotenv import load_dotenv
from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    url_for,
)
from flask_login import (
    LoginManager,
    current_user,
    login_required,
    login_user,
    logout_user,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

from models import Activity, File, User, db
from s3_utils import (
    S3ConfigurationError,
    S3UploadError,
    delete_file_from_s3,
    generate_download_url,
    upload_file_to_s3,
)

load_dotenv()

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

login_manager = LoginManager()


@login_manager.user_loader
def load_user(user_id):
    try:
        return db.session.get(User, int(user_id))
    except (ValueError, TypeError):
        return None


def _resolve_database_uri():
    uri = os.getenv("DATABASE_URL", "sqlite:///cloudvault.db")
    # Railway / Render sometimes supply postgres:// which SQLAlchemy 2.x rejects
    if uri.startswith("postgres://"):
        uri = uri.replace("postgres://", "postgresql://", 1)
    return uri


def _format_bytes(size_bytes):
    if size_bytes is None or size_bytes < 0:
        return "0 B"
    if size_bytes < 1024:
        return f"{int(size_bytes)} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    if size_bytes < 1024 * 1024 * 1024:
        return f"{size_bytes / (1024 * 1024):.2f} MB"
    return f"{size_bytes / (1024 * 1024 * 1024):.2f} GB"


def create_app(config_overrides=None):
    app = Flask(__name__)

    app.config["SECRET_KEY"] = os.getenv("SECRET_KEY", "dev-secret-key-change-me")
    app.config["SQLALCHEMY_DATABASE_URI"] = _resolve_database_uri()
    app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
    app.config["TEMPLATES_AUTO_RELOAD"] = True
    app.config["MAX_CONTENT_LENGTH"] = 100 * 1024 * 1024  # 100 MB

    if config_overrides:
        app.config.update(config_overrides)

    db.init_app(app)
    login_manager.init_app(app)
    login_manager.login_view = "login"
    login_manager.login_message = "Please log in to access this page."
    login_manager.login_message_category = "error"

    with app.app_context():
        db.create_all()

    @app.template_filter("format_size")
    def format_size_filter(size_bytes):
        return _format_bytes(size_bytes)

    @app.errorhandler(413)
    def file_too_large(error):
        flash("File exceeds maximum allowed upload size (100MB).", "error")
        return redirect(url_for("dashboard"))

    @app.route("/")
    def home():
        return render_template("home.html")

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))

        if request.method == "POST":
            username = request.form.get("username", "").strip()
            email = request.form.get("email", "").strip().lower()
            password = request.form.get("password", "")

            if not username or not email or not password:
                flash("All fields are required.", "error")
                return redirect(url_for("register"))

            if len(username) < 3 or len(username) > 50:
                flash("Username must be between 3 and 50 characters.", "error")
                return redirect(url_for("register"))

            if "@" not in email or "." not in email:
                flash("Please enter a valid email address.", "error")
                return redirect(url_for("register"))

            if len(password) < 6:
                flash("Password must be at least 6 characters long.", "error")
                return redirect(url_for("register"))

            if User.query.filter_by(username=username).first():
                flash("Username already exists.", "error")
                return redirect(url_for("register"))

            if User.query.filter_by(email=email).first():
                flash("Email already exists.", "error")
                return redirect(url_for("register"))

            new_user = User(
                username=username,
                email=email,
                password_hash=generate_password_hash(password),
            )
            db.session.add(new_user)
            db.session.commit()

            db.session.add(Activity(action="Account created", user_id=new_user.id))
            db.session.commit()

            flash("Account created successfully. Please log in.", "success")
            return redirect(url_for("login"))

        return render_template("register.html")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if current_user.is_authenticated:
            return redirect(url_for("dashboard"))

        if request.method == "POST":
            identifier = request.form.get("identifier", "").strip()
            password = request.form.get("password", "")

            if not identifier or not password:
                flash("Please provide both username/email and password.", "error")
                return redirect(url_for("login"))

            user = User.query.filter(
                (User.username == identifier) | (User.email == identifier.lower())
            ).first()

            if not user or not check_password_hash(user.password_hash, password):
                flash("Invalid credentials. Please verify your details and try again.", "error")
                return redirect(url_for("login"))

            login_user(user)
            flash(f"Welcome back, {user.username}!", "success")
            return redirect(url_for("dashboard"))

        return render_template("login.html")

    @app.route("/dashboard")
    @login_required
    def dashboard():
        search = request.args.get("search", "").strip()
        all_user_files = File.query.filter_by(user_id=current_user.id).all()

        total_files = len({f.filename for f in all_user_files})
        total_versions = len(all_user_files)
        total_bytes = sum(f.file_size or 0 for f in all_user_files)
        storage_used = round(total_bytes / (1024 * 1024), 2)
        storage_display = _format_bytes(total_bytes)

        latest_file_record = (
            File.query.filter_by(user_id=current_user.id)
            .order_by(File.uploaded_at.desc(), File.id.desc())
            .first()
        )
        if latest_file_record:
            name = latest_file_record.filename
            latest_file = name[:20] + "..." if len(name) > 20 else name
        else:
            latest_file = "None"

        version_counts = {}
        latest_revisions = {}
        for f in all_user_files:
            version_counts[f.filename] = version_counts.get(f.filename, 0) + 1
            if search and search.lower() not in f.filename.lower():
                continue
            if f.filename not in latest_revisions or f.version > latest_revisions[f.filename].version:
                latest_revisions[f.filename] = f

        files_to_display = sorted(
            latest_revisions.values(),
            key=lambda x: (x.uploaded_at or datetime.min, x.id or 0),
            reverse=True,
        )
        for f in files_to_display:
            f.version_count = version_counts.get(f.filename, 1)

        activities = (
            Activity.query.filter_by(user_id=current_user.id)
            .order_by(Activity.created_at.desc(), Activity.id.desc())
            .limit(8)
            .all()
        )

        return render_template(
            "dashboard.html",
            user=current_user,
            files=files_to_display,
            activities=activities,
            total_files=total_files,
            total_versions=total_versions,
            storage_used=storage_used,
            storage_display=storage_display,
            latest_file=latest_file,
            search=search,
        )

    @app.route("/upload", methods=["POST"])
    @login_required
    def upload():
        file = request.files.get("file")
        if not file or not file.filename or file.filename.strip() == "":
            flash("No file selected.", "error")
            return redirect(url_for("dashboard"))

        filename = secure_filename(file.filename.strip())
        if not filename:
            flash("Invalid filename. Please ensure the file has a valid name and extension.", "error")
            return redirect(url_for("dashboard"))

        file.seek(0, os.SEEK_END)
        size = file.tell()
        file.seek(0)

        highest = (
            File.query.filter_by(filename=filename, user_id=current_user.id)
            .order_by(File.version.desc())
            .first()
        )
        version = (highest.version + 1) if highest else 1

        s3_key = f"user_{current_user.id}/{filename}_v{version}"
        content_type = file.content_type or "application/octet-stream"

        try:
            upload_file_to_s3(file, s3_key, content_type=content_type)
        except S3ConfigurationError as e:
            logger.warning("Upload aborted: %s", e)
            flash("Cloud storage is not configured. Please check AWS settings.", "error")
            return redirect(url_for("dashboard"))
        except S3UploadError as e:
            logger.error("Upload failed: %s", e)
            flash("Failed to upload file to Amazon S3. Please try again.", "error")
            return redirect(url_for("dashboard"))
        except Exception as e:
            logger.error("Unexpected error during S3 upload: %s", e)
            flash("An unexpected error occurred during upload. Please try again.", "error")
            return redirect(url_for("dashboard"))

        try:
            db.session.add(
                File(
                    filename=filename,
                    s3_key=s3_key,
                    version=version,
                    user_id=current_user.id,
                    file_size=size,
                    file_type=content_type,
                )
            )
            db.session.add(
                Activity(
                    action=f"Uploaded {filename} (v{version})",
                    user_id=current_user.id,
                )
            )
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.error("Failed to commit upload metadata: %s", e)
            delete_file_from_s3(s3_key)
            flash("Failed to save file metadata. Upload was rolled back.", "error")
            return redirect(url_for("dashboard"))

        flash(f"File '{filename}' (v{version}) uploaded successfully.", "success")
        return redirect(url_for("dashboard"))

    @app.route("/download/<int:file_id>")
    @login_required
    def download_file(file_id):
        file = db.session.get(File, file_id)
        if not file:
            abort(404)

        if file.user_id != current_user.id:
            flash("Access denied.", "error")
            return redirect(url_for("dashboard"))

        url = generate_download_url(file.s3_key, original_filename=file.filename)
        if not url:
            flash("Unable to generate download link. Please verify AWS configuration.", "error")
            return redirect(url_for("dashboard"))

        db.session.add(
            Activity(
                action=f"Downloaded {file.filename} (v{file.version})",
                user_id=current_user.id,
            )
        )
        db.session.commit()

        return redirect(url)

    @app.route("/share/<int:file_id>")
    @login_required
    def share_file(file_id):
        file = db.session.get(File, file_id)
        if not file:
            abort(404)

        if file.user_id != current_user.id:
            flash("Access denied.", "error")
            return redirect(url_for("dashboard"))

        share_url = generate_download_url(
            file.s3_key, original_filename=file.filename, expires_in=3600
        )
        if not share_url:
            flash("Unable to generate share link. Please verify AWS configuration.", "error")
            return redirect(url_for("dashboard"))

        db.session.add(
            Activity(
                action=f"Generated share link for {file.filename} (v{file.version})",
                user_id=current_user.id,
            )
        )
        db.session.commit()

        return render_template("share.html", share_url=share_url, file=file)

    @app.route("/delete/<int:file_id>", methods=["GET", "POST"])
    @login_required
    def delete_file(file_id):
        file = db.session.get(File, file_id)
        if not file:
            abort(404)

        if file.user_id != current_user.id:
            flash("Access denied.", "error")
            return redirect(url_for("dashboard"))

        filename = file.filename
        version = file.version
        s3_key = file.s3_key

        remaining_versions = File.query.filter_by(
            filename=filename, user_id=current_user.id
        ).count()
        is_from_versions = request.args.get("next") == "versions" or "versions" in (
            request.referrer or ""
        )
        redirect_target = (
            url_for("versions", filename=filename)
            if is_from_versions and remaining_versions > 1
            else url_for("dashboard")
        )

        if not delete_file_from_s3(s3_key):
            logger.error("Failed to delete '%s' from S3.", s3_key)
            flash(
                f"Failed to delete '{filename}' (v{version}) from cloud storage. Please check AWS configuration.",
                "error",
            )
            return redirect(
                url_for("versions", filename=filename)
                if is_from_versions and remaining_versions > 0
                else url_for("dashboard")
            )

        try:
            db.session.delete(file)
            db.session.add(
                Activity(
                    action=f"Deleted {filename} (v{version})",
                    user_id=current_user.id,
                )
            )
            db.session.commit()
        except Exception as e:
            db.session.rollback()
            logger.error("Failed to commit file deletion: %s", e)
            flash(f"Failed to remove database records for '{filename}'.", "error")
            return redirect(redirect_target)

        flash(f"File '{filename}' (v{version}) deleted successfully.", "success")
        return redirect(redirect_target)

    @app.route("/versions/<string:filename>")
    @login_required
    def versions(filename):
        versions_list = (
            File.query.filter_by(filename=filename, user_id=current_user.id)
            .order_by(File.version.desc())
            .all()
        )

        if not versions_list:
            flash(f"No versions found for file '{filename}'.", "error")
            return redirect(url_for("dashboard"))

        return render_template(
            "versions.html",
            filename=filename,
            versions=versions_list,
        )

    @app.route("/logout")
    @login_required
    def logout():
        logout_user()
        flash("You have been logged out.", "info")
        return redirect(url_for("login"))

    return app


app = create_app()


if __name__ == "__main__":
    with app.app_context():
        db.create_all()

    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port)
