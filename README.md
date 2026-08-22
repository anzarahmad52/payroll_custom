# Payroll Custom

Payroll Custom is an independent Frappe application that extends ERPNext and HRMS payroll with configurable accruals, Saudi employee-benefit workflows, End of Service Benefits (EOSB), and advanced Full and Final (FnF) settlement automation.

The app integrates with standard document lifecycles rather than replacing them. Runtime decisions are driven by employee, company, Salary Component, cost-center, and account configuration; production identifiers and ledger accounts are not embedded as business rules.

> Payroll Custom is not an official Frappe, ERPNext, or HRMS product.

## Overview

The application combines payroll hooks and a narrow Payroll Entry extension, a configurable accrual engine, EOSB calculation and accounting services, and authenticated Draft-only FnF automation. Its design emphasizes lifecycle integration, account safety, source traceability, deterministic reconciliation, and minimal standard-system overrides. It does not modify standard application source files.

## Core features

### Payroll accrual engine

Salary Slip submission can create an Employee Accrual Ledger with Employee Accrual Ledger Detail rows. Processing is controlled by Accrual Settings and an active company-specific Accrual Advance containing Accrual Component rules.

Supported accrual categories are EOS, Vacation, Ticket, Iqama, Medical Insurance, Employer GOSI, and Other. Accrual Formula supports `Fixed Amount`, `Percentage`, and restricted `Expression` modes. Expressions receive a controlled context containing salary values, service duration, contract information, employee attributes, configured benefit amounts, and Salary Component values.

Account resolution uses active Accrual Cost Center Account mappings, with validated component defaults where supported. Expense and liability accounts must belong to the applicable company and satisfy ledger-account checks. Accrual Settings separately control processing, Salary Slip submission integration, Journal Entry creation, automatic submission, duplicate policy, naming, and remarks.

Cancellation follows standard document lifecycle operations: linked accrual Journal Entries are cancelled where applicable and the accrual ledger follows its cancellation path. Process logs record success, failure, and cancellation.

### Salary Slip Journal Entries and Payroll Entry

Optional Salary Slip-wise Journal Entries resolve the employee payroll cost center and company-specific Salary Component accounts. Salary Slip JE Settings and company rules control activation. Submit and cancel hooks use standard accounting lifecycles and fail closed on unsafe account configuration.

The Payroll Entry extension adds safer bulk Salary Slip submission, per-slip failure reporting, and an accrual completion gate. It can skip the standard bulk payroll accrual Journal Entry when slip-wise posting is enabled. Sponsorship Settings can enforce configured eligibility rules during Salary Structure Assignment and Salary Slip processing.

## Employer GOSI accrual

Employer GOSI is configurable rather than a fixed rate in code. Rules can define employee category, effective dates, employer rate, salary ceiling, included Salary Components, formula, and accounts.

At payroll time, the engine selects exactly one active rule for the employee category and effective date, evaluates the configured component base, applies the ceiling, and passes the resulting base and rate to the formula. Missing categories, incomplete rules, invalid accounts, and overlapping rules fail closed. Installed formula templates do not overwrite administrator configuration, and historical ledger amounts are not retrospectively recalculated.

## EOSB — End of Service Benefits

EOSB Calculation has a controlled lifecycle:

```text
Draft -> Calculated -> Approved -> Synced to FnF
                              \
                               -> controlled reset to Calculated
```

The controller validates employee and company scope, dates, termination reason and type, optional Employee Separation, salary configuration, and active-calculation uniqueness. Unsupported or inconsistent termination reasons fail closed. Calendar service is stored as years, months, and days. Approved financial values are frozen until controlled reset.

### Contractual wage basis

EOSB does **not** use prorated final-period Salary Slip earnings as its wage basis. The certified path is:

```text
effective submitted Salary Structure Assignment
        -> active submitted Salary Structure
        -> configured EOSB earning components
        -> evaluated contractual monthly values
        -> EOSB salary
        -> service and entitlement formula
        -> final_eos_amount
```

EOSB Settings must include at least one enabled earning component. Duplicate, disabled, missing, or deduction components are rejected. The effective assignment, structure, component amounts, and final result remain traceable.

### Accounting and FnF synchronization

EOSB Settings configure processing, included Salary Components, optional Journal Entry creation/submission, expense and liability accounts, and the remark template. On approval, an optional true-up Journal Entry records the difference between final EOSB and the approved accrued EOS balance. Account, company, cost center, amount, and template validation occurs before creation; zero adjustments create no entry, and existing linked entries are reused.

An approved calculation can synchronize `final_eos_amount` to a matching Draft FnF. The payable retains its source DocType and document; neither accrued balance nor true-up adjustment replaces the final entitlement. Duplicate or competing sources are rejected. A read-only settlement overview exposes standard FnF rows, allocated assets, accrued EOS details, and recoverable advances without posting accounting.

## Advanced Full and Final settlement

The Full and Final client extension provides:

- **Build Settlement** — discovers sources, reconciles automation-owned rows, invokes standard asset discovery, saves the Draft statement, and returns readiness.
- **Review Settlement Items** — validates and totals the current settlement without mutation.
- **Refresh Settlement** — repeats deterministic source discovery and reconciliation.

| Source | Side | Status |
|---|---|---|
| Withheld Salary Slip net pay | Payable | Supported and certified |
| Approved EOSB Calculation | Payable | Supported and certified |
| Submitted Leave Encashment | Payable | Supported and certified |
| Paid, unclaimed Employee Advance | Receivable | Logic certified; live payment environment-blocked |
| Standard allocated Asset rows | Return/recovery | Implemented; live Asset UAT pending |
| Outstanding Loan | Receivable | Conditional on optional Lending app |

Automation-owned rows are keyed by source DocType and source document. They record component, source, amount, account, status, and an ownership marker. Repeated builds update the same rows, remove stale automation-owned rows, reject duplicates, and preserve unrelated manual rows.

Readiness checks employee/company scope, Employee Separation, payroll cost center, competing active FnF statements, approved EOSB, and pending standard asset returns. Build and Refresh never submit the FnF.

## Final salary and Salary Withholding

Final salary uses standard HRMS Salary Withholding and withheld Salary Slip behavior. Payroll Custom discovers `Withheld` Salary Slips and obtains their account and `net_pay` through the standard HRMS FnF service.

Components configured with **Depends on Payment Days** can be prorated by standard payroll processing for a partial final period. This differs deliberately from EOSB:

- **Final salary:** may be prorated by payment days and component configuration.
- **EOSB wage:** uses contractual monthly values from the effective Salary Structure Assignment and configured EOSB components.

## Leave Encashment integration

```text
submitted Leave Encashment
        -> exactly one submitted Additional Salary
        -> company-specific Salary Component Account
        -> traceable FnF payable
```

The amounts must match and be positive. Missing, duplicate, draft, cancelled, cross-employee, cross-company, or unmapped sources fail closed.

## Employee Advance integration

```text
Employee Advance
        -> standard Payment Entry
        -> unified or legacy advance ledger references
        -> paid / claimed / returned values
        -> recoverable balance
        -> FnF receivable
```

Recoverable value is `paid_amount - claimed_amount - return_amount`; only positive balances from submitted, employee- and company-scoped advances are included. Payroll Custom does not manually assign `paid_amount` or status.

A narrow compatibility layer registers Employee Advance under the hook consumed by installed ERPNext, extends the standard HRMS controller only for unified/legacy ledger reconciliation, and bridges Payment Entry submit/cancel events. Duplicate references reconcile once. Live payment certification is currently blocked by the environment issue documented below.

## Asset and Loan settlement

Build and Refresh call the standard HRMS asset-discovery method. Payroll Custom does not invent asset values or choose depreciation accounts. Owned assets awaiting return block readiness; configured recovery costs contribute to receivables. The integration is implemented and unit-tested, while controlled live Asset UAT remains pending.

Loan discovery runs only when the optional `lending` app and Loan DocType exist. Open submitted employee loans are company-scoped and their positive outstanding balance becomes a receivable. Without Lending, Loan settlement is not applicable.

## Accounting safety

- Build and Refresh require write permission and mutate only Draft FnF statements; Review requires read permission and Guest access is rejected.
- Accounting creation and submission controls are separate.
- Accounts are checked for company, root type, enabled state, and ledger suitability.
- Employee payroll cost center validation is fail-closed.
- Settlement rows retain exact source and account traceability.
- Advance values remain ledger-derived.
- Reconciliation failures participate in normal transaction rollback.
- Cancellation uses standard reversal lifecycles, not deletion-based accounting reversal.

These controls do not replace organization-specific permissions, accounting policy, backups, review, and controlled acceptance testing.

## Idempotency

Build and Refresh identify managed rows by `(reference_document_type, reference_document)`. Reconciliation rejects duplicates, updates matching rows, reuses appropriate empty standard placeholders, creates only missing rows, removes only stale rows bearing the automation marker, and preserves unrelated manual rows. Repeated Refresh with unchanged sources therefore produces the same composition and totals.

## Permissions and security

Verified server-side protections include authenticated FnF methods, standard document permission checks, Draft-only mutation, employee/company consistency, status-scoped source queries, duplicate prevention, and immutable approved EOSB values until controlled reset. Client buttons are convenience controls, not the security boundary.

## Compatibility layer

ERPNext and HRMS v15 installations can differ in advance-payment hook names and ledger references. Payroll Custom supports the unified `advance_payment_doctypes` hook, unified and legacy GL references, Payment Entry submit/cancel reconciliation, and ledger-derived Employee Advance totals.

The standard Payment Entry controller is not overridden. The Employee Advance extension inherits HRMS and changes only the reconciliation boundary. Standard Frappe, ERPNext, and HRMS source files are not modified.

## Architecture

```text
Salary Structure Assignment                 Accrual configuration
             |                                      |
             +--> Salary Slip ----------------------+--> Accrual Ledger
             |         |                                     |
             |         +--> withholding                      +--> optional JE
             |         +--> optional slip JE
             |
             +--> contractual components --> EOSB Calculation --> optional true-up JE
                                                    |
Employee Separation -------------------------------+-------------+
Withheld Salary Slip --------------------------------------------+
Leave Encashment + Additional Salary ----------------------------+--> Draft FnF
Employee Advance + standard ledgers -----------------------------+     |
Optional Loan ---------------------------------------------------+     +--> Review
Standard HRMS Asset allocation ----------------------------------+     +--> Refresh
                                                                       +--> separately
                                                                            authorized lifecycle
```

## FnF settlement flow

```text
Employee Separation
        -> supported source documents
        -> Build Settlement
        -> Review Settlement Items
        -> Refresh / reconcile
        -> Draft Full and Final Statement
        -> separately authorized standard submission/accounting lifecycle
```

## Configuration

- **EOSB Settings:** contractual earning components, processing, true-up controls, accounts, and remark template.
- **Accrual Settings / Accrual Advance:** processing stages and active company component rules.
- **Accrual Cost Center Account:** company, cost center, advance, and accrual-type account mappings.
- **Salary Slip JE Settings:** global and company activation for slip-wise posting.
- **Salary Component accounts:** standard company mappings required by payroll and Leave Encashment.

Validate configuration in a non-operational site before enabling automatic Journal Entry submission.

## Installation

The app requires a compatible Frappe bench with ERPNext and HRMS installed.

```bash
cd frappe-bench
bench get-app https://github.com/anzarahmad52/payroll_custom.git
bench --site <site-name> install-app payroll_custom
bench --site <site-name> migrate
bench --site <site-name> clear-cache
bench restart
```

## Upgrade

Back up the site and review release changes first:

```bash
cd frappe-bench/apps/payroll_custom
git pull --ff-only
cd ../..
bench --site <site-name> migrate
bench --site <site-name> clear-cache
bench restart
```

Use the process-management approach appropriate to the bench environment.

## Testing

Committed tests cover accrual processing, Employer GOSI, Payroll Entry gates, EOSB calculation and lifecycle, FnF automation, permissions, traceability, and Employee Advance compatibility.

From the bench directory:

```bash
test_modules=$(git -C apps/payroll_custom ls-files \
  'payroll_custom/**/test_*.py' | sed 's#/#.#g; s#\.py$##')
./env/bin/python -m unittest ${test_modules}
```

The current committed direct suite contains 222 tests and passes at this revision.

Static validation includes:

```bash
cd apps/payroll_custom
python3 -m compileall -q payroll_custom
git diff --check
```

JavaScript and DocType JSON should also be parsed with their respective runtimes. See the certification table for this revision's reproduced result.

## Repository safety and configuration discipline

Production runtime code contains no employee-specific rules, company-specific business decisions, UAT document identifiers, or production account-number constants. Accounts, components, rates, ceilings, dates, and scope come from configuration and standard transaction context. Fixtures and tests may contain synthetic values.

## Current certification status

| Capability | Status |
|---|---|
| EOSB core and lifecycle | PASS |
| Contractual EOSB wage basis | PASS |
| EOSB to Draft FnF | PASS |
| Final salary proration integration | PASS |
| Salary withholding integration | PASS |
| Leave Encashment integration | PASS |
| Multi-source Salary/EOSB/Leave | PASS |
| Employee Advance logic | PASS |
| Employee Advance live payment lifecycle | BLOCKED — environment schema alignment |
| Standard Asset integration | IMPLEMENTED — live UAT pending |
| Loan settlement | OPTIONAL — requires Lending |
| FnF idempotency and traceability | PASS |
| Server-side permission tests | PASS |
| Authenticated browser UAT | PENDING |
| EOSB live accounting UAT | PENDING |
| Production readiness | NOT DECLARED |

## Known environment compatibility issue

One target environment exposed a version/schema mismatch during controlled Employee Advance Payment Entry certification. Installed ERPNext expected unified GL reference fields named `advance_voucher_type` and `advance_voucher_no`, while the live GL Entry database table did not contain them.

The transaction rolled back safely; Payroll Custom did not fabricate ledger state or manually update the advance. Live payment certification remains blocked for an affected environment until administrators complete proper Frappe/ERPNext/HRMS version and schema alignment through supported migration procedures. Database columns must not be added manually.

## License

This project is distributed under the terms in [license.txt](license.txt).
