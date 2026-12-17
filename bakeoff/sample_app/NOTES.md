# Notes: Decisions and Open Questions

## Decisions Made

### 1. Framework Choice: FastAPI
**Decision**: Used FastAPI over Flask.
**Reason**: Better async support, automatic OpenAPI docs, type safety with Pydantic, and excellent performance. Well-suited for the async PostgreSQL driver (asyncpg).

### 2. Session Management: Signed Cookies (itsdangerous)
**Decision**: Used timestamp-signed cookies instead of server-side sessions or JWT.
**Reason**: 
- No server-side session store needed (simpler, stateless)
- Automatic expiry via `max_age` parameter
- Tamper-proof via HMAC signing
- Works well with Render's free tier (no Redis needed)

### 3. Database: PostgreSQL with asyncpg
**Decision**: Used async SQLAlchemy 2.0 with asyncpg driver.
**Reason**: 
- Required by PRD (external PostgreSQL)
- asyncpg is the fastest PostgreSQL driver for Python
- SQLAlchemy 2.0 provides modern async API
- Compatible with Supabase free tier

### 4. WhatsApp Message Templates
**Decision**: Used two templates as specified in PRD:
- Due today: `रुपए में पेमेंट री ₹{amount}` (Hindi)
- Overdue: `Your payment of ₹{amount} is {days} days overdue` (English)
**Reason**: PRD explicitly specified these exact templates. Percent-encoded via `urllib.parse.quote()`.

### 5. Phone Number Validation
**Decision**: Digits only, international format (e.g., `919XXXXXXXXX`), minimum 10 digits.
**Reason**: PRD specifies "digits only, international format, e.g., 919XXXXXXXXX". No leading `+`, no spaces, no dashes.

### 6. Status Computation: On-demand
**Decision**: Status computed on each dashboard request (no background scheduler).
**Reason**: PRD explicitly states "Compute status on each dashboard request; no background scheduler."

### 7. Color Coding
**Decision**: 
- Green: > 7 days until due
- Yellow: 1-7 days until due (inclusive)
- Red: Due today (0 days) or overdue (< 0 days)
**Reason**: PRD specifies "green (> 7 days), yellow (≤ 7 days), red (due today or overdue)".

### 8. Paid Invoices
**Decision**: Marking as paid sets `paid_flag=true` and hides from active lists (but retains in DB).
**Reason**: PRD says "the invoice disappears from the active list" and "persists paid_flag=true".

### 9. Account Deletion
**Decision**: Cascading delete via FK (`ondelete='CASCADE'`). User record and all invoices removed in single transaction.
**Reason**: PRD requires "the system removes the user record and all associated invoices".

### 10. Privacy Notice Acceptance
**Decision**: Separate page with checkbox; sets a temporary cookie (`privacy_accepted`) that gates registration.
**Reason**: PRD requires "privacy-notice page before registration" with "Continue button that leads to registration".

### 11. Local Development: Docker Compose
**Decision**: PostgreSQL in container mirroring production schema.
**Reason**: PRD specifies "Local development: PostgreSQL instance (Docker-compose) mirroring production schema".

### 12. Migrations: Alembic
**Decision**: Alembic for schema management.
**Reason**: PRD explicitly mentions "schema managed with Alembic migrations".

### 13. Password Hashing: bcrypt
**Decision**: bcrypt via passlib.
**Reason**: PRD specifies "store bcrypt hash".

## Open Questions / Unverified Assumptions

### 1. Supabase Free Tier Reliability
**Assumption**: Supabase free tier provides encryption, backup, and uptime sufficient for DPDP compliance.
**Unverified**: Actual uptime guarantees, backup frequency, and encryption implementation details.
**Action**: Monitor and document actual behavior.

### 2. WhatsApp `wa.me` Percent-Encoding
**Assumption**: WhatsApp `wa.me` accepts fully percent-encoded text including the rupee symbol (₹).
**Unverified**: Whether all WhatsApp clients (Android, iOS, Web, Desktop) correctly decode percent-encoded Unicode.
**Action**: Test across platforms; fallback to ASCII if issues arise.

### 3. Phone Number Format Compliance
**Assumption**: Shopkeepers will reliably enter phone numbers as digits only without a leading "+".
**Unverified**: User behavior; potential for input errors.
**Action**: Frontend validation + clear placeholder/example; consider adding auto-formatting.

### 4. Render Sleep Latency
**Assumption**: Render sleep latency will not cause the dashboard to show stale status beyond the 30-minute tolerance.
**Unverified**: Actual cold-start time on Render free tier.
**Action**: Monitor; status is computed on-request so data is always fresh once app wakes.

### 5. Customer Consent Verification
**Assumption**: Customers have given prior consent; the app does not verify it.
**Unverified**: Legal requirement under DPDP 2023 for explicit consent records.
**Action**: Document as known limitation; UI shows reminder but cannot enforce.

### 6. DPDP 2023 Cross-Border Transfer
**Assumption**: Data stored outside India satisfies DPDP 2023 cross-border transfer requirements when the shopkeeper consents.
**Unverified**: Legal interpretation; may require explicit user consent for cross-border transfer.
**Action**: Add explicit consent checkbox for cross-border transfer in privacy notice.

### 7. Supabase Project Pausing
**Assumption**: Free Supabase projects may pause after about a week of inactivity; the MVP will show an error page prompting the shopkeeper to restart the project or contact support.
**Unverified**: Exact pause policy and recovery process.
**Action**: Implement graceful error handling for DB connection failures.

### 8. Rate Limits
**Assumption**: Free external DB does not impose per-request rate limits that would break normal use (< 20 requests/min).
**Unverified**: Supabase free tier rate limits.
**Action**: Monitor; implement connection pooling if needed.

### 9. Data Fiduciary Determination
**Assumption**: Legal clarification is needed to determine whether the shopkeeper or this service is the "Data Fiduciary" for customer phone numbers under DPDP 2023.
**Unverified**: Legal classification.
**Action**: Consult legal counsel; document assumption.

### 10. No Automated Notifications
**Assumption**: No automated notification exists, so the shopkeeper must remember to open the dashboard each day; this is a known product weakness to be tested.
**Unverified**: User behavior impact on reminder timeliness.
**Action**: Document as known limitation; consider future enhancement (e.g., email digest).

### 11. Paid Invoice Retention
**Assumption**: Invoices are deleted 12 months after being marked paid; the shopkeeper may delete them earlier via account deletion.
**Unverified**: Automatic cleanup not implemented in MVP (no scheduler).
**Action**: Document as manual process; add management command for cleanup in future.

### 12. Account Deletion Timeline
**Assumption**: Account deletion triggers purge of all related records within a reasonable period (assumed 30 days).
**Unverified**: Actual deletion is immediate via cascade; "30 days" is a policy statement.
**Action**: Update privacy notice if policy changes.

### 13. Hindi Text Encoding
**Assumption**: The Hindi text `रुपए में पेमेंट री` is appropriate for the target audience.
**Unverified**: Regional language preferences; may need localization.
**Action**: Consider making message template configurable.

## Testing Decisions

### 1. In-Memory Database for Tests
**Decision**: Use SQLite in-memory database for pytest tests.
**Reason**: PRD requires "Tests must not need a running database or any external service; use fakes or an in-memory database."

### 2. Test Coverage
**Decision**: Tests cover all acceptance criteria from PRD:
- Privacy notice, registration, login, logout
- Invalid login rejection
- Invoice form validation (missing fields, invalid phone)
- Dashboard color coding
- WhatsApp link generation (due today, overdue)
- Mark as paid functionality
- Account deletion cascade

### 3. Async Test Support
**Decision**: Use pytest-asyncio for async test functions.
**Reason**: FastAPI and SQLAlchemy are async; tests need async support.

## Future Considerations

1. **Rate limiting** on auth endpoints
2. **CSRF protection** for forms
3. **Content Security Policy** headers
4. **Automated paid invoice cleanup** (cron job or scheduled task)
5. **Export data** functionality (GDPR/DPDP access request)
6. **Multi-language support** for WhatsApp templates
7. **Dashboard pagination** for large invoice lists
8. **Search/filter** on dashboard