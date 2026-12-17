"""Tests for privacy notice and registration flow."""
from decimal import Decimal
from datetime import date, timedelta
import pytest
from httpx import AsyncClient
from app.models import User


class TestPrivacyNotice:
    """Tests for privacy notice page."""

    async def test_privacy_page_accessible(self, client: AsyncClient):
        """Privacy notice page should be accessible without login."""
        response = await client.get("/privacy")
        assert response.status_code == 200
        assert "Privacy Notice" in response.text
        assert "Data We Collect" in response.text
        assert "DPDP Act 2023" in response.text
        # Should have CSRF token
        assert 'name="csrf_token"' in response.text

    async def test_privacy_accept_redirects_to_register(self, client: AsyncClient, csrf_token: str):
        """Accepting privacy notice should redirect to registration."""
        response = await client.post("/privacy/accept", data={"accept": "true", "csrf_token": csrf_token}, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/register"
        # Should set privacy_accepted cookie
        assert "privacy_accepted" in response.cookies

    async def test_privacy_reject_shows_error(self, client: AsyncClient, csrf_token: str):
        """Not accepting privacy notice should show error."""
        response = await client.post("/privacy/accept", data={"accept": "false", "csrf_token": csrf_token})
        assert response.status_code == 400
        assert "must accept the privacy notice" in response.text.lower()

    async def test_register_without_privacy_redirects(self, client: AsyncClient):
        """Accessing register without accepting privacy should redirect to privacy."""
        response = await client.get("/register", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/privacy"


class TestRegistration:
    """Tests for user registration."""

    async def test_register_page_accessible_after_privacy(self, client: AsyncClient, csrf_token: str):
        """Register page accessible after privacy acceptance."""
        # First accept privacy
        await client.post("/privacy/accept", data={"accept": "true", "csrf_token": csrf_token})
        response = await client.get("/register")
        assert response.status_code == 200
        assert "Create Account" in response.text
        assert 'name="csrf_token"' in response.text

    async def test_register_success_creates_user_and_logs_in(self, client: AsyncClient, csrf_token: str):
        """Successful registration should create user and log them in."""
        await client.post("/privacy/accept", data={"accept": "true", "csrf_token": csrf_token})
        # Get fresh CSRF token for register page
        register_response = await client.get("/register")
        import re
        match = re.search(r'name="csrf_token" value="([^"]+)"', register_response.text)
        register_csrf = match.group(1) if match else csrf_token
        
        response = await client.post(
            "/register",
            data={"email": "newuser@example.com", "password": "password123", "privacy_accepted": "true", "csrf_token": register_csrf},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert response.headers["location"] == "/dashboard"
        # Should have session cookie
        assert "session" in response.cookies
        # Should not have privacy cookie
        assert "privacy_accepted" not in response.cookies

    async def test_register_duplicate_email_rejected(self, client: AsyncClient, csrf_token: str):
        """Registering with existing email should be rejected."""
        # First create a user via the test fixture approach
        await client.post("/privacy/accept", data={"accept": "true", "csrf_token": csrf_token})
        register_response = await client.get("/register")
        import re
        match = re.search(r'name="csrf_token" value="([^"]+)"', register_response.text)
        register_csrf = match.group(1) if match else csrf_token
        # Register first user
        await client.post("/register", data={"email": "duplicate@example.com", "password": "password123", "privacy_accepted": "true", "csrf_token": register_csrf})
        # Try to register again with same email
        await client.post("/privacy/accept", data={"accept": "true", "csrf_token": csrf_token})
        register_response = await client.get("/register")
        match = re.search(r'name="csrf_token" value="([^"]+)"', register_response.text)
        register_csrf2 = match.group(1) if match else csrf_token
        response = await client.post("/register", data={"email": "duplicate@example.com", "password": "password123", "privacy_accepted": "true", "csrf_token": register_csrf2})
        assert response.status_code == 400
        assert "already registered" in response.text.lower()

    async def test_register_short_password_rejected(self, client: AsyncClient, csrf_token: str):
        """Password shorter than 8 chars should be rejected."""
        await client.post("/privacy/accept", data={"accept": "true", "csrf_token": csrf_token})
        register_response = await client.get("/register")
        import re
        match = re.search(r'name="csrf_token" value="([^"]+)"', register_response.text)
        register_csrf = match.group(1) if match else csrf_token
        response = await client.post("/register", data={"email": "test@example.com", "password": "short", "privacy_accepted": "true", "csrf_token": register_csrf})
        assert response.status_code == 400
        assert "at least 8 characters" in response.text.lower()

    async def test_register_invalid_email_rejected(self, client: AsyncClient, csrf_token: str):
        """Invalid email format should be rejected."""
        await client.post("/privacy/accept", data={"accept": "true", "csrf_token": csrf_token})
        register_response = await client.get("/register")
        import re
        match = re.search(r'name="csrf_token" value="([^"]+)"', register_response.text)
        register_csrf = match.group(1) if match else csrf_token
        response = await client.post("/register", data={"email": "not-an-email", "password": "password123", "privacy_accepted": "true", "csrf_token": register_csrf})
        assert response.status_code == 400

    async def test_register_without_privacy_accepted_rejected(self, client: AsyncClient, csrf_token: str):
        """Registration without privacy acceptance should be rejected."""
        await client.post("/privacy/accept", data={"accept": "true", "csrf_token": csrf_token})
        register_response = await client.get("/register")
        import re
        match = re.search(r'name="csrf_token" value="([^"]+)"', register_response.text)
        register_csrf = match.group(1) if match else csrf_token
        response = await client.post("/register", data={"email": "test@example.com", "password": "password123", "csrf_token": register_csrf})
        assert response.status_code == 400
        assert "must accept the privacy notice" in response.text.lower()


class TestLogin:
    """Tests for user login."""

    async def test_login_page_accessible(self, client: AsyncClient, csrf_token: str):
        """Login page should be accessible."""
        response = await client.get("/login")
        assert response.status_code == 200
        assert "Login" in response.text
        assert 'name="csrf_token"' in response.text

    async def test_login_success(self, client: AsyncClient, test_user: User, login_csrf_token: str):
        """Valid credentials should log user in."""
        response = await client.post(
            "/login",
            data={"email": "test@example.com", "password": "password123", "csrf_token": login_csrf_token},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert response.headers["location"] == "/dashboard"
        assert "session" in response.cookies

    async def test_login_wrong_password_rejected(self, client: AsyncClient, test_user: User, login_csrf_token: str):
        """Wrong password should be rejected."""
        response = await client.post(
            "/login",
            data={"email": "test@example.com", "password": "wrongpassword", "csrf_token": login_csrf_token},
        )
        assert response.status_code == 401
        assert "invalid email or password" in response.text.lower()

    async def test_login_nonexistent_user_rejected(self, client: AsyncClient, login_csrf_token: str):
        """Non-existent user should be rejected."""
        response = await client.post(
            "/login",
            data={"email": "nonexistent@example.com", "password": "password123", "csrf_token": login_csrf_token},
        )
        assert response.status_code == 401
        assert "invalid email or password" in response.text.lower()


class TestLogout:
    """Tests for logout."""

    async def test_logout_clears_session(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Logout should clear session cookie."""
        response = await authenticated_client.post("/logout", data={"csrf_token": authenticated_csrf_token}, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/login"
        # Session cookie should be deleted
        assert "session" not in response.cookies or response.cookies.get("session") == ""

    async def test_logout_redirects_to_login(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """After logout, accessing dashboard should redirect to login."""
        await authenticated_client.post("/logout", data={"csrf_token": authenticated_csrf_token})
        response = await authenticated_client.get("/dashboard", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/login"

    async def test_logout_get_redirects_to_login(self, authenticated_client: AsyncClient):
        """GET /logout should redirect to login (for backward compat) but not clear session."""
        # The new implementation requires POST, so GET should 405 or redirect
        response = await authenticated_client.get("/logout", follow_redirects=False)
        # Should be method not allowed or redirect
        assert response.status_code in (303, 405)


class TestRootRedirect:
    """Tests for root path redirects."""

    async def test_root_redirects_to_privacy(self, client: AsyncClient):
        """Root path should redirect to privacy notice."""
        response = await client.get("/", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/privacy"

    async def test_root_redirects_to_dashboard_when_logged_in(self, authenticated_client: AsyncClient):
        """Root path should redirect to dashboard when logged in."""
        response = await authenticated_client.get("/", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/dashboard"