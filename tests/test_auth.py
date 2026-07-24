from models import User


def test_home_page(client):
    response = client.get("/")
    assert response.status_code == 200
    assert b"CloudVault" in response.data
    assert b"AWS S3" in response.data
    assert b"Login" in response.data


def test_register_success(client, app):
    response = client.post(
        "/register",
        data={
            "username": "alice",
            "email": "alice@example.com",
            "password": "secretpassword",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Account created successfully" in response.data

    with app.app_context():
        user = User.query.filter_by(username="alice").first()
        assert user is not None
        assert user.email == "alice@example.com"
        assert user.password_hash != "secretpassword"
        assert len(user.activities) >= 1
        assert "Account created" in user.activities[0].action


def test_register_validation_missing_fields(client):
    response = client.post(
        "/register",
        data={"username": "", "email": "test@example.com", "password": "pass"},
        follow_redirects=True,
    )
    assert b"All fields are required" in response.data


def test_register_validation_short_username(client):
    response = client.post(
        "/register",
        data={"username": "ab", "email": "ab@example.com", "password": "pass12345"},
        follow_redirects=True,
    )
    assert b"Username must be between 3 and 50 characters" in response.data


def test_register_validation_invalid_email(client):
    response = client.post(
        "/register",
        data={"username": "validuser", "email": "invalidemail", "password": "pass12345"},
        follow_redirects=True,
    )
    assert b"Please enter a valid email address" in response.data


def test_register_validation_short_password(client):
    response = client.post(
        "/register",
        data={"username": "validuser", "email": "user@example.com", "password": "123"},
        follow_redirects=True,
    )
    assert b"Password must be at least 6 characters long" in response.data


def test_register_duplicate_username(auth):
    auth.register(username="duplicateuser", email="user1@example.com")
    response = auth.register(username="duplicateuser", email="user2@example.com")
    assert b"Username already exists" in response.data


def test_register_duplicate_email(auth):
    auth.register(username="user1", email="same@example.com")
    response = auth.register(username="user2", email="same@example.com")
    assert b"Email already exists" in response.data


def test_login_success_with_username(auth):
    auth.register(username="loginuser", email="loginuser@example.com", password="mypassword")
    response = auth.login(identifier="loginuser", password="mypassword")
    assert response.status_code == 200
    assert b"Welcome back, loginuser!" in response.data
    assert b"Logout" in response.data


def test_login_success_with_email(auth):
    auth.register(username="emailuser", email="User@Example.COM", password="mypassword")
    response = auth.login(identifier="user@example.com", password="mypassword")
    assert response.status_code == 200
    assert b"Welcome back, emailuser!" in response.data


def test_login_invalid_credentials(auth):
    auth.register(username="validuser", email="valid@example.com", password="correctpassword")
    response = auth.login(identifier="validuser", password="wrongpassword")
    assert b"Invalid credentials" in response.data


def test_login_nonexistent_user(auth):
    response = auth.login(identifier="ghostuser", password="somepassword")
    assert b"Invalid credentials" in response.data


def test_logout(auth):
    auth.register(username="logoutuser", email="logout@example.com", password="password123")
    auth.login(identifier="logoutuser", password="password123")
    response = auth.logout()
    assert b"You have been logged out" in response.data
    assert b"Sign in to your CloudVault storage" in response.data


def test_login_required_protection(client):
    protected_urls = [
        "/dashboard",
        "/versions/test.txt",
        "/download/1",
        "/share/1",
        "/delete/1",
    ]
    for url in protected_urls:
        response = client.get(url, follow_redirects=False)
        assert response.status_code == 302
        assert "/login" in response.headers["Location"]


def test_create_app_initializes_tables_without_manual_create_all(tmp_path):
    from app import create_app

    temp_db = tmp_path / "auto_init.db"
    isolated_app = create_app({
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": f"sqlite:///{temp_db}",
        "SECRET_KEY": "temp-key",
    })

    client = isolated_app.test_client()
    response = client.post(
        "/register",
        data={
            "username": "freshuser",
            "email": "fresh@example.com",
            "password": "password123",
        },
        follow_redirects=True,
    )
    assert response.status_code == 200
    assert b"Account created successfully" in response.data
