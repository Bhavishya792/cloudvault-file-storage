import pytest
from app import create_app
from models import db


@pytest.fixture
def app():
    test_config = {
        "TESTING": True,
        "SQLALCHEMY_DATABASE_URI": "sqlite:///:memory:",
        "SECRET_KEY": "test-secret-key-cloudvault",
        "WTF_CSRF_ENABLED": False,
        "SERVER_NAME": "localhost",
    }
    app_instance = create_app(test_config)

    with app_instance.app_context():
        db.create_all()
        yield app_instance
        db.session.remove()
        db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()


class AuthActions:
    def __init__(self, client):
        self._client = client

    def register(self, username="testuser", email="test@example.com", password="password123"):
        return self._client.post(
            "/register",
            data={
                "username": username,
                "email": email,
                "password": password,
            },
            follow_redirects=True,
        )

    def login(self, identifier="testuser", password="password123"):
        return self._client.post(
            "/login",
            data={
                "identifier": identifier,
                "password": password,
            },
            follow_redirects=True,
        )

    def logout(self):
        return self._client.get("/logout", follow_redirects=True)


@pytest.fixture
def auth(client):
    return AuthActions(client)
