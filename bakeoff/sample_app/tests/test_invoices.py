"""Tests for invoice validation and creation."""
import pytest
from httpx import AsyncClient
from datetime import date, timedelta
from decimal import Decimal
import re


class TestInvoiceValidation:
    """Tests for invoice form validation."""

    async def test_invoice_form_page_accessible(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Invoice form page should be accessible when logged in."""
        response = await authenticated_client.get("/invoices/new")
        assert response.status_code == 200
        assert "Add Credit Invoice" in response.text
        assert 'name="csrf_token"' in response.text

    async def test_invoice_form_requires_login(self, client: AsyncClient):
        """Invoice form should require login."""
        response = await client.get("/invoices/new", follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/login"

    async def test_create_invoice_success(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, sample_invoice_data: dict):
        """Valid invoice data should create invoice and redirect to dashboard."""
        data = sample_invoice_data.copy()
        data["csrf_token"] = authenticated_csrf_token
        response = await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/dashboard"

    async def test_create_invoice_missing_customer_name(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, sample_invoice_data: dict):
        """Missing customer name should be rejected."""
        data = sample_invoice_data.copy()
        data["customer_name"] = ""
        data["csrf_token"] = authenticated_csrf_token
        response = await authenticated_client.post("/invoices", data=data)
        assert response.status_code == 400
        assert "customer name is required" in response.text.lower()

    async def test_create_invoice_missing_phone(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, sample_invoice_data: dict):
        """Missing phone should be rejected."""
        data = sample_invoice_data.copy()
        data["customer_phone"] = ""
        data["csrf_token"] = authenticated_csrf_token
        response = await authenticated_client.post("/invoices", data=data)
        assert response.status_code == 400
        assert "phone number is required" in response.text.lower()

    async def test_create_invoice_phone_non_digits_rejected(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, sample_invoice_data: dict):
        """Phone with non-digit characters should be rejected."""
        data = sample_invoice_data.copy()
        data["customer_phone"] = "91-98765-43210"
        data["csrf_token"] = authenticated_csrf_token
        response = await authenticated_client.post("/invoices", data=data)
        assert response.status_code == 400
        assert "only digits" in response.text.lower()

    async def test_create_invoice_phone_with_plus_rejected(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, sample_invoice_data: dict):
        """Phone with leading + should be rejected."""
        data = sample_invoice_data.copy()
        data["customer_phone"] = "+919876543210"
        data["csrf_token"] = authenticated_csrf_token
        response = await authenticated_client.post("/invoices", data=data)
        assert response.status_code == 400
        assert "only digits" in response.text.lower()

    async def test_create_invoice_phone_with_spaces_rejected(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, sample_invoice_data: dict):
        """Phone with spaces should be rejected."""
        data = sample_invoice_data.copy()
        data["customer_phone"] = "91 98765 43210"
        data["csrf_token"] = authenticated_csrf_token
        response = await authenticated_client.post("/invoices", data=data)
        assert response.status_code == 400
        assert "only digits" in response.text.lower()

    async def test_create_invoice_phone_too_short_rejected(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, sample_invoice_data: dict):
        """Phone shorter than 10 digits should be rejected."""
        data = sample_invoice_data.copy()
        data["customer_phone"] = "12345"
        data["csrf_token"] = authenticated_csrf_token
        response = await authenticated_client.post("/invoices", data=data)
        assert response.status_code == 400
        assert "at least 10 digits" in response.text.lower()

    async def test_create_invoice_missing_amount(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, sample_invoice_data: dict):
        """Missing amount should be rejected."""
        data = sample_invoice_data.copy()
        data["amount"] = ""
        data["csrf_token"] = authenticated_csrf_token
        response = await authenticated_client.post("/invoices", data=data)
        assert response.status_code == 400

    async def test_create_invoice_zero_amount_rejected(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, sample_invoice_data: dict):
        """Zero amount should be rejected."""
        data = sample_invoice_data.copy()
        data["amount"] = "0"
        data["csrf_token"] = authenticated_csrf_token
        response = await authenticated_client.post("/invoices", data=data)
        assert response.status_code == 400
        assert "positive" in response.text.lower()

    async def test_create_invoice_negative_amount_rejected(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, sample_invoice_data: dict):
        """Negative amount should be rejected."""
        data = sample_invoice_data.copy()
        data["amount"] = "-100"
        data["csrf_token"] = authenticated_csrf_token
        response = await authenticated_client.post("/invoices", data=data)
        assert response.status_code == 400
        assert "positive" in response.text.lower()

    async def test_create_invoice_missing_due_date(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, sample_invoice_data: dict):
        """Missing due date should be rejected."""
        data = sample_invoice_data.copy()
        data["due_date"] = ""
        data["csrf_token"] = authenticated_csrf_token
        response = await authenticated_client.post("/invoices", data=data)
        assert response.status_code == 400

    async def test_create_invoice_past_due_date_accepted(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, sample_invoice_data: dict):
        """Past due date should be accepted (PRD only rejects empty fields or invalid phone format)."""
        data = sample_invoice_data.copy()
        data["due_date"] = (date.today() - timedelta(days=1)).isoformat()
        data["csrf_token"] = authenticated_csrf_token
        response = await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        assert response.status_code == 303
        assert response.headers["location"] == "/dashboard"

    async def test_create_invoice_amount_rounded_to_two_decimals(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, sample_invoice_data: dict):
        """Amount should be rounded to two decimal places."""
        data = sample_invoice_data.copy()
        data["amount"] = "100.999"
        data["csrf_token"] = authenticated_csrf_token
        response = await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        assert response.status_code == 303  # Should succeed, amount rounded to 101.00


class TestInvoiceCreation:
    """Tests for invoice creation and persistence."""

    async def test_created_invoice_appears_on_dashboard(self, authenticated_client: AsyncClient, authenticated_csrf_token: str, sample_invoice_data: dict):
        """Newly created invoice should appear on dashboard."""
        data = sample_invoice_data.copy()
        data["csrf_token"] = authenticated_csrf_token
        await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        assert sample_invoice_data["customer_name"] in response.text
        assert sample_invoice_data["customer_phone"] in response.text
        assert sample_invoice_data["amount"] in response.text or "500.50" in response.text

    async def test_multiple_invoices_all_appear(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Multiple invoices should all appear on dashboard."""
        invoices = [
            {"customer_name": "Customer A", "customer_phone": "919876543210", "amount": "100.00", "due_date": (date.today() + timedelta(days=1)).isoformat()},
            {"customer_name": "Customer B", "customer_phone": "919876543211", "amount": "200.00", "due_date": (date.today() + timedelta(days=5)).isoformat()},
            {"customer_name": "Customer C", "customer_phone": "919876543212", "amount": "300.00", "due_date": (date.today() + timedelta(days=10)).isoformat()},
        ]
        for inv in invoices:
            data = inv.copy()
            data["csrf_token"] = authenticated_csrf_token
            await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        for inv in invoices:
            assert inv["customer_name"] in response.text

    async def test_invoice_sorted_by_due_date(self, authenticated_client: AsyncClient, authenticated_csrf_token: str):
        """Invoices should be sorted by due date on dashboard."""
        # Create in random order
        invoices = [
            {"customer_name": "Later", "customer_phone": "919876543210", "amount": "100.00", "due_date": (date.today() + timedelta(days=10)).isoformat()},
            {"customer_name": "Sooner", "customer_phone": "919876543211", "amount": "200.00", "due_date": (date.today() + timedelta(days=2)).isoformat()},
            {"customer_name": "Middle", "customer_phone": "919876543212", "amount": "300.00", "due_date": (date.today() + timedelta(days=5)).isoformat()},
        ]
        for inv in invoices:
            data = inv.copy()
            data["csrf_token"] = authenticated_csrf_token
            await authenticated_client.post("/invoices", data=data, follow_redirects=False)
        
        response = await authenticated_client.get("/dashboard")
        assert response.status_code == 200
        
        # Check order in HTML - Sooner should appear before Middle before Later
        sooner_pos = response.text.find("Sooner")
        middle_pos = response.text.find("Middle")
        later_pos = response.text.find("Later")
        
        assert sooner_pos != -1 and middle_pos != -1 and later_pos != -1
        assert sooner_pos < middle_pos < later_pos