# Test Report — Likwid ERP Community

**Date:** 2026-05-07
**Runner:** `python manage.py test core flow spout rise`
**Result:** 86 passed, 0 failed, 0 errors — **ALL PASS**
**Duration:** ~19 s

---

## Summary by App

| App | Tests | Result | Files |
|-----|------:|--------|-------|
| core | 27 | PASS | `core/tests.py` |
| flow | 24 | PASS | `flow/tests.py` |
| spout | 21 | PASS | `spout/tests.py` |
| rise | 14 | PASS | `rise/tests.py` |
| **Total** | **86** | **PASS** | |

---

## core (27 tests)

### UsersignupModelTest (15)
- Parent user creation and password hashing
- `full_name` property
- Sub-user hierarchy — direct, recursive, root-parent resolution
- `add_sub_user()` — confirmed fix (`self.email` not `self.email()`)
- `can_manage_user()`, `sub_user_count()`
- `app_access_list` from comma-separated string and empty string
- `has_app_access` — parent always True, sub-user specific, sub-user All
- `get_app_access_display` — empty → "None", All → "All"
- `can_delete()` — Parent only

### AppAccessMiddlewareTest (6)
- Parent user always passes through
- Sub-user with matching app access passes through
- Sub-user without access → `HttpResponseForbidden` (403)
- `rise.views` module key resolves correctly (was `Rise.views` bug — now fixed)
- Unauthenticated user passes through
- Unknown module (e.g. admin) passes through

### EmailBackendTest (4)
- Correct email + password → authenticated
- Wrong password → None
- Non-existent email → None
- Inactive user → None

### RoleModelTest (2)
- Role creation and `__str__`
- Unique name constraint raises `IntegrityError`

### SubscriptionModelTest (4)
- Active subscription with future end date
- Expired subscription — `is_active()` False, `days_remaining()` 0
- Non-active status (cancelled) — `is_active()` False despite future date
- `total_amount` auto-calculated on save

### AgentSettingsModelTest (1)
- Both agent flags default to False; `sfg_sourcing_mode` defaults to "always_ask"

---

## flow (24 tests)

### CustomerModelTest (4)
- `cust_code` auto-generated with `CLI-{user_id}-` prefix on first save
- Two customers get distinct codes
- Code not regenerated when unrelated field is updated
- `__str__` returns `cust_comname`

### VendorModelTest (4)
- `vend_code` auto-generated with `VEN-{user_id}-` prefix
- Two vendors get distinct codes
- Code preserved on update
- `__str__` returns `vend_comname`

### InvItemModelTest (4)
- `item_code` auto-generated on first save
- Defaults: `current_stock=0`, `method="FIFO"`
- `__str__` contains item name
- Two items get distinct codes

### VendorItemMappingTest (2)
- Mapping created with correct vendor, item, price
- `is_preferred_vendor` defaults to False

### POModelTest (5)
- PO created with UUID primary key
- Line item partial fulfilment (`received < quantity` → `"Partial"`)
- Line item full fulfilment (`received == quantity` → `"Yes"`)
- Line item not received (`received == 0` → `"No"`)
- `item_value` auto-calculated as `quantity × price`

---

## spout (21 tests)

### MachineryModelTest (7)
- Single machine: `daily_capacity = capacity_per_machine`
- Pool machine: `daily_capacity = capacity_per_machine × total_machines_in_pool`
- `get_pool_info` property on pool machine
- `get_pool_info` property on single machine
- `__str__` includes "Pool: N machines" for pools
- `__str__` returns plain name for single machines
- `working_hours_per_day` defaults to 8.00

### ProductionPlanModelTest (4)
- Default `action="Pending"`, `bom_cal="Capacity"`, `prod_type="Made-to-Order"`, `is_scheduled=False`
- UUID primary key generated
- `scheduling_metadata` defaults to `{}`
- `prod_type` can be set to "Made-to-Stock"

### MaintenanceRuleModelTest (4)
- Defaults: `is_active=True`, `is_recurring=True`, `recurrence_type="months"`, `recurrence_interval=3.00`, `maintenance_type="Preventive"`
- `__str__` contains rule name
- Disabled rule stores `is_active=False`
- `usage_based_enabled` defaults to False

### AgentDecisionLogModelTest (2)
- Log created with correct user, trigger, and `created` timestamp
- Multiple logs get distinct PKs (append-only pattern confirmed)

---

## rise (14 tests)

### JackbotEmbedCodeTest (3)
- Embed code uses `LIKWID_BASE_URL` from settings (not hardcoded `likwidai.com`)
- Default base URL (`http://localhost:8000`) applied correctly
- Trailing slash in `LIKWID_BASE_URL` stripped — no `//chatbot` in output

### WebhookEmbedCodeTest (1)
- Webhook embed code uses `LIKWID_BASE_URL`, no `likwidai.com` reference

### IndiaMartWebhookTest (1)
- Webhook created; `__str__` includes "IndiaMART" and username

### LeadCreationTest (3)
- Lead created with all required fields
- `__str__` returns `company_name`
- No auto-assignment created when no `Lead_assign_rule` exists

### LeadAssignmentRoundRobinTest (3)
- First lead assigned to one of the active employees
- Second lead assigned to the other employee (alternates)
- Re-saving an existing lead does not create a duplicate assignment

### LeadAssignmentWorkloadTest (1)
- Three leads distributed across two employees with at most a ±1 difference

### EmployeeModelTest (4)
- `employee_code` auto-generated (10 chars, alphanumeric)
- Two employees get distinct codes
- `emp_status` defaults to "Active"
- `__str__` returns `emp_name`

### EmailCampaignModelTest (2)
- `open_rate`, `click_rate`, `reply_rate` computed correctly from counts
- Zero `sent_count` returns 0 for all rates (no ZeroDivisionError)

---

## Known Warnings (Non-Blocking)

All 86 tests produce `RuntimeWarning: DateTimeField received a naive datetime` for four fields on `Usersignup` (`date_joined`, `last_login`, `created_date`, `modified_date`). These fields use `default=datetime.now` (stdlib, not timezone-aware). The fix is to replace with `default=timezone.now` in `core/models.py`. Flagged as a follow-up — no test failures result.

---

## Coverage Gaps (Not Yet Tested)

| Area | Reason |
|------|--------|
| `flow.indent_service` | Requires Orders + Production_Plan + Inv_Item + Stock_Commitment chain |
| `flow.procurement_functions` | Requires populated inventory + vendor data |
| `spout.scheduling` / `advanced_scheduler` | Requires full Machinery + Production_WF + Orders setup |
| `rise.tasks.fetch_indiamart_leads_task` | Requires mocking external IndiaMART HTTP call |
| `core.signals` | Profile/AccDetails auto-creation on user save |
| Management commands | `audit_product_masters`, `process_maintenance` — need integration harness |
