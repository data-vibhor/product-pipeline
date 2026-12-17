"""Authentication utilities."""
from datetime import datetime, timedelta
from typing import Optional
from passlib.context import CryptContext
from itsdangerous import TimestampSigner, BadSignature, SignatureExpired
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.models import User

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")
signer = TimestampSigner(settings.secret_key)


def hash_password(password: str) -> str:
    """Hash a password using bcrypt."""
    return pwd_context.hash(password)


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """Verify a password against its hash."""
    return pwd_context.verify(plain_password, hashed_password)


def create_session_token(user_id: int) -> str:
    """Create a signed session token for a user."""
    return signer.sign(str(user_id).encode()).decode()


def verify_session_token(token: str, max_age: int = None) -> Optional[int]:
    """Verify a session token and return user_id if valid."""
    if max_age is None:
        max_age = settings.session_max_age
    try:
        user_id_bytes = signer.unsign(token.encode(), max_age=max_age)
        return int(user_id_bytes.decode())
    except (BadSignature, SignatureExpired, ValueError):
        return None


async def get_current_user(session: AsyncSession, token: str) -> Optional[User]:
    """Get current user from session token."""
    # Handle missing or None token
    if not token:
        return None
    user_id = verify_session_token(token)
    if user_id is None:
        return None
    result = await session.execute(select(User).where(User.id == user_id))
    return result.scalar_one_or_none()