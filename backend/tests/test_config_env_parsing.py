"""Settings must accept the formats people actually paste into hosting dashboards."""
import pytest

from app.core.config import Settings


@pytest.mark.parametrize("raw, expected", [
    ("https://zenith.vercel.app", ["https://zenith.vercel.app"]),
    ("https://a.example.com, https://b.example.com", ["https://a.example.com", "https://b.example.com"]),
    ('["https://a.example.com","https://b.example.com"]', ["https://a.example.com", "https://b.example.com"]),
    ("", []),
])
def test_cors_origins_from_env(monkeypatch, raw, expected):
    monkeypatch.setenv("BACKEND_CORS_ORIGINS", raw)
    s = Settings()
    assert [str(o).rstrip("/") for o in s.BACKEND_CORS_ORIGINS] == expected


def test_public_urls_strip_trailing_slash_and_build_redirect(monkeypatch):
    monkeypatch.setenv("BACKEND_URL", "https://zenith-api.onrender.com/")
    monkeypatch.setenv("FRONTEND_URL", "https://zenith.vercel.app/")
    s = Settings()
    assert s.FRONTEND_URL == "https://zenith.vercel.app"
    assert s.GOOGLE_REDIRECT_URI == "https://zenith-api.onrender.com/api/v1/oauth/google/callback"
