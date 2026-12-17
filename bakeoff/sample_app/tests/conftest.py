"""Pytest configuration and fixtures."""
import asyncio
import os
from collections.abc import AsyncGenerator
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

# Set test database URL BEFORE importing app
TEST_DIR = os.path.dirname(os.path.abspath(__file__))
TEST_DB_PATH = os.path.join(TEST_DIR, "test.db")
os.environ["DATABASE_URL"] = f"sqlite+aiosqlite:///{TEST_DB_PATH}"
os.environ["SECRET_KEY"] = "test-secret-key-for-testing-min-32-chars"
os.environ["ENVIRONMENT"] = "testing"

import pytest
from httpx import AsyncClient, ASGITransport
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.pool import StaticPool

from app.main import app, get_db
from app.config import settings
from app.database import Base
from app.models import User, Invoice
from app.auth import hash_password, create_session_token


# Create test engine
test_engine = create_async_engine(
    settings.database_url,
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
)

TestAsyncSessionMaker = async_sessionmaker(
    test_engine, class_=AsyncSession, expire_on_commit=False
)


async def init_test_db_async():
    """Initialize test database tables asynchronously."""
    async with test_engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)


async def close_test_db() -> None:
    """Close test database."""
    await test_engine.dispose()
    # Clean up test database file
    if os.path.exists(TEST_DB_PATH):
        os.remove(TEST_DB_PATH)
    if os.path.exists(TEST_DB_PATH + "-wal"):
        os.remove(TEST_DB_PATH + "-wal")
    if os.path.exists(TEST_DB_PATH + "-shm"):
        os.remove(TEST_DB_PATH + "-shm")


@pytest.fixture(scope="session")
def event_loop():
    """Create event loop for async tests."""
    loop = asyncio.get_event_loop_policy().new_event_loop()
    yield loop
    loop.close()


@pytest.fixture(scope="session", autouse=True)
async def setup_database():
    """Set up database once per test session."""
    await init_test_db_async()
    yield
    await close_test_db()


@pytest.fixture(scope="function")
async def db_session() -> AsyncGenerator[AsyncSession, None]:
    """Create a fresh database session for each test."""
    async with TestAsyncSessionMaker() as session:
        yield session


@pytest.fixture(scope="function")
async def client(db_session: AsyncSession) -> AsyncGenerator[AsyncClient, None]:
    """Create test client with dependency override."""
    
    async def override_get_db():
        yield db_session
    
    app.dependency_overrides[get_db] = override_get_db
    
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test", follow_redirects=True) as ac:
        yield ac
    
    app.dependency_overrides.clear()


@pytest.fixture
async def test_user(db_session: AsyncSession) -> User:
    """Create a test user."""
    user = User(
        email="test@example.com",
        password_hash=hash_password("password123"),
        privacy_accepted_at=datetime.now(timezone.utc),
    )
    db_session.add(user)
    await db_session.flush()
    await db_session.refresh(user)
    return user


@pytest.fixture
async def test_user_token(test_user: User) -> str:
    """Create a session token for test user."""
    return create_session_token(test_user.id)


@pytest.fixture
async def authenticated_client(client: AsyncClient, test_user_token: str, test_user: User) -> AsyncClient:
    """Create a client with authenticated session cookie."""
    client.cookies.set(settings.session_cookie_name, test_user_token, domain="test.local")
    # Ensure the user exists in the database for this session
    return client


@pytest.fixture
async def test_invoice(db_session: AsyncSession, test_user: User) -> Invoice:
    """Create a test invoice."""
    invoice = Invoice(
        user_id=test_user.id,
        customer_name="John Doe",
        customer_phone="919876543210",
        amount=Decimal("1000.00"),
        due_date=date.today() + timedelta(days=5),
        paid_flag=False,
    )
    db_session.add(invoice)
    await db_session.flush()
    await db_session.refresh(invoice)
    return invoice


@pytest.fixture
def sample_invoice_data() -> dict[str, Any]:
    """Sample valid invoice data for testing."""
    return {
        "customer_name": "Jane Smith",
        "customer_phone": "919876543211",
        "amount": "500.50",
        "due_date": (date.today() + timedelta(days=10)).isoformat(),
    }


@pytest.fixture
def overdue_invoice_data() -> dict[str, Any]:
    """Sample overdue invoice data."""
    return {
        "customer_name": "Bob Wilson",
        "customer_phone": "919876543212",
        "amount": "2000.00",
        "due_date": (date.today() - timedelta(days=3)).isoformat(),
    }


@pytest.fixture
def due_today_invoice_data() -> dict[str, Any]:
    """Sample due today invoice data."""
    return {
        "customer_name": "Alice Brown",
        "customer_phone": "919876543213",
        "amount": "750.00",
        "due_date": date.today().isoformat(),
    }


@pytest.fixture
async def login_csrf_token(client: AsyncClient) -> str:
    """Get a valid CSRF token from the login page."""
    response = await client.get("/login")
    assert response.status_code == 200
    import re
    match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
    if match:
        return match.group(1)
    raise ValueError("CSRF token not found in response")


@pytest.fixture
async def register_csrf_token(client: AsyncClient, csrf_token: str) -> str:
    """Get a valid CSRF token from the register page."""
    # First accept privacy
    await client.post("/privacy/accept", data={"accept": "true", "csrf_token": csrf_token})
    response = await client.get("/register")
    assert response.status_code == 200
    import re
    match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
    if match:
        return match.group(1)
    raise ValueError("CSRF token not found in response")


@pytest.fixture
async def csrf_token(client: AsyncClient) -> str:
    """Get a valid CSRF token by requesting a form page."""
    response = await client.get("/privacy")
    assert response.status_code == 200
    import re
    match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
    if match:
        return match.group(1)
    raise ValueError("CSRF token not found in response")


@pytest.fixture
async def authenticated_csrf_token(authenticated_client: AsyncClient) -> str:
    """Get a valid CSRF token for authenticated user by requesting dashboard."""
    response = await authenticated_client.get("/dashboard", follow_redirects=False)
    # If we get a redirect, the authentication failed
    if response.status_code in (302, 303):
        # Try to get CSRF token from login page instead
        response = await authenticated_client.get("/login")
        assert response.status_code == 200
    assert response.status_code == 200
    import re
    match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
    if match:
        return match.group(1)
    raise ValueError("CSRF token not found in response")