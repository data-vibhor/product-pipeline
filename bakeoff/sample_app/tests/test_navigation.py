"""Tests for the navigation bar."""
import re

from httpx import AsyncClient


class TestNavigation:
    """The navigation bar must lead to pages that work."""

    async def test_delete_account_control_opens_the_confirmation_page(
        self, authenticated_client: AsyncClient
    ):
        """The navbar must link to the confirmation page.

        Posting straight to /account/delete skips the confirmation checkbox and
        the password field that the route requires, so the request fails.
        """
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        assert re.search(r'<form[^>]*action="/account/delete"', response.text) is None
        assert re.search(r'<a[^>]*href="/account/delete"', response.text) is not None
