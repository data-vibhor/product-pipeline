## Overview
A lightweight web app lets a small-shop owner record credit invoices and, on the due date, view a dashboard with a click-to-chat WhatsApp `wa.me` link that contains a pre-filled reminder. The shopkeeper sends the reminder manually from their personal WhatsApp account.

## Goals
- Manual WhatsApp reminders only; no paid or automated messaging service.  
- Store invoice data in a free external PostgreSQL database that survives host restarts.  
- Simple email-password login, a privacy-notice page before registration, and a colour-coded dashboard for upcoming, due, and overdue invoices.  
- Stack limited to Python 3.12 with Flask or FastAPI, PostgreSQL for development and production, and Render’s free tier.

## Non-goals
- Automatic WhatsApp sending or use of the WhatsApp Business API.  
- Payment-gateway integration or full accounting features.  
- Multi-user collaboration, role-based access, or enterprise-level security.  
- Any paid third-party service, including per-message fees.

## Users and use cases
| User | Use case |
|------|----------|
| Shopkeeper | View privacy notice, register, log in, add a credit invoice (customer name, phone, amount, due date). |
| Shopkeeper | Open dashboard, see invoices grouped by status (up-coming, due today, overdue). |
| Shopkeeper | Click the `wa.me` link for a due-today or overdue invoice; WhatsApp opens with a percent-encoded message. |
| Shopkeeper | Mark an invoice as paid. |
| Shopkeeper | Delete the account, causing all their invoices to be removed. |

## Functional requirements
1. **Account registration** - Collect email and password, store bcrypt hash, require acceptance of the privacy notice.  
2. **Privacy-notice page** - Show a concise notice with a “Continue” button that leads to registration.  
3. **User authentication** - Email-password login with signed-cookie session; reject wrong credentials.  
4. **Account deletion** - Authenticated user can delete their account; the system removes the user record and all associated invoices.  
5. **Invoice create form** - Collect customer name, phone (digits only, international format, e.g., 919XXXXXXXXX), amount (two decimals), due date; reject empty fields or invalid phone format.  
6. **Invoice storage** - Persist invoices in the external PostgreSQL DB with fields: id, user_id, name, phone, amount, due_date, created_at, paid_flag.  
7. **Dashboard view** - List user invoices sorted by due date; colour-code rows: green (> 7 days), yellow (≤ 7 days), red (due today or overdue).  
8. **Status computation** - Compute status on each dashboard request; no background scheduler.  
9. **WhatsApp link generation** -  
   - Due-today: `https://wa.me/<phone>?text=<encoded>`; text: Your payment of ₹<amount> is due today.
   - Overdue: same base URL, text includes “Your payment of ₹<amount> is <N> days overdue”, fully percent-encoded.  
10. **Mark as paid** - Button sets `paid_flag=true`; the invoice disappears from the active list.  
11. **Logout** - End session and redirect to login.

## Acceptance criteria
- User can view the privacy notice, accept it, register, log in, and log out; wrong password denies login.  
- Invoice form rejects missing fields or any phone number containing non-digit characters.  
- Dashboard shows newly added invoices with correct colour based on due date.  
- Due-today invoice displays a functional `wa.me` link that opens WhatsApp with the exact percent-encoded text.  
- Overdue invoice displays a functional `wa.me` link whose text includes the correct number of days overdue and is fully percent-encoded.  
- “Mark as paid” removes the invoice from the active list and persists `paid_flag=true`.  
- Account deletion removes the user record and all of that user’s invoices from the DB.

## Data and privacy
- **Collected data**: shopkeeper email (login), customer name, customer phone (digits only, international), invoice amount, due date.  
- **Source**: entered by the shopkeeper via the UI.  
- **Purpose**: enable tracking of credit and manual WhatsApp reminders.  
- **Storage**: external free PostgreSQL instance (e.g., Supabase) hosted outside India; provider states data is encrypted at rest.  
- **Assumption**: invoices are deleted 12 months after being marked paid; the shopkeeper may delete them earlier via account deletion.  
- **Consent**: shopkeeper must obtain explicit consent from each customer before storing their phone number; the UI shows a reminder but does not enforce proof.  
- **Deletion**: account deletion triggers purge of all related records within a reasonable period (assumed 30 days).  
- **DPDP 2023 duties**: provide a privacy notice, honor data-access requests, and comply with deletion requests as described.

## Technical approach
- **Framework**: FastAPI (or Flask) on Render’s free tier; container sleeps when idle, acceptable for occasional use.  
- **Database**: Free-tier Supabase PostgreSQL accessed via standard connection string in environment variables; schema managed with Alembic migrations.  
- **Local development**: PostgreSQL instance (Docker-compose) mirroring production schema; migrations applied with Alembic.  
- **Authentication**: bcrypt-hashed passwords, sessions via signed cookies.  
- **Front-end**: Server-rendered Jinja2 templates; minimal JavaScript for HTML5 date picker.  
- **Scheduling**: None; status computed on each request.  
- **Deployment**: Dockerfile builds the app; Render runs the container.

## Risks and open questions
- Assumption: Supabase free tier provides encryption, backup, and uptime sufficient for DPDP compliance.  
- Assumption: WhatsApp `wa.me` accepts fully percent-encoded text, including the rupee symbol.  
- Assumption: Shopkeepers will reliably enter phone numbers as digits only without a leading “+”.  
- Assumption: Render sleep latency will not cause the dashboard to show stale status beyond the 30-minute tolerance.  
- Assumption: Customers have given prior consent; the app does not verify it.  
- Assumption: Data stored outside India satisfies DPDP 2023 cross-border transfer requirements when the shopkeeper consents.  
- Assumption: Free Supabase projects may pause after about a week of inactivity; the MVP will show an error page prompting the shopkeeper to restart the project or contact support.  
- Assumption: The free external DB does not impose per-request rate limits that would break normal use (< 20 requests/min).  
- Assumption: Legal clarification is needed to determine whether the shopkeeper or this service is the “Data Fiduciary” for customer phone numbers under DPDP 2023.  
- Assumption: No automated notification exists, so the shopkeeper must remember to open the dashboard each day; this is a known product weakness to be tested.

## Milestones
1. **Week 1 - Core scaffolding**  
   - Set up FastAPI project, Dockerfile, and Render deployment.  
   - Implement privacy-notice page, registration flow, and email-password login with session handling.  
   - Create PostgreSQL schema locally and migrate to Supabase.  

2. **Week 2 - Invoice management**  
   - Build invoice form with digit-only phone validation.  
   - Implement dashboard with colour-coded status, due-today and overdue WhatsApp link generation, and “Mark as paid”.  
   - Add account-deletion endpoint that removes user and all invoices.  

3. **Week 3 - Compliance and polish**  
   - Add consent reminder, account-deletion confirmation UI, and DPDP 2023 checklist (privacy notice, data access, deletion).  
   - Test Supabase pause behavior, fix any Render sleep issues, and prepare release notes.
