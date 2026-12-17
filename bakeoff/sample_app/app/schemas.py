"""Pydantic schemas for request/response validation."""
from datetime import date, datetime
from decimal import Decimal
from pydantic import BaseModel, EmailStr, field_validator, ConfigDict
from typing import Optional


class PrivacyNoticeAccept(BaseModel):
    """Privacy notice acceptance."""
    accept: bool


class UserRegister(BaseModel):
    """User registration request."""
    email: EmailStr
    password: str
    privacy_accepted: bool

    @field_validator("password")
    @classmethod
    def password_length(cls, v: str) -> str:
        if len(v) < 8:
            raise ValueError("Password must be at least 8 characters")
        return v

    @field_validator("privacy_accepted")
    @classmethod
    def privacy_must_be_accepted(cls, v: bool) -> bool:
        if not v:
            raise ValueError("You must accept the privacy notice to register")
        return v


class UserLogin(BaseModel):
    """User login request."""
    email: EmailStr
    password: str


class InvoiceCreate(BaseModel):
    """Invoice creation request."""
    customer_name: str
    customer_phone: str
    amount: Decimal
    due_date: date

    @field_validator("customer_name")
    @classmethod
    def name_not_empty(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Customer name is required")
        return v

    @field_validator("customer_phone")
    @classmethod
    def phone_digits_only(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Phone number is required")
        if not v.isdigit():
            raise ValueError("Phone number must contain only digits (international format, e.g., 919XXXXXXXXX)")
        if len(v) < 10:
            raise ValueError("Phone number must be at least 10 digits")
        return v

    @field_validator("amount")
    @classmethod
    def amount_positive(cls, v: Decimal) -> Decimal:
        if v <= 0:
            raise ValueError("Amount must be positive")
        # Ensure two decimal places
        return v.quantize(Decimal("0.01"))


class InvoiceResponse(BaseModel):
    """Invoice response for dashboard."""
    id: int
    customer_name: str
    customer_phone: str
    amount: Decimal
    due_date: date
    created_at: datetime
    paid_flag: bool
    status: str  # "upcoming", "upcoming_soon", "due_today", "overdue", "paid"
    days_overdue: Optional[int] = None
    whatsapp_link: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class InvoiceStatus(BaseModel):
    """Invoice status computation result."""
    status: str
    days_overdue: Optional[int] = None
    whatsapp_link: Optional[str] = None


class DashboardResponse(BaseModel):
    """Dashboard response with grouped invoices."""
    upcoming: list[InvoiceResponse]
    upcoming_soon: list[InvoiceResponse]
    due_today: list[InvoiceResponse]
    overdue: list[InvoiceResponse]
    paid: list[InvoiceResponse]


class DeleteAccountConfirm(BaseModel):
    """Account deletion confirmation."""
    confirm: bool
    password: str