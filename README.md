# Payroll Custom

Payroll Custom is an independent Frappe application that extends ERPNext and HRMS payroll with configurable accruals, Saudi employee-benefit workflows, End of Service Benefits (EOSB), and advanced Full and Final (FnF) settlement automation.

The app integrates with standard document lifecycles rather than replacing them. Runtime decisions are driven by employee, company, Salary Component, cost-center, and account configuration; production identifiers and ledger accounts are not embedded as business rules.

> Payroll Custom is not an official Frappe, ERPNext, or HRMS product.

## Table of contents

- **Business overview:** [Why this app exists](#why-this-app-exists), [Business benefits](#business-benefits), [How the system works](#how-the-system-works)
- **Core payroll and accrual:** [Employee Accrual Engine](#employee-accrual-engine), [Employer GOSI](#employer-gosi-accrual), [Salary Slip accounting](#salary-slip-accounting), [Monthly operating cycle](#monthly-operating-cycle)
- **Employee exit and FnF:** [EOSB](#eosb--end-of-service-benefits), [Advanced FnF](#advanced-full-and-final-settlement), [Final salary](#final-salary-and-salary-withholding), [Leave Encashment](#leave-encashment-integration), [Employee Advance](#employee-advance-integration), [Asset and Loan](#asset-and-loan-settlement)
- **Controls and accounting:** [Accounting safety](#accounting-safety), [Business control matrix](#business-control-matrix), [Responsibilities](#hr-finance-and-system-responsibilities), [Idempotency](#idempotency)
- **Administration:** [Configuration](#configuration-reference), [Installation](#installation), [Upgrade](#upgrade), [Status](#current-certification-status)
- **Technical reference:** [Permissions](#permissions-and-security), [Compatibility](#compatibility-layer), [Architecture](#technical-architecture), [Testing](#testing)

## Why this app exists

Payroll creates more than a monthly net salary. Employee benefit obligations build throughout employment, while separation requires HR and Finance to reconcile salary, EOSB, leave, advances, assets, and sometimes loans. When these calculations live in spreadsheets or disconnected entries, organizations face inconsistent allocations, missing liabilities, duplicate settlement rows, weak traceability, and difficult reversals.

Payroll Custom turns those activities into configuration-driven Frappe documents and controlled lifecycle events. It connects submitted payroll to employee-level benefit ledgers, lets Finance allocate expense and liability by payroll cost center, calculates final EOSB from contractual wage data, and assembles source-linked FnF payables and recoveries without automatically submitting the final settlement.

Management gains a clearer employee-level record of recognized benefits and a more consistent bridge between HR source documents and Finance entries. Automation reduces repetitive calculation and reconciliation work while fail-closed validation stops processing when essential configuration is missing or ambiguous.

## Business benefits

| Business area | Without controlled automation | With Payroll Custom | Benefit |
|---|---|---|---|
| Monthly employee accruals | Benefits may be calculated separately from payroll | Salary Slip submission can create employee and component detail ledgers | Better visibility and repeatability |
| EOS liability | Estimates and final entitlement may be confused | Monthly EOS accrual and final EOSB calculation remain distinct and traceable | Clearer provision-to-settlement process |
| Vacation, ticket, Iqama, and medical provisions | Manual schedules may use inconsistent bases | Configured categories, formulas, and accounts run with payroll | Consistent calculation and allocation |
| Employer GOSI | Rates, ceilings, and eligibility may be applied manually | Date- and category-scoped rules calculate employer accrual | Reduced manual contribution work |
| Cost-center accounting | Expense may be posted to broad defaults | Employee payroll cost center selects configured mappings | More useful departmental allocation |
| Salary accounting | Bulk payroll entry may obscure employee-level posting | Optional submitted JE per Salary Slip | Employee-level accounting traceability |
| Final salary | Partial periods can be manually recomputed | Standard payment-day proration and withholding feed FnF | Controlled final-pay source |
| Leave Encashment | Leave value may be detached from payroll accounts | Submitted leave and Additional Salary feed a traceable payable | HR-to-Finance linkage |
| Employee Advances | Unpaid or settled advances may be deducted incorrectly | Only positive ledger-derived recoverable balances enter FnF | More accurate employee recovery |
| Full and Final settlement | Sources may be copied and duplicated manually | Build, Review, and Refresh reconcile source-owned rows | Reduced duplicate settlement risk |
| Reversal and cancellation | Corrections may erase accounting history | Standard submit/cancel lifecycles are used | Better audit trail |
| Audit control | Totals may lack document provenance | Automated settlement rows retain source and account | Easier reconciliation and review |

## How the system works

```text
Employee and payroll master data
              |
              v
       Salary and Payroll
              |
              v
   Monthly Benefit Accruals
              |
              v
   Employee Accrual Ledger
              |
              v
 Finance Expense / Liability
              |
              v
     Employee Separation
              |
              v
 EOSB + Final Salary + Leave + Recoveries
              |
              v
      Draft Full & Final
              |
              v
 Separately authorized accounting/payment lifecycle
```

During employment, submitted Salary Slips can recognize configured benefit amounts and link them to employee-level ledgers and optional accounting. At separation, the app calculates actual EOSB and reconciles eligible HR and payroll sources into a Draft FnF. HR and Finance review the sources and totals before any separately authorized submission or payment.

## Overview

The application combines payroll hooks and a narrow Payroll Entry extension, a configurable accrual engine, EOSB calculation and accounting services, and authenticated Draft-only FnF automation. Its design emphasizes lifecycle integration, account safety, source traceability, deterministic reconciliation, and minimal standard-system overrides. It does not modify standard application source files.

# Employee Accrual Engine

The accrual engine recognizes employee-benefit obligations alongside payroll. It answers a Finance question that net salary alone cannot: **what benefit amount was calculated for this employee and payroll source, and where should its expense and liability be recorded?**

### Accrual documents

| Document | Purpose | Important relationship |
|---|---|---|
| Accrual Settings | Global processing and JE controls | Read by Salary Slip submit and JE creation |
| Accrual Advance | Active company accrual plan | Contains Accrual Component rows |
| Accrual Component | Category, formula, defaults, and GOSI rule data | Evaluated for each eligible plan |
| Accrual Formula | Calculation expression and descriptive metadata | Referenced by a component |
| Accrual Cost Center Account | Company/cost-center/category account mapping | Overrides component account defaults when matched |
| Employee Accrual Ledger | Employee and payroll-period accrual header | Links Salary Slip, Payroll Entry, plan, total, and JE |
| Employee Accrual Ledger Detail | Category-level calculated result | Stores formula, amount, expense, liability, and remarks |
| Accrual Process Log | Operational result | Records Success, Failed, or Cancelled processing |

### Accrual process flow

```text
Submitted Salary Slip
        -> on_submit hook
        -> Accrual Settings enabled checks
        -> active Accrual Advance for Salary Slip company
        -> duplicate ledger check by employee + Salary Slip + plan
        -> active component selection
        -> formula evaluation
        -> employee payroll cost center
        -> cost-center mapping or component account defaults
        -> Employee Accrual Ledger and detail rows
        -> optional Draft or Submitted Journal Entry
        -> Accrual Process Log
```

### Exact trigger conditions

Accrual processing runs from the Salary Slip `on_submit` event only when both `Enable Accrual Processing` and `Create On Salary Slip Submit` are enabled. It loads active Accrual Advance records for the Salary Slip company. Each plan is processed once for the employee, Salary Slip, and Accrual Advance identity; an existing ledger is reused.

Only active component rows are calculated. Employer GOSI rows receive additional category and effective-date selection. The formula, employee, salary values, payroll cost center, and accounts must resolve sufficiently for the selected path; an error is logged and re-raised so submission does not silently succeed with missing accrual data. The custom Payroll Entry submit service additionally verifies that a required ledger exists after each Salary Slip submission and uses per-slip savepoints for failure isolation.

There is no active scheduled accrual hook in the committed application. The production trigger is Salary Slip submission or the Payroll Entry flow that submits those slips.

### Formula behavior

The Accrual Formula master exposes `Expression`, `Fixed Amount`, and `Percentage` metadata options. The current production calculation path evaluates `formula_expression` through Frappe's restricted evaluator for every component. Therefore **Expression is the currently implemented runtime mode**; the fixed-value and percentage fields are not separately dispatched by the evaluator and should not be documented or configured as independently certified runtime modes.

Expression inputs include contractual/full salary, gross and net pay, service duration, contract years, nationality, vacation days, ticket/Iqama/medical values, Salary Component amounts, and GOSI-specific variables where applicable. Invalid expressions log an error and fail processing.

Generic expression examples:

```text
fixed monthly concept: 500
percentage concept: full_salary * 0.05
service-based concept: full_salary * vacation_days / 360
```

These examples describe formula design only; each organization owns its configured business rules.

### Accrual categories

| Category | Business purpose | Typical debit | Typical credit | Calculation source |
|---|---|---|---|---|
| EOS | Recognize estimated end-of-service obligation during employment | Configured benefit expense | Configured EOS provision | Selected expression and payroll variables |
| Vacation | Recognize earned vacation obligation | Configured vacation expense | Configured vacation provision | Expression, salary, service, or employee vacation days |
| Ticket | Recognize employee travel benefit | Configured ticket expense | Configured ticket provision | Expression and configured employee values |
| Iqama | Recognize residency/government-fee benefit | Configured Iqama expense | Configured provision | Expression and configured employee values |
| Medical Insurance | Recognize medical-benefit cost | Configured insurance expense | Configured provision | Expression and configured employee values |
| Employer GOSI | Recognize employer social-insurance contribution | Configured GOSI expense | Configured GOSI liability | Category/date rule, component base, ceiling, and rate |
| Other | Support another configured benefit | Configured expense | Configured liability | Selected expression |

Actual accounts are configuration-driven; this table does not prescribe an accounting policy.

### Cost-center accounting

The engine reads `Employee.payroll_cost_center`, then searches for one active Accrual Cost Center Account matching the Accrual Advance, accrual type, company, and cost center. A matched mapping supplies expense and liability accounts; blank values or no mapping fall back to the component defaults. Journal Entry creation fails if the payroll cost center is missing. Current accrual JE logic also requires configured accounts to satisfy its Employee-party account-type validation.

### Employee Accrual Ledger

The ledger header records employee, company, Accrual Advance, Salary Slip, Payroll Entry, posting date/month, total amount, linked Journal Entry and status, and detail rows. Each detail records accrual type, plan, formula, amount, expense account, liability account, and remarks. This provides an employee- and source-level history for reconciling recognized benefit amounts.

### Accrual Journal Entry

When `Create Journal Entry` is enabled, non-zero detail rows produce the conceptual entry:

```text
DR configured benefit expense
CR configured employee benefit liability
```

The employee payroll cost center and Employee party are applied. The JE is inserted as Draft and submitted only when `Auto Submit Journal Entry` is enabled. The ledger stores the JE reference and Draft/Submitted state.

### Cancellation behavior

Salary Slip cancellation finds related accrual ledgers. A submitted linked JE is cancelled through the standard lifecycle. A submitted ledger is retained and cancelled; a legacy Draft ledger is deleted. Before standard HRMS deletes a cancelled Salary Slip during Payroll Entry cancellation, retained ledgers and Process Logs preserve its name in a read-only reference field and clear the active Link backlink. Retained ledgers similarly preserve and clear their Payroll Entry Link so normal validation does not reject the already-cancelled parent. Existing Process Logs are retained and moved to terminal `Cancelled` status; no replacement log is created. Cleanup failures propagate so the Payroll Entry cancellation transaction can roll back instead of leaving a partial reversal.

## Accrual Management Report

The Accrual Management Report gives business owners and finance managers a read-only view of employee-benefit accruals and the accounting records that support them. Management can review recognized liabilities by employee, company, department, cost center, accrual type, payroll period, Salary Slip, accrual plan, and Journal Entry status without changing payroll or accounting records.

The report shows persisted ledger amounts, configured expense and liability accounts, source documents, ledger and process states, and Journal Entry traceability. Date, employee, organizational, GOSI-category, payroll, accrual-type, and document filters support period-end review and export. Summary totals and charts highlight liability exposure, while the related dashboard and configuration-issues report help identify missing mappings, failed processing, unposted ledgers, reconciliation differences, and other audit exceptions.

Access follows the Employee Accrual Ledger read permission and Frappe user-permission conditions. Cancelled ledgers are excluded from normal active reporting; cancellation history remains available through retained Accrual Process Logs.

## Salary Slip accounting

Salary Slip accounting is separate from employee-benefit accrual accounting. When a company row in Salary Slip JE Settings has `Enable Slip-wise JE` selected, submitting a Salary Slip creates an employee-level Journal Entry if the slip is submitted and has no existing custom JE reference.

Earnings debit exact Salary Component Cost Center Account mappings; deductions credit their mappings; net pay credits the company-rule override or the resolved payroll payable account. The employee payroll cost center is mandatory, accounts are checked for group/stock misuse, and rows carry Employee party and Payroll Entry references where available.

The current implementation inserts and **submits** this JE during Salary Slip submission. Although Salary Slip JE Settings contains an `Auto Submit Journal Entry` field, the production creation function does not currently branch on that field. Administrators should treat enabled slip-wise posting as submitted accounting behavior. Cancelling the Salary Slip cancels the linked submitted JE and clears the link.

When slip-wise JE is enabled for a company, the Payroll Entry override skips the standard bulk payroll accrual JE to prevent duplicate salary posting. It also provides per-slip savepoints, failure reporting, queued submission for larger batches, and an accrual-ledger completion gate. Sponsorship Settings can optionally exclude supplier-sponsored employees and validate Salary Structure Assignment/Salary Slip eligibility.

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

### Monthly EOS accrual versus final EOSB

These are different business events:

- **Monthly EOS accrual** estimates and recognizes an obligation while the employee is working. It is produced by the Employee Accrual Engine from submitted payroll.
- **Final EOSB Calculation** determines the actual entitlement at separation from contractual wage, calendar service, and the supported termination rule.
- **True-up and FnF** compare the final entitlement with the approved accrued EOS position. The adjustment can create an optional true-up JE, while the full `final_eos_amount` becomes the FnF payable.

Keeping the estimate and final entitlement separate prevents a partial final salary or accumulated accounting provision from being mistaken for the employee's legal/contractual settlement amount.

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

### Illustrative EOSB example

Assume an eligible contractual monthly wage of 10,000 and four calendar years of service. Using the implemented first-five-years calculation concept, gross EOSB would be:

```text
10,000 x 0.5 x 4 = 20,000
```

The applicable supported termination reason then determines the entitlement percentage, and adjustments produce `final_eos_amount`. **This is an illustrative example only; actual entitlement follows the implemented supported reason rules and the employee's validated source data.**

## Advanced Full and Final settlement

Full and Final settlement is the final financial reconciliation between company and employee:

```text
total payables - total receivables = net settlement
```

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

In business terms, **Build** collects eligible source documents, **Review** explains readiness and current totals without mutation, and **Refresh** reconciles later source changes without duplicating an entitlement. Running Refresh repeatedly should not duplicate the same employee entitlement or recovery.

Illustrative settlement:

| Item | Payable | Receivable |
|---|---:|---:|
| Final salary | 5,000 | — |
| EOSB | 20,000 | — |
| Leave Encashment | 1,000 | — |
| Employee Advance recovery | — | 3,000 |
| Asset recovery | — | 500 |
| **Totals** | **26,000** | **3,500** |
| **Net settlement** | **22,500** | |

This example is illustrative and does not represent production data or automatic approval.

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

## Monthly operating cycle

1. HR maintains Employee, Salary Structure, Salary Structure Assignment, benefit attributes, and payroll cost center data.
2. Payroll users prepare Payroll Entry and Salary Slips using standard HRMS.
3. Salary Slips are submitted individually or through the custom Payroll Entry service.
4. Enabled slip-wise salary accounting and enabled benefit accrual processing run as separate submit hooks.
5. Accrual formulas create and submit the Employee Accrual Ledger and its detail rows for active company plans before optional accounting is created.
6. Draft or submitted accrual JEs are created according to Accrual Settings; enabled slip-wise salary JEs are submitted by their current implementation.
7. Finance reviews Salary Slips, employee accrual ledgers, process logs, and linked Journal Entries using standard lists and document links.

The committed app has no tracked custom reporting page or scheduled accrual job. Management visibility currently comes from the tracked ledger and log DocTypes, dashboard links from Payroll Entry, standard Frappe list/report tools, EOSB settlement overview, and FnF Review response.

## Employee exit cycle

```text
Employee Separation
        -> final-period Salary Slip and withholding
        -> EOSB Calculation and controlled approval
        -> submitted Leave Encashment / Additional Salary
        -> ledger-derived Employee Advance review
        -> standard Asset return/recovery review
        -> optional Loan review when Lending exists
        -> Build Draft FnF
        -> Review readiness and totals
        -> Refresh after source changes
        -> separately authorized FnF/accounting/payment lifecycle
```

No README step implies automatic FnF submission or payment.

## Business control matrix

| Control | Purpose |
|---|---|
| Configuration-driven accounts | Avoid employee, company, and production-account constants in runtime rules |
| Source traceability | Link automated settlement rows to their originating DocType and document |
| Idempotent Refresh | Prevent duplicate automated settlement rows |
| Draft protection | Prevent Build/Refresh mutation after FnF submission |
| Permission checks | Respect standard document access and reject Guest automation access |
| Submit/cancel lifecycle | Preserve controlled accounting reversal paths |
| Fail-closed validation | Stop when required sources or configuration are missing, unsafe, or ambiguous |
| Company and employee scoping | Prevent cross-company or cross-employee source contamination |
| Approved EOSB freeze | Prevent uncontrolled changes to approved financial values |
| Accrual source identity | Prevent a duplicate employee/Salary Slip/plan ledger |

## HR, Finance, and system responsibilities

| Process | HR / Payroll responsibility | Finance responsibility | System responsibility |
|---|---|---|---|
| Employee and Salary Structure | Maintain valid employment dates, assignments, components, and cost center | Review financially relevant mappings | Validate scope and resolve effective records |
| Salary Slip | Prepare, verify, withhold where appropriate, and submit | Review salary posting and payable account | Run configured submit hooks and preserve source links |
| Accrual configuration | Supply benefit eligibility and employee attributes | Approve formulas, categories, accounts, and posting policy | Select active company plan and calculate configured rows |
| Monthly accrual ledger | Investigate employee/source exceptions | Reconcile expense, liability, and JE status | Store header, detail, amount, account, and JE reference |
| EOSB | Maintain separation facts and supported reason | Review entitlement, accrued position, accounts, and true-up | Calculate contractual wage/service and control lifecycle |
| Leave Encashment | Create valid Leave Encashment and Additional Salary | Configure and review component account/payable | Validate one matching submitted source and trace it |
| Employee Advance | Use standard advance, claim, return, and payment lifecycle | Review recoverable balance and accounting | Derive paid/claimed/returned state from ledgers |
| Assets and optional Loans | Confirm employee assignments and source state | Decide authorized return/recovery treatment | Invoke standard asset discovery and optional Loan query |
| Full and Final | Initiate Draft settlement and resolve HR blockers | Review payables, recoveries, and net amount | Build, Review, Refresh, scope, and deduplicate |
| Accounting and payment | Do not bypass source lifecycle | Authorize submission, cancellation, and payment | Execute only configured/standard lifecycle actions |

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

## Document relationship map

```text
                         PAYROLL CUSTOM
                               |
              +----------------+----------------+
              |                                 |
        MONTHLY PAYROLL                    EMPLOYEE EXIT
              |                                 |
         Salary Slip                    Employee Separation
              |                                 |
       +------+-------+                +--------+--------+
       |              |                |                 |
  Salary JE       Accrual Engine      EOSB          Final Salary
                       |                |                 |
                 Accrual Ledger        +--------+--------+
                       |                        |
                  optional JE              Draft FnF
                                                |
                                  +-------------+-------------+
                                  |                           |
                               Payables                   Recoveries
                         Salary / EOSB / Leave       Advance / Asset / Loan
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

## Configuration reference

| Configuration | Purpose | Important fields / relationships | Controls |
|---|---|---|---|
| Accrual Settings | Global accrual behavior | Enable processing, create on Salary Slip submit, create JE, auto-submit JE | Whether the engine and accounting stages run |
| Accrual Advance | Company accrual plan | Company, active flag, component child table | Which plan applies to submitted company payroll |
| Accrual Component | Benefit rule | Type, active flag, expression link, default accounts, GOSI fields | Category calculation and fallback posting accounts |
| Accrual Formula | Formula master | Active flag, type metadata, `formula_expression` | Runtime expression evaluated for an accrual component |
| Accrual Cost Center Account | Posting override | Plan, type, company, payroll cost center, expense/liability | Cost-center-specific account resolution |
| EOSB Settings | Final benefit policy inputs and accounting | Included Salary Components, JE controls, expense/liability, remark | Contractual wage components and optional true-up |
| EOSB Salary Component | EOSB child configuration | Salary Component, Include in EOSB | Eligible contractual earning basis |
| Salary Slip JE Settings | Employee-level salary accounting | Company rules, party option, auto-submit metadata | Company enablement; current runtime submits enabled JEs |
| Salary Slip JE Company Rule | Per-company activation | Company, enabled, optional credit override | Whether slip-wise JE runs and its payable override |
| Salary Component Cost Center Account | Strict salary posting mapping | Component, company, cost center, account | Salary JE earning/deduction account |
| Standard Salary Component Account | Standard HRMS/ERPNext mapping | Salary Component, company, account | Payroll and Leave Encashment account resolution |
| Sponsorship Settings | Optional payroll eligibility control | Enable control, exclude supplier sponsorship | Assignment/Slip validation and Payroll Entry filtering |

Validate configuration in a non-operational site before enabling automatic Journal Entry submission.

## Technical architecture

### Hook map and extension boundaries

- `Salary Slip.before_insert` runs sponsorship validation.
- `Salary Slip.on_submit` runs slip-wise salary JE and employee accrual processing.
- `Salary Slip.on_cancel` runs linked salary JE cancellation and accrual cancellation.
- `Salary Structure Assignment.validate` runs sponsorship validation.
- `Payment Entry.on_submit` and `on_cancel` reconcile referenced Employee Advances.
- `Payroll Entry` is overridden by `CustomPayrollEntry`; its dashboard is extended with the Employee Accrual Ledger connection.
- `Employee Advance` is overridden by a subclass of the standard HRMS controller for the narrow ledger-compatibility boundary.
- Full and Final Statement receives client-side Build, Review, and Refresh actions backed by whitelisted server methods.
- Install and migrate hooks ensure custom Journal Entry voucher options and idempotently install default accrual setup.
- No active scheduler/background schedule is registered. Payroll Entry may enqueue Salary Slip submission for larger batches.

The app favors document events, subclassing, and standard APIs. It does not override Payment Entry or Full and Final server controllers and does not modify Frappe, ERPNext, or HRMS source files.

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
