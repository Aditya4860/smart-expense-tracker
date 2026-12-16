import pytest
from uuid import uuid4
from httpx import AsyncClient, ASGITransport
from unittest.mock import AsyncMock, MagicMock, patch

from main import app
from app.core.dependencies import get_db_session
from app.api.v1.oauth import _make_signed_state, STATE_COOKIE


def _mock_db_override():
    db = AsyncMock()
    db.commit = AsyncMock()
    db.rollback = AsyncMock()
    db.refresh = AsyncMock()
    db.add = MagicMock()

    exec_result = MagicMock()
    scalars_mock = MagicMock()
    scalars_mock.first.return_value = None
    exec_result.scalars.return_value = scalars_mock
    db.execute.return_value = exec_result
    return db


@pytest.mark.asyncio
async def test_google_login_redirect():
    with patch("app.api.v1.oauth.settings.GOOGLE_CLIENT_ID", "mock_id"), \
         patch("app.api.v1.oauth.settings.GOOGLE_CLIENT_SECRET", "mock_secret"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            response = await ac.get("/api/v1/oauth/google/login", follow_redirects=False)

            assert response.status_code == 307
            assert "https://accounts.google.com/o/oauth2/v2/auth" in response.headers["location"]
            assert STATE_COOKIE in response.cookies


@pytest.mark.asyncio
async def test_google_callback_new_user_signup():
    mock_db = _mock_db_override()

    async def refresh_side_effect(obj):
        if getattr(obj, "id", None) is None:
            obj.id = uuid4()

    mock_db.refresh.side_effect = refresh_side_effect
    app.dependency_overrides[get_db_session] = lambda: mock_db

    raw_state, cookie_val = _make_signed_state()

    token_resp = MagicMock(status_code=200)
    token_resp.json.return_value = {"access_token": "google_access_token"}

    userinfo_resp = MagicMock(status_code=200)
    userinfo_resp.json.return_value = {
        "sub": "google_sub_new_123",
        "email": "newgoogle@example.com",
        "name": None,
    }

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = False
    mock_client.post.return_value = token_resp
    mock_client.get.return_value = userinfo_resp

    try:
        with patch("app.api.v1.oauth.httpx.AsyncClient", return_value=mock_client), \
             patch("app.api.v1.oauth.settings.GOOGLE_CLIENT_ID", "mock_id"), \
             patch("app.api.v1.oauth.settings.GOOGLE_CLIENT_SECRET", "mock_secret"):
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://test",
                cookies={STATE_COOKIE: cookie_val},
            ) as ac:
                response = await ac.get(
                    f"/api/v1/oauth/google/callback?state={raw_state}&code=google_auth_code",
                    follow_redirects=False,
                )

            assert response.status_code == 307
            assert "/oauth/callback?code=" in response.headers["location"]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_google_exchange_invalid():
    mock_db = _mock_db_override()
    app.dependency_overrides[get_db_session] = lambda: mock_db

    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            response = await ac.post("/api/v1/oauth/google/exchange", json={"code": "invalid"})
            assert response.status_code == 401

            json_data = response.json()
            assert json_data["success"] is False
            assert "Invalid or expired authorization code" in json_data["message"]
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_google_exchange_success():
    # We mock the exchange_code service method since we test the API layer
    with patch("app.services.oauth_service.OAuthService.exchange_code") as mock_exchange:
        mock_exchange.return_value = {
            "access_token": "mocked_access",
            "refresh_token": "mocked_refresh",
            "token_type": "bearer"
        }
        
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            response = await ac.post("/api/v1/oauth/google/exchange", json={"code": "valid_mock_code"})
            
            assert response.status_code == 200
            
            json_data = response.json()
            assert json_data["success"] is True
            assert json_data["data"]["access_token"] == "mocked_access"
            assert json_data["data"]["refresh_token"] == "mocked_refresh"


@pytest.mark.asyncio
async def test_google_callback_db_unavailable_redirects_to_frontend_with_error():
    """If the DB is down during sign-up/sign-in, the user lands on the SPA error page, not raw JSON."""
    mock_db = _mock_db_override()
    mock_db.execute.side_effect = ConnectionError("tenant/user not found")
    app.dependency_overrides[get_db_session] = lambda: mock_db

    raw_state, cookie_val = _make_signed_state()

    token_resp = MagicMock(status_code=200)
    token_resp.json.return_value = {"access_token": "google_access_token"}
    userinfo_resp = MagicMock(status_code=200)
    userinfo_resp.json.return_value = {"sub": "sub_1", "email": "new@example.com", "name": "New User"}

    mock_client = AsyncMock()
    mock_client.__aenter__.return_value = mock_client
    mock_client.__aexit__.return_value = False
    mock_client.post.return_value = token_resp
    mock_client.get.return_value = userinfo_resp

    try:
        with patch("app.api.v1.oauth.httpx.AsyncClient", return_value=mock_client), \
             patch("app.api.v1.oauth.settings.GOOGLE_CLIENT_ID", "mock_id"), \
             patch("app.api.v1.oauth.settings.GOOGLE_CLIENT_SECRET", "mock_secret"):
            async with AsyncClient(
                transport=ASGITransport(app=app),
                base_url="http://test",
                cookies={STATE_COOKIE: cookie_val},
            ) as ac:
                response = await ac.get(
                    f"/api/v1/oauth/google/callback?state={raw_state}&code=google_auth_code",
                    follow_redirects=False,
                )

        assert response.status_code == 307
        location = response.headers["location"]
        assert "/oauth/callback?error=" in location
        assert "code=" not in location
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_google_callback_state_mismatch_redirects_to_frontend_with_error():
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        response = await ac.get(
            "/api/v1/oauth/google/callback?state=bogus&code=x",
            follow_redirects=False,
        )
    assert response.status_code == 307
    assert "/oauth/callback?error=" in response.headers["location"]


@pytest.mark.asyncio
async def test_google_exchange_db_unavailable_returns_503_with_cors():
    """Raw asyncpg connection errors must yield a readable 503 (with CORS), not a browser 'Network Error'."""
    import asyncpg

    mock_db = _mock_db_override()
    mock_db.execute.side_effect = asyncpg.exceptions.InternalServerError("tenant/user not found")
    app.dependency_overrides[get_db_session] = lambda: mock_db
    try:
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            response = await ac.post(
                "/api/v1/oauth/google/exchange",
                json={"code": "whatever"},
                headers={"Origin": "http://localhost:3000"},
            )
        assert response.status_code == 503
        assert response.json()["success"] is False
        assert "database" in response.json()["message"].lower()
        assert response.headers.get("access-control-allow-origin") == "http://localhost:3000"
    finally:
        app.dependency_overrides.clear()


@pytest.mark.asyncio
async def test_google_login_uses_configured_backend_url_and_secure_cookie():
    """Redirect URI must follow BACKEND_URL (not hard-coded localhost); HTTPS => Secure state cookie."""
    from urllib.parse import urlparse, parse_qs

    with patch("app.api.v1.oauth.settings.GOOGLE_CLIENT_ID", "mock_id"), \
         patch("app.api.v1.oauth.settings.GOOGLE_CLIENT_SECRET", "mock_secret"), \
         patch("app.api.v1.oauth.settings.BACKEND_URL", "https://zenith.example.com"):
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
            response = await ac.get("/api/v1/oauth/google/login", follow_redirects=False)

    assert response.status_code == 307
    qs = parse_qs(urlparse(response.headers["location"]).query)
    assert qs["redirect_uri"] == ["https://zenith.example.com/api/v1/oauth/google/callback"]
    set_cookie = response.headers["set-cookie"].lower()
    assert "secure" in set_cookie
