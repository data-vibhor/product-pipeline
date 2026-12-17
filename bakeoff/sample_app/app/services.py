"""Invoice service - business logic for invoices."""
from datetime import date, timedelta
from decimal import Decimal
from urllib.parse import quote
from typing import Optional
from sqlalchemy import select, and_, delete
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import Invoice, User
from app.schemas import InvoiceResponse, InvoiceStatus


# WhatsApp message templates (per PRD - English only, fully percent-encoded)
WHATSAPP_DUE_TODAY_TEMPLATE = "Your payment of ₹{amount} is due today."
WHATSAPP_OVERDUE_TEMPLATE = "Your payment of ₹{amount} is {days} days overdue"


def compute_invoice_status(invoice: Invoice, today: date) -> InvoiceStatus:
    """Compute invoice status based on due date."""
    if invoice.paid_flag:
        return InvoiceStatus(status="paid")

    delta = (invoice.due_date - today).days

    if delta > 7:
        return InvoiceStatus(status="upcoming")
    elif delta == 0:
        return InvoiceStatus(status="due_today")
    elif delta > 0:
        # 1-7 days remaining = upcoming_soon (yellow)
        return InvoiceStatus(status="upcoming_soon")
    else:
        days_overdue = abs(delta)
        return InvoiceStatus(status="overdue", days_overdue=days_overdue)


def generate_whatsapp_link(phone: str, status: InvoiceStatus, amount: Decimal) -> Optional[str]:
    """Generate WhatsApp wa.me link for due/overdue invoices."""
    if status.status not in ("due_today", "overdue"):
        return None

    if status.status == "due_today":
        # "Your payment of ₹<amount> is due today." percent-encoded
        text = WHATSAPP_DUE_TODAY_TEMPLATE.format(amount=amount)
    else:
        # "Your payment of ₹<amount> is <N> days overdue" percent-encoded
        text = WHATSAPP_OVERDUE_TEMPLATE.format(amount=amount, days=status.days_overdue)

    encoded_text = quote(text)
    return f"https://wa.me/{phone}?text={encoded_text}"


def invoice_to_response(invoice: Invoice, today: date) -> InvoiceResponse:
    """Convert Invoice model to response schema with computed status."""
    status = compute_invoice_status(invoice, today)
    whatsapp_link = generate_whatsapp_link(invoice.customer_phone, status, invoice.amount)

    return InvoiceResponse(
        id=invoice.id,
        customer_name=invoice.customer_name,
        customer_phone=invoice.customer_phone,
        amount=invoice.amount,
        due_date=invoice.due_date,
        created_at=invoice.created_at,
        paid_flag=invoice.paid_flag,
        status=status.status,
        days_overdue=status.days_overdue,
        whatsapp_link=whatsapp_link,
    )


async def create_invoice(
    session: AsyncSession,
    user_id: int,
    customer_name: str,
    customer_phone: str,
    amount: Decimal,
    due_date: date,
) -> Invoice:
    """Create a new invoice."""
    invoice = Invoice(
        user_id=user_id,
        customer_name=customer_name,
        customer_phone=customer_phone,
        amount=amount,
        due_date=due_date,
        paid_flag=False,
    )
    session.add(invoice)
    await session.flush()
    await session.refresh(invoice)
    return invoice


async def get_user_invoices(session: AsyncSession, user_id: int) -> list[Invoice]:
    """Get all invoices for a user, ordered by due date."""
    result = await session.execute(
        select(Invoice)
        .where(Invoice.user_id == user_id)
        .order_by(Invoice.due_date.asc(), Invoice.created_at.asc())
    )
    return list(result.scalars().all())


async def get_invoice_by_id(session: AsyncSession, user_id: int, invoice_id: int) -> Optional[Invoice]:
    """Get a specific invoice by ID for a user."""
    result = await session.execute(
        select(Invoice).where(and_(Invoice.id == invoice_id, Invoice.user_id == user_id))
    )
    return result.scalar_one_or_none()


async def mark_invoice_paid(session: AsyncSession, user_id: int, invoice_id: int) -> Optional[Invoice]:
    """Mark an invoice as paid."""
    invoice = await get_invoice_by_id(session, user_id, invoice_id)
    if invoice and not invoice.paid_flag:
        invoice.paid_flag = True
        await session.flush()
        await session.refresh(invoice)
    return invoice


async def delete_user_and_invoices(session: AsyncSession, user_id: int) -> bool:
    """Delete a user and all their invoices (explicitly delete invoices first, then user)."""
    # Explicitly delete invoices first to ensure they're removed even if cascade isn't configured
    await session.execute(delete(Invoice).where(Invoice.user_id == user_id))
    
    # Then delete the user
    result = await session.execute(select(User).where(User.id == user_id))
    user = result.scalar_one_or_none()
    if user:
        await session.delete(user)
        await session.flush()  # Ensure deletion is persisted
        return True
    return False