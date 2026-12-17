"""Tests for services module (business logic)."""
import pytest
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import quote

from app.services import (
    compute_invoice_status,
    generate_whatsapp_link,
    invoice_to_response,
    InvoiceStatus,
)
from app.models import Invoice


class TestStatusComputation:
    """Tests for invoice status computation."""

    def test_paid_status(self):
        """Paid invoice should have paid status."""
        invoice = Invoice(paid_flag=True, due_date=date.today())
        status = compute_invoice_status(invoice, date.today())
        assert status.status == "paid"
        assert status.days_overdue is None

    def test_upcoming_more_than_7_days(self):
        """Invoice due in >7 days should be upcoming."""
        invoice = Invoice(paid_flag=False, due_date=date.today() + timedelta(days=10))
        status = compute_invoice_status(invoice, date.today())
        assert status.status == "upcoming"
        assert status.days_overdue is None

    def test_upcoming_exactly_8_days(self):
        """Invoice due in 8 days should be upcoming."""
        invoice = Invoice(paid_flag=False, due_date=date.today() + timedelta(days=8))
        status = compute_invoice_status(invoice, date.today())
        assert status.status == "upcoming"

    def test_upcoming_7_days(self):
        """Invoice due in 7 days should be upcoming_soon (1-7 days = upcoming_soon)."""
        invoice = Invoice(paid_flag=False, due_date=date.today() + timedelta(days=7))
        status = compute_invoice_status(invoice, date.today())
        assert status.status == "upcoming_soon"

    def test_upcoming_1_day(self):
        """Invoice due tomorrow should be upcoming_soon (not due_today)."""
        invoice = Invoice(paid_flag=False, due_date=date.today() + timedelta(days=1))
        status = compute_invoice_status(invoice, date.today())
        assert status.status == "upcoming_soon"

    def test_due_today_today(self):
        """Invoice due today should be due_today."""
        invoice = Invoice(paid_flag=False, due_date=date.today())
        status = compute_invoice_status(invoice, date.today())
        assert status.status == "due_today"

    def test_overdue_1_day(self):
        """Invoice 1 day overdue should be overdue with days_overdue=1."""
        invoice = Invoice(paid_flag=False, due_date=date.today() - timedelta(days=1))
        status = compute_invoice_status(invoice, date.today())
        assert status.status == "overdue"
        assert status.days_overdue == 1

    def test_overdue_multiple_days(self):
        """Invoice multiple days overdue should have correct count."""
        invoice = Invoice(paid_flag=False, due_date=date.today() - timedelta(days=5))
        status = compute_invoice_status(invoice, date.today())
        assert status.status == "overdue"
        assert status.days_overdue == 5


class TestWhatsAppLinkGeneration:
    """Tests for WhatsApp link generation."""

    def test_due_today_link_format(self):
        """Due today should generate correct English wa.me link."""
        status = InvoiceStatus(status="due_today")
        amount = Decimal("1000.00")
        phone = "919876543210"
        
        link = generate_whatsapp_link(phone, status, amount)
        
        assert link is not None
        assert link.startswith("https://wa.me/919876543210?text=")
        
        # Verify the encoded text matches new English template
        expected_text = "Your payment of ₹1000.00 is due today."
        encoded = quote(expected_text)
        assert encoded in link

    def test_overdue_link_format(self):
        """Overdue should generate correct English wa.me link with days."""
        status = InvoiceStatus(status="overdue", days_overdue=3)
        amount = Decimal("2000.00")
        phone = "919876543211"
        
        link = generate_whatsapp_link(phone, status, amount)
        
        assert link is not None
        assert link.startswith("https://wa.me/919876543211?text=")
        
        expected_text = "Your payment of ₹2000.00 is 3 days overdue"
        encoded = quote(expected_text)
        assert encoded in link

    def test_overdue_single_day(self):
        """Overdue 1 day should say '1 days overdue' (per PRD template)."""
        status = InvoiceStatus(status="overdue", days_overdue=1)
        amount = Decimal("500.00")
        phone = "919876543212"
        
        link = generate_whatsapp_link(phone, status, amount)
        
        expected_text = "Your payment of ₹500.00 is 1 days overdue"
        encoded = quote(expected_text)
        assert encoded in link

    def test_upcoming_soon_no_link(self):
        """Upcoming soon (1-7 days) should not generate a link."""
        status = InvoiceStatus(status="upcoming_soon")
        link = generate_whatsapp_link("919876543210", status, Decimal("100.00"))
        assert link is None

    def test_upcoming_no_link(self):
        """Upcoming should not generate a link."""
        status = InvoiceStatus(status="upcoming")
        link = generate_whatsapp_link("919876543210", status, Decimal("100.00"))
        assert link is None

    def test_paid_no_link(self):
        """Paid should not generate a link."""
        status = InvoiceStatus(status="paid")
        link = generate_whatsapp_link("919876543210", status, Decimal("100.00"))
        assert link is None

    def test_link_contains_phone_number(self):
        """Generated link should contain the phone number."""
        status = InvoiceStatus(status="due_today")
        link = generate_whatsapp_link("919876543210", status, Decimal("100.00"))
        assert "919876543210" in link

    def test_link_percent_encoded(self):
        """Link text should be fully percent-encoded."""
        status = InvoiceStatus(status="due_today")
        link = generate_whatsapp_link("919876543210", status, Decimal("100.00"))
        
        # Should not contain raw Unicode or spaces
        assert " " not in link.split("text=")[1]
        assert "₹" not in link.split("text=")[1]
        assert "%" in link.split("text=")[1]  # Should have percent encoding


class TestInvoiceToResponse:
    """Tests for invoice_to_response conversion."""

    def test_converts_all_fields(self):
        """Should convert all invoice fields to response."""
        invoice = Invoice(
            id=1,
            user_id=1,
            customer_name="Test Customer",
            customer_phone="919876543210",
            amount=Decimal("1000.00"),
            due_date=date.today() + timedelta(days=5),
            created_at=date.today(),
            paid_flag=False,
        )
        
        response = invoice_to_response(invoice, date.today())
        
        assert response.id == 1
        assert response.customer_name == "Test Customer"
        assert response.customer_phone == "919876543210"
        assert response.amount == Decimal("1000.00")
        assert response.due_date == invoice.due_date
        assert response.paid_flag is False
        assert response.status == "upcoming_soon"  # 5 days = upcoming_soon (1-7 days)
        assert response.whatsapp_link is None  # upcoming_soon has no link

    def test_due_today_invoice_response(self):
        """Invoice due today should have due_today status and whatsapp link."""
        invoice = Invoice(
            id=1,
            user_id=1,
            customer_name="Test Customer",
            customer_phone="919876543210",
            amount=Decimal("1000.00"),
            due_date=date.today(),
            created_at=date.today(),
            paid_flag=False,
        )
        
        response = invoice_to_response(invoice, date.today())
        
        assert response.status == "due_today"
        assert response.whatsapp_link is not None
        assert "Your payment of ₹1000.00 is due today." in response.whatsapp_link.replace("%20", " ").replace("%E2%82%B9", "₹").replace("%2E", ".")

    def test_paid_invoice_response(self):
        """Paid invoice should have paid status and no link."""
        invoice = Invoice(
            id=2,
            user_id=1,
            customer_name="Paid Customer",
            customer_phone="919876543211",
            amount=Decimal("500.00"),
            due_date=date.today() - timedelta(days=1),
            created_at=date.today() - timedelta(days=10),
            paid_flag=True,
        )
        
        response = invoice_to_response(invoice, date.today())
        
        assert response.status == "paid"
        assert response.whatsapp_link is None
        assert response.days_overdue is None

    def test_overdue_invoice_response_has_days(self):
        """Overdue invoice response should include days_overdue."""
        invoice = Invoice(
            id=3,
            user_id=1,
            customer_name="Late Customer",
            customer_phone="919876543212",
            amount=Decimal("300.00"),
            due_date=date.today() - timedelta(days=7),
            created_at=date.today() - timedelta(days=15),
            paid_flag=False,
        )
        
        response = invoice_to_response(invoice, date.today())
        
        assert response.status == "overdue"
        assert response.days_overdue == 7
        assert response.whatsapp_link is not None
        assert "Your payment of ₹300.00 is 7 days overdue" in response.whatsapp_link.replace("%20", " ").replace("%E2%82%B9", "₹").replace("%2E", ".")