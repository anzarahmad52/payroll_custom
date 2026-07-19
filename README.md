# Payroll Custom

Payroll Custom is a Frappe/ERPNext app that extends HRMS payroll flows for:

- salary slip wise Journal Entry posting
- accrual ledger + accrual JE processing
- payroll-entry bulk submission hardening
- sponsorship-based payroll controls
- formula-driven accrual calculations with employee-based variables

The app is designed to stay compatible with ERPNext/Frappe v15 style architecture while avoiding direct core rewrites.

## Compatibility

- Frappe Framework: v15
- ERPNext: v15
- HRMS: compatible with HRMS payroll doctype structure (fallback imports included where applicable)

## Core Architecture

### 1) Payroll Entry Override

File: payroll_custom/payroll/override_payroll_entry.py

`CustomPayrollEntry` extends the Payroll Entry server controller and adds:

- safe bulk Salary Slip submission handling with savepoints
- explicit accrual validation after each Salary Slip submit
- robust per-slip failure collection and status reporting
- fallback employee loading for already-payrolled periods (non-blocking UX)
- optional sponsorship-based employee exclusion
- conditional skip of standard bulk accrual JE when slip-wise JE is enabled

Key functions:

- `submit_salary_slips_for_employees_custom(payroll_entry_name, salary_slips, publish_progress=True)`
- `CustomPayrollEntry.fill_employee_details()`
- `CustomPayrollEntry.submit_salary_slips()`
- `CustomPayrollEntry.make_accrual_jv_entry(submitted_salary_slips=None)`
- `is_slip_wise_je_enabled_for_company(company)`

### 2) Salary Slip Wise Journal Entry

File: payroll_custom/payroll/slip_je.py

On Salary Slip submit/cancel, this module creates/reverses employee-level Journal Entries.

Highlights:

- strict employee payroll cost center resolution
- strict salary component account mapping per cost center
- account safety validation (non-group, non-stock)
- voucher type set to `Payroll Entry`

Key functions:

- `create_salary_slip_journal_entry(doc, method=None)`
- `cancel_salary_slip_journal_entry(doc, method=None)`

### 3) Accrual Engine and Accrual Journal Entry

File: payroll_custom/payroll_custom/utils/accrual.py

Implements accrual posting workflow driven by Accrual Advance and Accrual Formula.

Flow:

1. Salary Slip submit triggers `process_salary_slip_accrual`.
2. Employee Accrual Ledger is created (idempotent check included).
3. Accrual details are evaluated from formula expressions.
4. Accrual JE is created with voucher type `Accrual Entry`.
5. Process log is recorded for success/failure/cancel paths.

Key formula variables available to `safe_eval` include:

- `full_salary`, `eos_salary`, `gross_salary`, `net_pay`, `base_salary`
- `service_years`, `service_months`, `service_days`
- `contract_years` (from employee `custom_tunover_of_contract`)
- `nationality` (from employee `custom_nationality`)
- `ticket_amount`, `iqama_amount`, `medical_amount`

Key functions:

- `process_salary_slip_accrual(doc, method=None)`
- `create_employee_accrual_ledger(salary_slip, accrual_advance)`
- `calculate_accruals(ledger, salary_slip, accrual_advance)`
- `get_formula_amount(formula_name, salary_slip)`
- `get_accrual_accounts(...)`
- `create_accrual_journal_entry(ledger)`
- `cancel_salary_slip_accrual(doc, method=None)`
- `create_accrual_process_log(...)`

### 4) Sponsorship Validation Controls

File: payroll_custom/payroll_custom/utils/sponsorship.py

Adds blocking rules for supplier-sponsored employees when enabled from Sponsorship Settings.

Key functions:

- `validate_salary_structure_assignment(doc, method=None)`
- `validate_salary_slip(doc, method=None)`

### 5) Dashboard Extension

File: payroll_custom/payroll_custom/overrides/dashboard_overrides.py

Extends Payroll Entry connections to include Employee Accrual Ledger when field availability supports it.

Key function:

- `get_dashboard_for_payroll_entry(data)`

### 6) Voucher Type Metadata Extension

File: payroll_custom/payroll_custom/utils/journal_entry.py

Ensures Journal Entry `voucher_type` options include:

- `Payroll Entry`
- `Accrual Entry`

Key function:

- `ensure_journal_entry_voucher_types()`

## Hook Map

File: payroll_custom/hooks.py

### Controller Overrides

- `override_doctype_class`
	- Payroll Entry -> `payroll_custom.payroll.override_payroll_entry.CustomPayrollEntry`

### Dashboard Overrides

- `override_doctype_dashboards`
	- Payroll Entry -> `payroll_custom.payroll_custom.overrides.dashboard_overrides.get_dashboard_for_payroll_entry`

### Salary Slip Events

- `before_insert`
	- `payroll_custom.payroll_custom.utils.sponsorship.validate_salary_slip`
- `on_submit`
	- `payroll_custom.payroll.slip_je.create_salary_slip_journal_entry`
	- `payroll_custom.payroll_custom.utils.accrual.process_salary_slip_accrual`
- `on_cancel`
	- `payroll_custom.payroll.slip_je.cancel_salary_slip_journal_entry`
	- `payroll_custom.payroll_custom.utils.accrual.cancel_salary_slip_accrual`

### Salary Structure Assignment Events

- `validate`
	- `payroll_custom.payroll_custom.utils.sponsorship.validate_salary_structure_assignment`

### Install/Migrate Hooks

- `after_install`
	- `payroll_custom.payroll_custom.utils.journal_entry.ensure_journal_entry_voucher_types`
- `after_migrate`
	- `payroll_custom.payroll_custom.utils.journal_entry.ensure_journal_entry_voucher_types`

## Main DocTypes in this App

- Accrual Advance
- Accrual Component
- Accrual Cost Center Account
- Accrual Formula
- Accrual Process Log
- Accrual Settings
- Employee Accrual Ledger
- Employee Accrual Ledger Detail
- EOSB Calculation
- EOSB Salary Component
- EOSB Settings
- Salary Component Cost Center Account
- Salary Slip JE Company Rule
- Salary Slip JE Settings
- Sponsorship Settings

## Installation

From your bench:

```bash
bench get-app https://github.com/anzarahmad52/payroll_custom.git
bench --site <your-site> install-app payroll_custom
bench --site <your-site> migrate
bench --site <your-site> clear-cache
```

## Development Validation

Recommended checks:

```bash
cd apps/payroll_custom
python3 -m compileall payroll_custom
```

And from bench root, validate app imports if needed:

```bash
./env/bin/python - <<'PY'
import sys
sys.path.insert(0, 'apps')
import payroll_custom.hooks
import payroll_custom.payroll.override_payroll_entry
import payroll_custom.payroll_custom.utils.accrual
print('imports_ok')
PY
```

## Notes

- Keep formula expressions business-focused inside Accrual Formula documents.
- Keep app-level logic idempotent for submit/cancel flows.
- Avoid direct edits in ERPNext/HRMS core when extending payroll behavior.

## License

MIT