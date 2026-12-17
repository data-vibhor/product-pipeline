"""Tests for account deletion."""
import pytest
from httpx import AsyncClient
from datetime import date, timedelta
from decimal import Decimal
from sqlalchemy import select

from app.models import User, Invoice


class TestAccountDeletion:
    """Tests for account deletion flow."""

    async def test_delete_account_page_accessible(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Delete account page should be accessible when logged in."""
        response = await authenticated_client.get("/account/delete")
        assert response.status_code == 200
        assert "Delete Account" in response.text
        assert "irreversible" in response.text.lower()
        assert 'name="csrf_token"' in response.text

    async def test_delete_account_requires_login(self, client: AsyncClient):
        """Delete account page should require login."""
        response = await client.get("/account/delete", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/login"

    async def test_delete_account_success(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, test_user: User, test_invoice: Invoice, db_session):
        """Successful account deletion should remove user and all invoices."""
        # Verify user and invoice exist
        assert await db_session.get(User, test_user.id) is not None
        assert await db_session.get(Invoice, test_invoice.id) is not None
        
        # Delete account
        response = await authenticated_client.post(
            "/account/delete",
            data={"confirm": "true", "password": "password123", "csrf_token": authenticated_csrf_token},
            follow_redirects=False,
        )
        assert response.status_code == 303
        assert response.headers["location"] == "/privacy"
        # Session cookie should be cleared
        assert "session" not in response.cookies or response.cookies.get("session") == ""
        
        # Verify user and invoice are deleted
        assert await db_session.get(User, test_user.id) is None
        assert await db_session.get(Invoice, test_invoice.id) is None

    async def test_delete_account_without_confirmation_rejected(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Deletion without checkbox confirmation should be rejected."""
        response = await authenticated_client.post(
            "/account/delete",
            data={"confirm": "false", "password": "password123", "csrf_token": authenticated_csrf_token},
        )
        assert response.status_code == 400
        assert "must confirm deletion" in response.text.lower()

    async def test_delete_account_wrong_password_rejected(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, test_user: User, db_session):
        """Deletion with wrong password should be rejected."""
        response = await authenticated_client.post(
            "/account/delete",
            data={"confirm": "true", "password": "wrongpassword", "csrf_token": authenticated_csrf_token},
        )
        assert response.status_code == 400
        assert "incorrect password" in response.text.lower()
        
        # User should still exist
        assert await db_session.get(User, test_user.id) is not None

    async def test_delete_account_cascades_invoices(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, test_user: User, db_session):
        """Deleting user should cascade delete all their invoices."""
        # Create multiple invoices
        for i in range(3):
            invoice = Invoice(
                user_id=test_user.id,
                customer_name=f"Customer {i}",
                customer_phone=f"91987654321{i}",
                amount=Decimal("100.00"),
                due_date=date.today() + timedelta(days=i + 1),
                paid_flag=False,
            )
            db_session.add(invoice)
        await db_session.flush()
        
        # Verify invoices exist
        result = await db_session.execute(select(Invoice).where(Invoice.user_id == test_user.id))
        invoices = list(result.scalars().all())
        assert len(invoices) == 3
        
        # Delete account
        await authenticated_client.post(
            "/account/delete",
            data={"confirm": "true", "password": "password123", "csrf_token": authenticated_csrf_token},
            follow_redirects=False,
        )
        
        # Verify all invoices deleted
        result = await db_session.execute(select(Invoice).where(Invoice.user_id == test_user.id))
        invoices = list(result.scalars().all())
        assert len(invoices) == 0

    async def test_delete_account_paid_invoices_also_deleted(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, test_user: User, db_session):
        """Deleting user should also delete paid invoices."""
        # Create paid invoice
        paid_invoice = Invoice(
            user_id=test_user.id,
            customer_name="Paid Customer",
            customer_phone="919876543210",
            amount=Decimal("500.00"),
            due_date=date.today() - timedelta(days=1),
            paid_flag=True,
        )
        db_session.add(paid_invoice)
        
        # Create unpaid invoice
        unpaid_invoice = Invoice(
            user_id=test_user.id,
            customer_name="Unpaid Customer",
            customer_phone="919876543211",
            amount=Decimal("300.00"),
            due_date=date.today() + timedelta(days=1),
            paid_flag=False,
        )
        db_session.add(unpaid_invoice)
        await db_session.flush()
        
        # Delete account
        await authenticated_client.post(
            "/account/delete",
            data={"confirm": "true", "password": "password123", "csrf_token": authenticated_csrf_token},
            follow_redirects=False,
        )
        
        # Verify both deleted
        result = await db_session.execute(select(Invoice).where(Invoice.user_id == test_user.id))
        invoices = list(result.scalars().all())
        assert len(invoices) == 0

    async def test_delete_account_other_users_unaffected(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, test_user: User, db_session):
        """Deleting one user should not affect other users."""
        from app.auth import hash_password
        
        # Create another user with invoice
        other_user = User(
            email="other@example.com",
            password_hash=hash_password("password123"),
            privacy_accepted_at=date.today(),
        )
        db_session.add(other_user)
        await db_session.flush()
        await db_session.refresh(other_user)
        
        other_invoice = Invoice(
            user_id=other_user.id,
            customer_name="Other's Customer",
            customer_phone="919876543299",
            amount=Decimal("999.99"),
            due_date=date.today() + timedelta(days=1),
            paid_flag=False,
        )
        db_session.add(other_invoice)
        await db_session.flush()
        
        # Delete first user
        await authenticated_client.post(
            "/account/delete",
            data={"confirm": "true", "password": "password123", "csrf_token": authenticated_csrf_token},
            follow_redirects=False,
        )
        
        # Other user and invoice should still exist
        assert await db_session.get(User, other_user.id) is not None
        assert await db_session.get(Invoice, other_invoice.id) is not None
        
        # First user should be gone
        assert await db_session.get(User, test_user.id) is None

    async def test_after_deletion_cannot_access_dashboard(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """After deletion, user should be logged out and redirected to privacy."""
        await authenticated_client.post(
            "/account/delete",
            data={"confirm": "true", "password": "password123", "csrf_token": authenticated_csrf_token},
            follow_redirects=False,
        )
        
        # Try to access dashboard - should redirect to login (no session)
        response = await authenticated_client.get("/dashboard", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/login"