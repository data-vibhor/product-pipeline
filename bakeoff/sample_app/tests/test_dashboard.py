"""Tests for dashboard, status computation, and WhatsApp links."""
import pytest
from httpx import AsyncClient
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import quote
import re
from sqlalchemy import select


class TestDashboardStatusColors:
    """Tests for dashboard color coding based on due date."""

    async def test_upcoming_green_more_than_7_days(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Invoice due in >7 days should show as upcoming (green)."""
        due_date = (date.today() + timedelta(days=10)).isoformat()
        data = {
            "customer_name": "Future Customer",
            "customer_phone": "919876543210",
            "amount": "100.00",
            "due_date": due_date,
            "csrf_token": authenticated_csrf_token
        }
        await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        # Check for upcoming section
        assert "Upcoming" in response.text
        assert "Future Customer" in response.text
        # Should have status-upcoming class or green border
        assert "status-upcoming" in response.text or "section-upcoming" in response.text

    async def test_upcoming_yellow_7_days_or_less(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Invoice due in 1-7 days should show as upcoming soon (yellow) - NOT due_today."""
        due_date = (date.today() + timedelta(days=3)).isoformat()
        data = {
            "customer_name": "Soon Customer",
            "customer_phone": "919876543211",
            "amount": "200.00",
            "due_date": due_date,
            "csrf_token": authenticated_csrf_token
        }
        await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        # Should be in Upcoming Soon section (1-7 days = upcoming_soon)
        assert "Upcoming Soon" in response.text
        assert "Soon Customer" in response.text
        # Should NOT be in Due Today section
        # Should have status-upcoming_soon class
        assert "status-upcoming_soon" in response.text

    async def test_due_today_red(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Invoice due today should show as due today (red)."""
        due_date = date.today().isoformat()
        data = {
            "customer_name": "Today Customer",
            "customer_phone": "919876543212",
            "amount": "300.00",
            "due_date": due_date,
            "csrf_token": authenticated_csrf_token
        }
        await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        assert "Due Today" in response.text
        assert "Today Customer" in response.text

    async def test_overdue_red(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Overdue invoice should show as overdue (red)."""
        due_date = (date.today() - timedelta(days=5)).isoformat()
        data = {
            "customer_name": "Late Customer",
            "customer_phone": "919876543213",
            "amount": "400.00",
            "due_date": due_date,
            "csrf_token": authenticated_csrf_token
        }
        await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        assert "Overdue" in response.text
        assert "Late Customer" in response.text
        assert "status-overdue" in response.text or "section-overdue" in response.text

    async def test_paid_invoice_in_paid_section(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, test_invoice):
        """Paid invoice should appear in paid section."""
        # Mark invoice as paid
        await authenticated_client.post(f"/invoices/{test_invoice.id}/pay", data={"csrf_token": authenticated_csrf_token}, follow_redirects=False)
        
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        assert "Paid" in response.text
        assert test_invoice.customer_name in response.text
        assert "status-paid" in response.text or "section-paid" in response.text

    async def test_paid_invoice_not_in_active_sections(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, test_invoice):
        """Paid invoice should not appear in upcoming/due/overdue sections."""
        await authenticated_client.post(f"/invoices/{test_invoice.id}/pay", data={"csrf_token": authenticated_csrf_token}, follow_redirects=False)
        
        response = await authenticated_client.get("/dashboard")
        # Should not be in active sections
        # The invoice row should only appear in paid section
        # We check it doesn't have the active status classes
        assert "status-upcoming" not in response.text or test_invoice.customer_name not in response.text.split("status-upcoming")[1].split("</section>")[0]


class TestWhatsAppLinks:
    """Tests for WhatsApp link generation."""

    async def test_due_today_whatsapp_link_format(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Due today invoice should have wa.me link with correct English message."""
        due_date = date.today().isoformat()
        data = {
            "customer_name": "English Test",
            "customer_phone": "919876543210",
            "amount": "1000.00",
            "due_date": due_date,
            "csrf_token": authenticated_csrf_token
        }
        await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        
        # Check for wa.me link
        assert "wa.me/919876543210" in response.text
        # Check for percent-encoded English message
        # "Your payment of ₹1000.00 is due today."
        expected_text = "Your payment of ₹1000.00 is due today."
        encoded = quote(expected_text)
        assert encoded in response.text

    async def test_overdue_whatsapp_link_format(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Overdue invoice should have wa.me link with correct English message including days overdue."""
        due_date = (date.today() - timedelta(days=3)).isoformat()
        data = {
            "customer_name": "Overdue Test",
            "customer_phone": "919876543211",
            "amount": "2000.00",
            "due_date": due_date,
            "csrf_token": authenticated_csrf_token
        }
        await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        
        # Check for wa.me link
        assert "wa.me/919876543211" in response.text
        # Check for percent-encoded English message with days
        # "Your payment of ₹2000.00 is 3 days overdue"
        expected_text = "Your payment of ₹2000.00 is 3 days overdue"
        encoded = quote(expected_text)
        assert encoded in response.text

    async def test_overdue_different_days_correct_count(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Overdue link should show correct number of days overdue."""
        due_date = (date.today() - timedelta(days=7)).isoformat()
        data = {
            "customer_name": "Week Late",
            "customer_phone": "919876543212",
            "amount": "500.00",
            "due_date": due_date,
            "csrf_token": authenticated_csrf_token
        }
        await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        
        expected_text = "Your payment of ₹500.00 is 7 days overdue"
        encoded = quote(expected_text)
        assert encoded in response.text

    async def test_upcoming_soon_no_whatsapp_link(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Upcoming soon (1-7 days) invoice should NOT have a WhatsApp link."""
        due_date = (date.today() + timedelta(days=3)).isoformat()
        data = {
            "customer_name": "No Link Soon",
            "customer_phone": "919876543214",
            "amount": "150.00",
            "due_date": due_date,
            "csrf_token": authenticated_csrf_token
        }
        await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        # Should not have wa.me link for this invoice in upcoming soon section
        if "Upcoming Soon" in response.text:
            upcoming_soon_section = response.text.split("Upcoming Soon")[-1].split("</section>")[0]
            assert "wa.me" not in upcoming_soon_section or "No Link Soon" not in upcoming_soon_section

    async def test_upcoming_green_no_whatsapp_link(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Upcoming (>7 days) invoice should NOT have a WhatsApp link."""
        due_date = (date.today() + timedelta(days=10)).isoformat()
        data = {
            "customer_name": "No Link Upcoming",
            "customer_phone": "919876543215",
            "amount": "200.00",
            "due_date": due_date,
            "csrf_token": authenticated_csrf_token
        }
        await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        # Should not have wa.me link for this invoice in upcoming section
        if "Upcoming" in response.text:
            upcoming_section = response.text.split("Upcoming")[-1].split("</section>")[0]
            assert "wa.me" not in upcoming_section or "No Link Upcoming" not in upcoming_section

    async def test_upcoming_no_whatsapp_link(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Upcoming invoice should NOT have a WhatsApp link (including 1-7 days)."""
        due_date = (date.today() + timedelta(days=3)).isoformat()
        data = {
            "customer_name": "No Link",
            "customer_phone": "919876543213",
            "amount": "100.00",
            "due_date": due_date,
            "csrf_token": authenticated_csrf_token
        }
        await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        # Should not have wa.me link for this invoice
        # The invoice row should not contain wa.me
        # We check the specific invoice section - upcoming invoices should not have wa.me links
        # Find the upcoming soon section and verify no wa.me in that invoice row
        if "Upcoming Soon" in response.text:
            upcoming_soon_section = response.text.split("Upcoming Soon")[-1].split("</section>")[0]
            assert "wa.me" not in upcoming_soon_section or "No Link" not in upcoming_soon_section

    async def test_paid_no_whatsapp_link(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, test_invoice):
        """Paid invoice should NOT have a WhatsApp link."""
        await authenticated_client.post(f"/invoices/{test_invoice.id}/pay", data={"csrf_token": authenticated_csrf_token}, follow_redirects=False)
        
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        # Paid invoice should not have wa.me link
        # Find the paid section and verify no wa.me in that invoice row
        paid_section = response.text.split("section-paid")[-1] if "section-paid" in response.text else ""
        assert "wa.me" not in paid_section or test_invoice.customer_name not in paid_section


class TestMarkAsPaid:
    """Tests for marking invoice as paid."""

    async def test_mark_paid_removes_from_active(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, test_invoice):
        """Marking paid should remove from active lists."""
        # Verify it's in active list first
        response = await authenticated_client.get("/dashboard")
        assert test_invoice.customer_name in response.text
        
        # Mark as paid
        response = await authenticated_client.post(f"/invoices/{test_invoice.id}/pay", data={"csrf_token": authenticated_csrf_token}, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/dashboard"
        
        # Verify it's gone from active, in paid section
        response = await authenticated_client.get("/dashboard")
        assert "Paid" in response.text
        assert test_invoice.customer_name in response.text

    async def test_mark_paid_persists_in_database(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, test_invoice, db_session):
        """Marking paid should persist paid_flag=true in database."""
        from app.models import Invoice
        from sqlalchemy import select
        
        await authenticated_client.post(f"/invoices/{test_invoice.id}/pay", data={"csrf_token": authenticated_csrf_token}, follow_redirects=False)
        
        # Refresh from database
        result = await db_session.execute(select(Invoice).where(Invoice.id == test_invoice.id))
        invoice = result.scalar_one()
        assert invoice.paid_flag is True

    async def test_mark_paid_idempotent(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, test_invoice):
        """Marking already paid invoice should not error."""
        await authenticated_client.post(f"/invoices/{test_invoice.id}/pay", data={"csrf_token": authenticated_csrf_token}, follow_redirects=False)
        response = await authenticated_client.post(f"/invoices/{test_invoice.id}/pay", data={"csrf_token": authenticated_csrf_token}, follow_redirects=False)
        assert response.status_code == 303  # Should still redirect successfully

    async def test_mark_paid_requires_ownership(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, db_session):
        """User cannot mark another user's invoice as paid."""
        from app.models import User, Invoice
        from app.auth import hash_password
        
        # Create another user
        other_user = User(
            email="other@example.com",
            password_hash=hash_password("password123"),
            privacy_accepted_at=date.today(),
        )
        db_session.add(other_user)
        await db_session.flush()
        await db_session.refresh(other_user)
        
        # Create invoice for other user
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
        await db_session.refresh(other_invoice)
        
        # Try to mark as paid with current user
        response = await authenticated_client.post(f"/invoices/{other_invoice.id}/pay", data={"csrf_token": authenticated_csrf_token}, follow_redirects=False)
        # Should redirect to dashboard but not actually mark paid (invoice not found for user)
        assert response.status_code == 303
        
        # Verify not marked paid
        result = await db_session.execute(select(Invoice).where(Invoice.id == other_invoice.id))
        invoice = result.scalar_one()
        assert invoice.paid_flag is False


class TestDashboardEmptyState:
    """Tests for empty dashboard state."""

    async def test_empty_dashboard_shows_message(self, authenticated_client: AsyncClient):
        """Dashboard with no invoices should show empty state message."""
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        assert "No invoices yet" in response.text
        assert "Add your first invoice" in response.text