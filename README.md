# Likwid ERP Community

An open-source, backend-only ERP system built with Django 5, covering order management, inventory, manufacturing, procurement, and CRM in a single installable package.

The system is structured around four Django apps — **Core**, **Flow**, **Spout**, and **Rise** — that share a common database and can be used independently or together depending on your business needs.

---

## Table of Contents

- [Who Is This For](#who-is-this-for)
- [Modules at a Glance](#modules-at-a-glance)
- [Feature Breakdown](#feature-breakdown)
  - [Core — Users, Roles & Company](#core--users-roles--company)
  - [Flow — Orders, Inventory & Procurement](#flow--orders-inventory--procurement)
  - [Spout — Production Planning & Maintenance](#spout--production-planning--maintenance)
  - [Rise — CRM, Leads & Email Campaigns](#rise--crm-leads--email-campaigns)
- [Tech Stack](#tech-stack)
- [Application Setup](#application-setup)
  - [Prerequisites](#prerequisites)
  - [Installation](#installation)
  - [Configuration](#configuration)
  - [Database Setup](#database-setup)
  - [Running the Server](#running-the-server)
  - [Running Celery](#running-celery)
- [Management Commands](#management-commands)
- [Project Structure](#project-structure)
- [Key Design Decisions](#key-design-decisions)

---

## Who Is This For

Likwid ERP Community is suitable for:

- **Small to mid-size manufacturers** who need to track production plans, machine schedules, raw material consumption, and quality at each stage.
- **Trading companies** that manage purchase orders, vendor relationships, inventory batches, and customer deliveries.
- **Sales teams** that handle leads from multiple sources (websites, IndiaMART, TradeIndia, Facebook), run sales funnels, and generate quotations.
- **Developers** who want a well-structured Django ERP foundation to extend with their own frontend, REST API, or integrations.

This repo ships **backend only** — models, admin, signals, tasks, and service logic — with no HTML templates or static assets.

---

## Modules at a Glance

| Module | Primary Domain | Key Entities |
|--------|---------------|-------------|
| **Core** | User management, roles, company | Usersignup, Role, Company_Details, Subscription |
| **Flow** | Orders, inventory, procurement | Orders, Inv_Item, PO, Vendors, Production_Indent |
| **Spout** | Production, machinery, maintenance | Production_Plan, Machinery, MaintenanceRecord, Quality |
| **Rise** | CRM, leads, quotations, campaigns | Leads, Funnel, Quotations, EmailCampaign |

---

## Feature Breakdown

### Core — Users, Roles & Company

**Multi-tenant, hierarchical user model**

The system uses a custom `Usersignup` model (replacing Django's default `User`) that supports a parent–child user hierarchy. A parent account (typically the business owner) creates sub-users (admins, employees) who inherit the parent's data scope.

- **User types**: `Parent`, `Admin`, `Employee`
- **Role-based app access**: Each role defines Boolean flags for `access_flow`, `access_rise`, `access_spout`, allowing fine-grained control over which ERP modules an employee can see.
- **Recursive sub-user lookup**: `get_all_sub_users_recursive()` traverses the full hierarchy, useful for reporting dashboards.
- **Root parent resolution**: Any sub-user can call `get_root_parent()` to find the top-level account, which is the data owner.

**Subscription tracking**

`Subscription` and `PaymentHistory` models track plan status, billing cycle (monthly/annual), per-user pricing, and PayPal transaction IDs. The `is_active()` method and `days_remaining()` property can gate access to paid features.

**Company & industry classification**

`Company_Details` stores the registered entity's legal type, GSTIN, PAN, TAN, logo, and website. The `Primary_Industry → Secondary → Sector` tree lets you classify any business type.

**Agent feature flags**

`AgentSettings` (one per parent account) holds configuration for production and procurement automation: sourcing mode (always make / always buy / agent decides), batch wait windows, production sequencing strategy (FIFO / priority / batch / hybrid), and proactive procurement horizon. These are kept as inert config fields in this community edition.

---

### Flow — Orders, Inventory & Procurement

**Customer & vendor management**

- `Customer` — stores name, contact, GST, and auto-generates a unique customer code (`CLI-{user_id}-{random}`).
- `Vendors` — mirrors customer structure with a reliability `rating_score` and optional `VendorAIProfile` for tracking communication preferences, payment terms, and lead times.
- `VendorItemMapping` — links each vendor to the inventory items they supply, with unit price, MOQ, lead time, reliability score, and a `is_preferred_vendor` flag.

**Inventory management with batch tracking**

`Inv_Item` is the central stock master. Key capabilities:

- **Valuation methods**: FIFO, LIFO, FEFO, Weighted Average — selected per item. `Stock_Usage` enforces the chosen method when consuming batches.
- **Batch tracking**: `Inv_item_batches` records each stock receipt with entry date, expiry date, and price. `BatchWithdrawalRecord` logs exactly which batch quantities were consumed in each usage event.
- **Stock refill**: `Stock_Refill` logs replenishment events and auto-updates `current_stock`.
- **Consumption analytics**: `calculate_average_monthly_consumption()`, `out_of_stock_rate`, `cost_of_carry`, `holding_period`, and `wastage` give visibility into stock health.
- **Multi-store support**: `Inv_Stores` organises stock by physical location; `Stock_Usage` can transfer between stores.

**Bill of Materials (BOM)**

`Master_requirements` defines the BOM for each product master:

- Supports **FIXED** and **VARIABLE** consumption types.
- `wastage_percentage` adjusts the required quantity automatically via `calculate_required_quantity()`.
- `rule_capacity` / `standard_output` enables capacity-based yield calculations.
- Links to production stages (`Production_WF`) for stage-specific material releases.
- `is_critical` flags materials whose absence should block production.
- `semi_finished_prod_master` handles multi-level BOM (semi-finished goods that are themselves produced, not purchased).

**Order lifecycle**

`Orders` represents a manufacturing/fulfillment order. On creation:

1. Delivery date is calculated automatically from workflow TAT.
2. `Order_WF` steps are generated — one per `Workflow` step for the product.
3. `Master_order_requirements` snapshots the BOM requirements for that specific order quantity.
4. `bom_stock_alerts.py` reports any raw material shortfalls immediately.

Order status flows from `Pending → Delivered / Cancelled / Ready`, tracked via `del_status`. TAT adherence is measured by comparing `delivery_date` with `actual_delivery_date`.

**Production Indents — over-production prevention**

`Production_Indent` is the bridge between a sales order and a production plan. Before scheduling production, the indent service calculates:

```
free_stock = total_available_stock − committed_stock − buffer_stock
indent_quantity = order_quantity − free_stock   (floored at 0)
```

If `indent_quantity == 0`, the order is fulfilled from existing stock without triggering production. The `decision_log` JSONField records the full calculation for audit. Indents carry a lifecycle: `Pending → Production Scheduled → In Production → Completed`.

**Stock commitments**

`Stock_Commitment` reserves inventory for a specific order or production plan, preventing the same stock from being allocated twice. Releasing a commitment (`release()`) makes the stock available again.

**Purchase Orders**

`PO` and `PO_Invitem` model the full purchase order workflow with vendor, line items, quantities, pricing, tax, and partial fulfillment tracking. `fulfillment` status auto-updates on `PO_Invitem` save based on `received_quantity`.

**Delivery Orders**

`Delivery_Order` and `Delivery_Order_Item` document outbound shipments, linking back to the originating sales order and customer.

**Procurement data service**

`procurement_functions.py` aggregates low-stock items, pending requirements, and time-bucketed procurement needs (weekly / monthly / quarterly) into a single query set for reporting or manual review.

---

### Spout — Production Planning & Maintenance

**Production workflows and stages**

`Production_WF` defines the stages of manufacturing a product — each step has a name, sequence number, TAT, dependency on a prior stage (`depends_on_stage`), and JSON-configurable auto-start / auto-complete conditions. Quality parameters are attached at the stage level via `Quality_Master`.

**Production plans**

`Production_Plan` is the core scheduling entity:

- Links a product to a machine and sets the planned capacity, unit, and date.
- Supports **Made-to-Order** and **Made-to-Stock** production modes.
- BOM calculation mode: **By Capacity** (how much can we make?) or **By Output** (we need X units, calculate inputs).
- On save, auto-generates `Planning_WF` steps from the product's `Production_WF` template.
- Tracks `is_scheduled`, `estimated_completion_date`, `actual_completion_date`, and machine pool allocation details.

**Machine and capacity management**

`Machinery` tracks industrial equipment with daily capacity, working hours, and pool support (multiple identical machines treated as a group). `Machinery_Product_Mapping` defines which machine can perform which production stage at what efficiency, with `calculate_production_days()` given a target output quantity.

**Multi-machine and advanced scheduling**

`advanced_scheduler.py` integrates:
- Material availability checks before scheduling.
- Semi-finished goods pre-production planning (`semi_finished_planner.py`).
- Multi-machine allocation across pools.
- Sequential stage scheduling with dependency resolution.

**Assign Resources**

`Assign_Resources` links machines and production employees to a planning step. `prod_cost` is auto-calculated from employee hourly rates and the step TAT.

**Production output and quality**

`prod_output` records actual output with batch number, quantity, pack type, and expiry. It triggers usage-based maintenance checks on save.

`Quality_prod_param` stores the measured values for quality parameters at each stage, with a `status` of Passed / Failed / Pending.

**Maintenance management**

Three-layer maintenance system:

| Model | Purpose |
|-------|---------|
| `MaintenanceRule` | Template: recurring maintenance by time interval or production output threshold |
| `MaintenanceRecord` | Actual scheduled task: dates, cost estimates, technician, completion tracking |
| `MachineBreakdown` | Unplanned failures: severity, root cause (14 categories), RCA, cost impact, parts replaced |

`maintenance_service.py` auto-generates `MaintenanceRecord` entries from active `MaintenanceRule` templates based on elapsed time or accumulated output since the last maintenance. The management command `process_maintenance` can be run on a schedule to keep records current.

**Machine spare parts (Machinery BOM)**

`Machinery_BOM` tracks consumable and durable spare parts per machine with current stock (synced from `Inv_Item`), minimum stock, lead times, and life expectancy. The `is_low_stock` property surfaces reorder needs.

**Agent decision log**

`AgentDecisionLog` is an append-only audit trail for automation decisions (production scheduling, procurement recommendations). Each log entry captures the trigger, tool calls, reasoning chain, input state snapshot, and output decisions. This model is kept for future contributors who wish to re-enable agent features.

**Distribution planning**

`Dist_plan` links production plan output to specific customer orders, with quantity, unit, and fulfillment status. This closes the loop between production and delivery.

---

### Rise — CRM, Leads & Email Campaigns

**Lead capture from multiple sources**

`Leads` records prospects with source tagging: Direct, Website, Social, Lead Platform, Reference, or Events. Webhooks and integrations feed leads automatically:

- **`Jackbot`** — embeddable website chatbot that routes enquiries as leads.
- **`IndiaMartWebhook`** — API key-based pull from IndiaMART buy leads (fetched via Celery task `fetch_indiamart_leads_task`, runs on a 24-hour window).
- **`TradeIndiaWebhook`** — TradeIndia marketplace integration.
- **`FacebookToken`** — Facebook page lead capture via page access tokens.

**Automatic lead assignment**

On `Leads.save()`, the system evaluates the `Lead_assign_rule` for that user and distributes the lead to an `Employees` record using one of three strategies:

- **Round-Robin** — next employee in sequence.
- **Work-Load Optimised** — employee with fewest open leads.
- **Performance Optimised** — employee with best conversion rate.

**Sales funnel (4 stages)**

`Funnel` tracks a lead through four sequential actions:

| Stage | Status | Typical Actions |
|-------|--------|----------------|
| A1 | Awareness | Details shared, meeting planned, visit planned |
| A2 | Interest | Followup, discussion |
| A3 | Decision | Negotiation, offer |
| A4 | Purchase | Yes / No, delivery feedback, upsell |

`funnel_status` auto-updates to Awareness / Interest / Decision / Purchase / Retain on save, and syncs the `Assigment` status (New / Open / Closed / Failed).

**Quotations**

`Quotations` links to a lead, customer, sales employee, and optionally a project and variation. `Quote_Item` line items auto-calculate `item_value`, `tax_value`, and `subtotal`. The quotation supports markup percentage, discount percentage, and base cost alongside the standard total/tax/final amounts. Status: Converted / Partial / Pending / Cancelled.

**Notes and reminders**

`Notes` adds prioritised internal commentary to leads. `Reminders` schedules follow-up actions (call, email, meeting, visit, demo) for both leads and customers, with a completion status.

**Support ticketing**

`Support_ticket` captures customer support requests with source (portal / email / phone), type (order status / accounts / new order / other), escalation level, and linkage to the originating order and assigned employee.

**B2B account management**

`Company` stores corporate accounts at the company level (not individual contacts). `Contact` manages unverified leads before they are promoted to `Leads`.

**Email campaigns**

`EmailCampaign` tracks outbound email marketing campaigns end-to-end: type, subject, content, logo, hyperlink, and engagement metrics (sent, opens, clicks, replies). Computed properties `open_rate`, `click_rate`, and `reply_rate` are available directly on the model.

`EmailTemplate` provides reusable templates, with a `is_shared` flag for organisation-wide templates and `increment_usage()` for template popularity tracking.

`EmailTracking` records individual recipient-level open and reply events against a campaign.

---

## Tech Stack

| Layer | Technology |
|-------|-----------|
| Framework | Django 5.0+ |
| API | Django REST Framework |
| Task queue | Celery + Redis |
| Beat scheduler | django-celery-beat (DatabaseScheduler) |
| Default database | SQLite3 |
| PostgreSQL support | psycopg2-binary |
| File storage | Local filesystem (default) / Google Cloud Storage |
| PDF generation | xhtml2pdf, ReportLab |
| Excel export | openpyxl |
| Data analysis | pandas, NumPy, scikit-learn |
| Image processing | Pillow |
| QR codes | qrcode |
| HTTP client | requests |

---

## Application Setup

### Prerequisites

- Python 3.11+
- Redis (required for Celery; `redis-server` or Docker)
- SQLite3 (bundled with Python — no extra install needed)
- `git`

For production use with PostgreSQL, add PostgreSQL 14+ to the above list.

---

### Installation

```bash
# 1. Clone the repository
git clone https://github.com/likwid-erp-community/erp.git
cd erp

# 2. Create and activate a virtual environment
python -m venv .venv
source .venv/bin/activate        # Linux / macOS
.venv\Scripts\activate           # Windows

# 3. Install dependencies
pip install -r requirements.txt
```

---

### Configuration

Copy the example environment file and fill in the values:

```bash
cp .env.example .env
```

Open `.env` and set at minimum:

```env
# Required
SECRET_KEY=your-secret-key-here      # generate with: python -c "from django.core.management.utils import get_random_secret_key; print(get_random_secret_key())"
DEBUG=True                            # set to False in production

# Database — leave blank to use SQLite (db.sqlite3 in the project root, default)
# DATABASE_URL=

# Redis (required for Celery)
REDIS_URL=redis://localhost:6379/0

# Allowed hosts
ALLOWED_HOSTS=localhost,127.0.0.1

# Email sender address
DEFAULT_FROM_EMAIL=no-reply@example.com

# Email backend — console backend is the default (prints to stdout)
# Switch to SMTP for production:
#   EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_BACKEND=django.core.mail.backends.console.EmailBackend
EMAIL_HOST=smtp.example.com
EMAIL_PORT=587
EMAIL_USE_TLS=True
EMAIL_HOST_USER=
EMAIL_HOST_PASSWORD=

# Base URL used to build embed codes for Jackbot / Webhook integrations
# Set to your public domain in production (e.g. https://erp.yourcompany.com)
LIKWID_BASE_URL=http://localhost:8000

# Google Cloud Storage (optional — leave blank to use local media/)
GCS_BUCKET_NAME=
```

**PostgreSQL (optional)**

To switch to PostgreSQL, update `DATABASE_URL`:

```env
DATABASE_URL=postgresql://user:password@localhost:5432/erp_db
```

Then create the database:

```bash
createdb erp_db
```

---

### Database Setup

Run migrations in dependency order:

```bash
python manage.py migrate
```

Create a superuser account:

```bash
python manage.py createsuperuser
```

You will be prompted for a username and password. The superuser is created using the custom `core.Usersignup` model and can log into the Django admin at `/admin/`.

---

### Running the Server

**Development**

```bash
python manage.py runserver
```

The Django admin interface is available at `http://127.0.0.1:8000/admin/`.

**Production (gunicorn)**

```bash
gunicorn erp.wsgi:application --bind 0.0.0.0:8000 --workers 4
```

---

### Running Celery

Celery is required for asynchronous tasks such as IndiaMART lead ingestion and scheduled reminders. Open a separate terminal:

```bash
# Celery worker
celery -A erp worker --loglevel=info

# Celery beat scheduler (in another terminal)
celery -A erp beat --scheduler django_celery_beat.schedulers:DatabaseScheduler --loglevel=info
```

Periodic tasks (e.g., `fetch_indiamart_leads_task`) are managed through the Django admin under **Periodic Tasks** once django-celery-beat is running.

---

## Management Commands

| Command | App | Purpose |
|---------|-----|---------|
| `python manage.py audit_product_masters` | flow | Audits product master records for data integrity issues |
| `python manage.py process_maintenance` | spout | Generates overdue `MaintenanceRecord` entries from active `MaintenanceRule` templates; run this on a cron or Celery beat schedule |

Run `process_maintenance` regularly to keep maintenance schedules current:

```bash
# Example: add to crontab for daily execution
0 6 * * * /path/to/.venv/bin/python /path/to/erp/manage.py process_maintenance
```

---

## Project Structure

```
erp/                          # Django project configuration
├── settings.py               # All settings, env-var driven
├── celery.py                 # Celery application bootstrap
├── urls.py                   # Root URL dispatcher
├── wsgi.py
└── asgi.py

core/                         # User management, roles, company
├── models.py                 # Usersignup, Role, Subscription, Company_Details, AgentSettings
├── backends.py               # Custom authentication backend
├── middleware.py
├── signals.py
├── tokens.py
└── validators.py

flow/                         # Orders, inventory, procurement
├── models.py                 # ~2,300 lines: full order-to-delivery data model
├── indent_service.py         # Production indent calculator (net requirement logic)
├── order_scheduling.py       # Order → production plan integration
├── procurement_functions.py  # Low-stock and requirements aggregation
├── bom_stock_alerts.py       # BOM shortfall detection on order creation
├── material_checker.py       # Real-time material availability checker
├── semi_finished_planner.py  # SFG production planning
├── sfg_validation.py         # SFG BOM validation
└── functions.py              # Shared utilities

spout/                        # Production planning, machinery, maintenance
├── models.py                 # ~2,200 lines: full manufacturing data model
├── scheduling.py             # Core FIFO production scheduler
├── advanced_scheduler.py     # Full order scheduler (multi-stage, multi-machine)
├── multi_machine_scheduler.py# Machine pool allocation
├── stage_scheduler.py        # Sequential stage scheduling
├── plan_pool_override.py     # Manual pool overrides
├── maintenance_service.py    # Maintenance record auto-generation
└── functions.py              # Shared utilities

rise/                         # CRM, leads, quotations, email campaigns
├── models.py                 # ~860 lines: lead-to-customer data model
├── tasks.py                  # Celery tasks (IndiaMART lead ingestion)
├── signals.py                # Lead auto-assignment on creation
└── functions.py              # Shared utilities

manage.py
requirements.txt
.env.example
db.sqlite3                    # Default SQLite database
```

---

## Key Design Decisions

**Custom user model** — `core.Usersignup` is set as `AUTH_USER_MODEL`. Every foreign key referencing users uses `settings.AUTH_USER_MODEL` / `get_user_model()`. Switching to Django's built-in `User` after the first migration is not supported — the custom model is load-bearing for multi-tenancy and role-based access.

**Email-based authentication** — `Usersignup.USERNAME_FIELD` is `email`, not `username`. The custom `core.backends.Emailbackend` is registered first in `AUTHENTICATION_BACKENDS` so that `authenticate(email=..., password=...)` works correctly. Django's default `ModelBackend` is kept as a fallback for admin toolkit compatibility.

**Multi-tenant via parent_user** — Data isolation between tenants is enforced by scoping every query to the `user` field, which resolves to the root parent account. The `get_root_parent()` helper on `Usersignup` resolves the hierarchy in one call.

**Inventory valuation is per-item** — FIFO, LIFO, FEFO, and Weighted Average are set on `Inv_Item.method`. `Stock_Usage.save()` enforces the method automatically when consuming batches, writing detailed `BatchWithdrawalRecord` rows for full traceability.

**Production indents prevent over-production** — The `ProductionIndentService` checks committed stock before creating any production plan, ensuring only the net shortfall quantity enters production. If existing free stock covers the order, no production is triggered.

**Agent models are retained, agent code is excluded** — Models like `AgentDecisionLog`, `ProcurementRecommendation`, `RFQSession`, and `AgentSettings` are present in the schema so the database structure is complete for contributors who wish to re-enable automation features. No agent view, URL, or service code exists in this release.

**Celery beat uses DatabaseScheduler** — Periodic tasks are defined in the Django admin, not hardcoded in `settings.py`. This means no beat schedules run by default; they must be explicitly created after deployment.
