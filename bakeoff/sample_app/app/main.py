"""Main FastAPI application."""
from contextlib import asynccontextmanager
from datetime import date, datetime, timezone
from decimal import Decimal
from fastapi import FastAPI, Request, Depends, Form, HTTPException, status
from fastapi.responses import HTMLResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy.ext.asyncio import AsyncSession
from jinja2 import select_autoescape
from starlette.middleware.sessions import SessionMiddleware

from app.config import settings
from app.database import init_db, close_db, get_session
from app.auth import (
    hash_password,
    verify_password,
    create_session_token,
    verify_session_token,
    get_current_user,
)
from app.models import User
from app.schemas import (
    UserRegister,
    UserLogin,
    InvoiceCreate,
    DeleteAccountConfirm,
)
from app.services import (
    create_invoice,
    get_user_invoices,
    mark_invoice_paid,
    delete_user_and_invoices,
    invoice_to_response,
)
from app.csrf import generate_csrf_token, validate_csrf_token, rotate_csrf_token
from sqlalchemy import select


class NotAuthenticatedException(HTTPException):
    """Exception raised when user is not authenticated."""
    def __init__(self):
        super().__init__(status_code=status.HTTP_303_SEE_OTHER, headers={"Location": "/login"})


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Application lifespan events."""
    await init_db()
    yield
    await close_db()


app = FastAPI(title="Credit Invoice Tracker", lifespan=lifespan)

# Session middleware for CSRF token storage - use separate cookie to avoid conflict with auth session
app.add_middleware(SessionMiddleware, secret_key=settings.secret_key, session_cookie="csrf_session", https_only=settings.environment == "production", same_site="lax")

# Exception handler for NotAuthenticatedException
@app.exception_handler(NotAuthenticatedException)
async def not_authenticated_handler(request: Request, exc: NotAuthenticatedException):
    """Redirect unauthenticated users to login page."""
    return RedirectResponse(url="/login", status_code=status.HTTP_303_SEE_OTHER)

# Static files and templates
app.mount("/static", StaticFiles(directory="app/static"), name="static")
# Create Jinja2 environment with autoescape enabled for HTML templates
from jinja2 import Environment, FileSystemLoader
jinja_env = Environment(
    loader=FileSystemLoader("app/templates"),
    auto_reload=True,
    cache_size=0,  # Disable cache
    autoescape=select_autoescape(['html', 'xml']),
)
templates = Jinja2Templates(env=jinja_env)


# Dependency for database session
async def get_db():
    async with get_session() as session:
        yield session


# Dependency for current user
async def get_current_user_dep(request: Request, db: AsyncSession = Depends(get_db)) -> User | None:
    """Get current user from session cookie."""
    token = request.cookies.get(settings.session_cookie_name)
    if not token:
        return None
    return await get_current_user(db, token)


async def require_user(request: Request, db: AsyncSession = Depends(get_db)) -> User:
    """Require authenticated user, raise exception if not authenticated."""
    user = await get_current_user_dep(request, db)
    if not user:
        raise NotAuthenticatedException()
    return user


# CSRF helper function
def get_csrf_token(request: Request) -> str:
    """Get or generate CSRF token for templates."""
    if not hasattr(request.state, "csrf_token"):
        request.state.csrf_token = generate_csrf_token(request)
    return request.state.csrf_token


# Helper to create redirect with cookie
def set_session_cookie(response: Response, user_id: int) -> None:
    """Set session cookie on response."""
    token = create_session_token(user_id)
    response.set_cookie(
        key=settings.session_cookie_name,
        value=token,
        max_age=settings.session_max_age,
        httponly=True,
        secure=settings.environment == "production",
        samesite="lax",
        path="/",
    )


def clear_session_cookie(response: Response) -> None:
    """Clear session cookie."""
    response.delete_cookie(key=settings.session_cookie_name, path="/", httponly=True, secure=settings.environment == "production", samesite="lax")


# Routes
@app.get("/", response_class=HTMLResponse)
async def root(request: Request, user: User | None = Depends(get_current_user_dep)):
    """Redirect to dashboard if logged in, else to privacy notice."""
    if user:
        return RedirectResponse(url="/dashboard", status_code=303)
    return RedirectResponse(url="/privacy", status_code=303)


@app.get("/privacy", response_class=HTMLResponse)
async def privacy_notice(request: Request):
    """Show privacy notice page."""
    return templates.TemplateResponse(request, "privacy.html", {"request": request, "version": settings.privacy_notice_version, "csrf_token": get_csrf_token(request)})


@app.post("/privacy/accept", response_class=HTMLResponse)
async def accept_privacy(request: Request, accept: bool = Form(...), csrf_token: str = Form(None)):
    """Accept privacy notice and redirect to registration."""
    if not csrf_token or not validate_csrf_token(csrf_token, request):
        return templates.TemplateResponse(
            request, "privacy.html",
            {"request": request, "version": settings.privacy_notice_version, "error": "Invalid or missing CSRF token", "csrf_token": get_csrf_token(request)},
            status_code=400,
        )
    if not accept:
        return templates.TemplateResponse(
            request, "privacy.html",
            {"request": request, "version": settings.privacy_notice_version, "error": "You must accept the privacy notice to continue", "csrf_token": get_csrf_token(request)},
            status_code=400,
        )
    response = RedirectResponse(url="/register", status_code=303)
    response.set_cookie(
        key="privacy_accepted",
        value="true",
        max_age=3600,
        httponly=True,
        secure=settings.environment == "production",
        samesite="lax",
    )
    return response


@app.get("/register", response_class=HTMLResponse)
async def register_page(request: Request):
    """Show registration page."""
    # Check privacy acceptance
    if not request.cookies.get("privacy_accepted"):
        return RedirectResponse(url="/privacy", status_code=303)
    return templates.TemplateResponse(request, "register.html", {"request": request, "csrf_token": get_csrf_token(request)})


@app.post("/register", response_class=HTMLResponse)
async def register(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    privacy_accepted: bool = Form(...),
    csrf_token: str = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """Handle user registration."""
    if not csrf_token or not validate_csrf_token(csrf_token, request):
        return templates.TemplateResponse(
            request, "register.html",
            {"request": request, "error": "Invalid or missing CSRF token", "csrf_token": get_csrf_token(request)},
            status_code=400,
        )
    
    if not privacy_accepted:
        return templates.TemplateResponse(
            request, "register.html",
            {"request": request, "error": "You must accept the privacy notice to register", "csrf_token": get_csrf_token(request)},
            status_code=400,
        )

    # Validate input
    try:
        user_data = UserRegister(email=email, password=password, privacy_accepted=privacy_accepted)
    except Exception as e:
        return templates.TemplateResponse(
            request, "register.html",
            {"request": request, "error": str(e), "csrf_token": get_csrf_token(request)},
            status_code=400,
        )

    # Check if user exists
    result = await db.execute(select(User).where(User.email == user_data.email))
    if result.scalar_one_or_none():
        return templates.TemplateResponse(
            request, "register.html",
            {"request": request, "error": "Email already registered", "csrf_token": get_csrf_token(request)},
            status_code=400,
        )

    # Create user
    user = User(
        email=user_data.email,
        password_hash=hash_password(user_data.password),
        privacy_accepted_at=datetime.now(timezone.utc),
    )
    db.add(user)
    await db.flush()
    await db.refresh(user)

    # Set session and redirect to dashboard
    response = RedirectResponse(url="/dashboard", status_code=303)
    set_session_cookie(response, user.id)
    response.delete_cookie("privacy_accepted", path="/", httponly=True, secure=settings.environment == "production", samesite="lax")
    return response


@app.get("/login", response_class=HTMLResponse)
async def login_page(request: Request):
    """Show login page."""
    response = templates.TemplateResponse(request, "login.html", {"request": request, "csrf_token": get_csrf_token(request)})
    # Clear session cookie if coming from logout redirect.
    # This handles httpx's behavior of only processing cookies from the final response
    # in a redirect chain when follow_redirects=True.
    referer = request.headers.get("referer", "")
    if referer.endswith("/logout"):
        clear_session_cookie(response)
    return response


@app.post("/login", response_class=HTMLResponse)
async def login(
    request: Request,
    email: str = Form(...),
    password: str = Form(...),
    csrf_token: str = Form(None),
    db: AsyncSession = Depends(get_db),
):
    """Handle user login."""
    if not csrf_token or not validate_csrf_token(csrf_token, request):
        return templates.TemplateResponse(
            request, "login.html",
            {"request": request, "error": "Invalid or missing CSRF token", "csrf_token": get_csrf_token(request)},
            status_code=400,
        )
    
    try:
        login_data = UserLogin(email=email, password=password)
    except Exception as e:
        return templates.TemplateResponse(
            request, "login.html",
            {"request": request, "error": str(e), "csrf_token": get_csrf_token(request)},
            status_code=400,
        )

    result = await db.execute(select(User).where(User.email == login_data.email))
    user = result.scalar_one_or_none()

    if not user or not verify_password(login_data.password, user.password_hash):
        return templates.TemplateResponse(
            request, "login.html",
            {"request": request, "error": "Invalid email or password", "csrf_token": get_csrf_token(request)},
            status_code=401,
        )

    response = RedirectResponse(url="/dashboard", status_code=303)
    set_session_cookie(response, user.id)
    return response


@app.post("/logout", response_class=HTMLResponse)
async def logout(request: Request, csrf_token: str = Form(None)):
    """Handle logout via POST with CSRF protection."""
    if not csrf_token or not validate_csrf_token(csrf_token, request):
        return templates.TemplateResponse(
            request, "login.html",
            {"request": request, "error": "Invalid or missing CSRF token", "csrf_token": get_csrf_token(request)},
            status_code=400,
        )
    # Rotate CSRF token on logout
    rotate_csrf_token(request)
    response = RedirectResponse(url="/login", status_code=303)
    clear_session_cookie(response)
    return response


@app.get("/logout")
async def logout_get():
    """GET /logout not allowed - use POST."""
    raise HTTPException(status_code=405, detail="Method Not Allowed")


@app.get("/dashboard", response_class=HTMLResponse)
async def dashboard(request: Request, user: User = Depends(require_user), db: AsyncSession = Depends(get_db)):
    """Show dashboard with invoices grouped by status."""
    invoices = await get_user_invoices(db, user.id)
    today = date.today()

    upcoming = []
    upcoming_soon = []
    due_today = []
    overdue = []
    paid = []

    for inv in invoices:
        resp = invoice_to_response(inv, today)
        if resp.status == "upcoming":
            upcoming.append(resp)
        elif resp.status == "upcoming_soon":
            upcoming_soon.append(resp)
        elif resp.status == "due_today":
            due_today.append(resp)
        elif resp.status == "overdue":
            overdue.append(resp)
        elif resp.status == "paid":
            paid.append(resp)

    return templates.TemplateResponse(
        request, "dashboard.html",
        {
            "request": request,
            "user": user,
            "upcoming": upcoming,
            "upcoming_soon": upcoming_soon,
            "due_today": due_today,
            "overdue": overdue,
            "paid": paid,
            "today": today,
            "csrf_token": get_csrf_token(request),
        },
    )


@app.get("/invoices/new", response_class=HTMLResponse)
async def new_invoice_page(request: Request, user: User = Depends(require_user)):
    """Show new invoice form."""
    return templates.TemplateResponse(request, "invoice_form.html", {"request": request, "today": date.today().isoformat(), "csrf_token": get_csrf_token(request)})


@app.post("/invoices", response_class=HTMLResponse)
async def create_invoice_route(
    request: Request,
    customer_name: str = Form(""),
    customer_phone: str = Form(""),
    amount: str = Form(""),
    due_date: str = Form(""),
    csrf_token: str = Form(None),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    """Create a new invoice."""
    # Manual validation to return 400 instead of 422
    errors = []
    customer_name = customer_name.strip()
    customer_phone = customer_phone.strip()
    amount = amount.strip()
    due_date = due_date.strip()
    
    if not validate_csrf_token(csrf_token or "", request):
        errors.append("Invalid or missing CSRF token")
    
    if not customer_name:
        errors.append("Customer name is required")
    if not customer_phone:
        errors.append("Phone number is required")
    elif not customer_phone.isdigit():
        errors.append("Phone number must contain only digits (international format, e.g., 919XXXXXXXXX)")
    elif len(customer_phone) < 10:
        errors.append("Phone number must be at least 10 digits")
    if not amount:
        errors.append("Amount is required")
    if not due_date:
        errors.append("Due date is required")
    
    if errors:
        return templates.TemplateResponse(
            request, "invoice_form.html",
            {"request": request, "error": "; ".join(errors), "today": date.today().isoformat(), "csrf_token": get_csrf_token(request)},
            status_code=400,
        )
    
    # Validate amount and due_date format
    try:
        amount_decimal = Decimal(amount)
        if amount_decimal <= 0:
            return templates.TemplateResponse(
                request, "invoice_form.html",
                {"request": request, "error": "Amount must be positive", "today": date.today().isoformat(), "csrf_token": get_csrf_token(request)},
                status_code=400,
            )
        # Round to 2 decimal places
        amount_decimal = amount_decimal.quantize(Decimal("0.01"))
        due_date_obj = date.fromisoformat(due_date)
    except Exception as e:
        return templates.TemplateResponse(
            request, "invoice_form.html",
            {"request": request, "error": str(e), "today": date.today().isoformat(), "csrf_token": get_csrf_token(request)},
            status_code=400,
        )

    await create_invoice(db, user.id, customer_name, customer_phone, amount_decimal, due_date_obj)
    return RedirectResponse(url="/dashboard", status_code=303)


@app.post("/invoices/{invoice_id}/pay", response_class=HTMLResponse)
async def pay_invoice(
    request: Request,
    invoice_id: int,
    csrf_token: str = Form(None),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    """Mark invoice as paid."""
    if not csrf_token or not validate_csrf_token(csrf_token, request):
        return templates.TemplateResponse(
            request, "dashboard.html",
            {"request": request, "error": "Invalid or missing CSRF token", "csrf_token": get_csrf_token(request)},
            status_code=400,
        )
    await mark_invoice_paid(db, user.id, invoice_id)
    return RedirectResponse(url="/dashboard", status_code=303)


@app.get("/account/delete", response_class=HTMLResponse)
async def delete_account_page(request: Request, user: User = Depends(require_user)):
    """Show account deletion confirmation page."""
    return templates.TemplateResponse(request, "delete_account.html", {"request": request, "csrf_token": get_csrf_token(request)})


@app.post("/account/delete", response_class=HTMLResponse)
async def delete_account(
    request: Request,
    confirm: bool = Form(...),
    password: str = Form(...),
    csrf_token: str = Form(None),
    user: User = Depends(require_user),
    db: AsyncSession = Depends(get_db),
):
    """Delete user account and all invoices."""
    if not csrf_token or not validate_csrf_token(csrf_token, request):
        return templates.TemplateResponse(
            request, "delete_account.html",
            {"request": request, "error": "Invalid or missing CSRF token", "csrf_token": get_csrf_token(request)},
            status_code=400,
        )
    
    try:
        delete_data = DeleteAccountConfirm(confirm=confirm, password=password)
    except Exception as e:
        return templates.TemplateResponse(
            request, "delete_account.html",
            {"request": request, "error": str(e), "csrf_token": get_csrf_token(request)},
            status_code=400,
        )

    if not delete_data.confirm:
        return templates.TemplateResponse(
            request, "delete_account.html",
            {"request": request, "error": "You must confirm deletion", "csrf_token": get_csrf_token(request)},
            status_code=400,
        )

    if not verify_password(delete_data.password, user.password_hash):
        return templates.TemplateResponse(
            request, "delete_account.html",
            {"request": request, "error": "Incorrect password", "csrf_token": get_csrf_token(request)},
            status_code=400,
        )

    await delete_user_and_invoices(db, user.id)

    response = RedirectResponse(url="/privacy", status_code=303)
    clear_session_cookie(response)
    return response


@app.get("/health")
async def health_check():
    """Health check endpoint."""
    return {"status": "ok"}


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(app, host=settings.app_host, port=settings.app_port)