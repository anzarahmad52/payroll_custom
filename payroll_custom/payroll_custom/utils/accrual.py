import json

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate
from dateutil.relativedelta import relativedelta


EMPLOYER_GOSI_ACCRUAL_TYPE = "Employer GOSI"


def process_salary_slip_accrual(doc, method=None):
    """
    Main Entry Point
    Called from Salary Slip on_submit hook
    """

    try:
        settings = frappe.get_single("Accrual Settings")

        if not settings.enable_accrual_processing:
            return

        if not settings.create_on_salary_slip_submit:
            return

        accrual_filters = {"is_active": 1}
        company = getattr(doc, "company", None) if doc is not None else None

        if company:
            accrual_filters["company"] = company

        accruals = frappe.get_all("Accrual Advance", filters=accrual_filters, pluck="name")

        for accrual in accruals:
            create_employee_accrual_ledger(doc, accrual)

    except Exception:
        # Capture full traceback
        tb = frappe.get_traceback()

        # Create an Error Log for visibility
        try:
            frappe.log_error(tb, "Accrual processing failed")
        except Exception:
            # Ensure we never hide the original error if logging fails
            pass

        # If salary slip and employee info are available, create a failed Accrual Process Log
        try:
            slip_name = getattr(doc, "name", None) if doc is not None else None
            if not slip_name and isinstance(doc, dict):
                slip_name = doc.get("name")

            employee = getattr(doc, "employee", None) if doc is not None else None
            if not employee and isinstance(doc, dict):
                employee = doc.get("employee")

            if slip_name and employee:
                try:
                    create_accrual_process_log(
                        salary_slip=slip_name,
                        employee=employee,
                        accrual_advance=None,
                        ledger=None,
                        journal_entry=None,
                        status="Failed",
                        message=tb,
                    )
                except Exception:
                    # Log failure to create process log but do not mask original error
                    try:
                        frappe.log_error(frappe.get_traceback(), "Accrual Process Log creation failed")
                    except Exception:
                        pass

        except Exception:
            # defensive: do not allow any logging failure to suppress original exception handling
            pass

        # Re-raise the original exception so the full traceback is visible.
        raise


def create_employee_accrual_ledger(salary_slip, accrual_advance):
    """
    Create Employee Accrual Ledger
    """

    existing = frappe.db.exists(
        "Employee Accrual Ledger",
        {
            "employee": salary_slip.employee,
            "salary_slip": salary_slip.name,
            "accrual_advance": accrual_advance,
        },
    )

    if existing:
        return existing

    ledger = frappe.new_doc("Employee Accrual Ledger")

    ledger.employee = salary_slip.employee
    ledger.company = salary_slip.company
    ledger.salary_slip = salary_slip.name
    ledger.salary_slip_reference = salary_slip.name
    ledger.payroll_entry = salary_slip.payroll_entry
    ledger.payroll_entry_reference = salary_slip.payroll_entry
    ledger.accrual_advance = accrual_advance
    ledger.posting_date = salary_slip.posting_date

    total_amount = calculate_accruals(ledger, salary_slip, accrual_advance)

    ledger.total_accrual_amount = total_amount

    ledger.insert(ignore_permissions=True)
    # The ledger is the business record that authorizes and explains the
    # optional accounting entry. Complete its normal submit lifecycle before
    # any Journal Entry can be created or submitted.
    ledger.submit()

    create_accrual_journal_entry(ledger)

    ledger.reload()

    frappe.log_error(
        f"""
        Salary Slip: {salary_slip.name}
        Employee: {salary_slip.employee}
        Ledger: {ledger.name}
        JE: {ledger.journal_entry}
        """,
        "ACCRUAL LOG DEBUG",
    )

    log_name = create_accrual_process_log(
        salary_slip=salary_slip.name,
        employee=salary_slip.employee,
        accrual_advance=accrual_advance,
        ledger=ledger.name,
        journal_entry=ledger.journal_entry,
        status="Success",
        message="Accrual processed successfully",
    )

    frappe.log_error(f"Log Created: {log_name}", "ACCRUAL LOG CREATED")

    return ledger.name


def calculate_accruals(ledger, salary_slip, accrual_advance):
    """
    Create Child Rows
    """

    total_amount = 0

    accrual_doc = frappe.get_doc("Accrual Advance", accrual_advance)
    employee = frappe.get_doc("Employee", salary_slip.employee)

    cost_center = employee.payroll_cost_center
    account_cache = {}
    employer_gosi_row = select_employer_gosi_component_row(accrual_doc, salary_slip, employee)

    for row in accrual_doc.components:

        if not row.is_active:
            continue

        if row.get("is_employer_gosi") and row.name != employer_gosi_row.name:
            continue

        runtime_config = get_accrual_component_runtime(
            row=row,
            salary_slip=salary_slip,
            employee=employee,
            employer_gosi_row=employer_gosi_row,
        )

        amount = get_formula_amount(
            runtime_config["formula"],
            salary_slip,
            employee=employee,
            extra_variables=runtime_config["formula_variables"],
        )
        expense_account, liability_account = get_accrual_accounts(
            accrual_advance=accrual_advance,
            accrual_type=row.accrual_type,
            company=salary_slip.company,
            cost_center=cost_center,
            default_expense_account=runtime_config["expense_account"],
            default_liability_account=runtime_config["liability_account"],
            account_cache=account_cache,
        )

        ledger.append(
            "details",
            {
                "accrual_type": row.accrual_type,
                "accrual_advance": accrual_advance,
                "accrual_formula": runtime_config["formula"],
                "amount": amount,
                "expense_account": expense_account,
                "liability_account": liability_account,
                "remarks": row.journal_entry_remark,
            },
        )

        total_amount += flt(amount)

    return total_amount


def get_accrual_component_runtime(
    row,
    salary_slip,
    employee,
    employer_gosi_cache=None,
    employer_gosi_row=None,
):
    """Resolve runtime formula and accounts for an accrual component row."""

    runtime_config = {
        "formula": row.formula,
        "expense_account": row.expense_account,
        "liability_account": row.liability_account,
        "formula_variables": {},
    }

    if not getattr(row, "is_employer_gosi", 0):
        return runtime_config

    selected_gosi_row = employer_gosi_row or row
    validate_employer_gosi_component_row(
        selected_gosi_row,
        company=getattr(salary_slip, "company", None),
        employee=employee,
    )

    runtime_config.update(
        {
            "formula": selected_gosi_row.formula,
            "expense_account": selected_gosi_row.expense_account,
            "liability_account": selected_gosi_row.liability_account,
            "formula_variables": build_employer_gosi_formula_variables(
                salary_slip=salary_slip,
                employee=employee,
                employer_gosi_row=selected_gosi_row,
            ),
        }
    )

    return runtime_config


def resolve_employer_gosi_accounts(row, company, employee=None):
    """Resolve accounts from row defaults first, then active cost-center mapping."""

    expense_account = getattr(row, "expense_account", None)
    liability_account = getattr(row, "liability_account", None)

    if expense_account and liability_account:
        return expense_account, liability_account

    cost_center = getattr(employee, "payroll_cost_center", None) if employee else None
    accrual_advance = getattr(row, "parent", None)
    accrual_type = getattr(row, "accrual_type", None)

    if not (company and cost_center and accrual_advance and accrual_type):
        return expense_account, liability_account

    mapping = frappe.db.get_value(
        "Accrual Cost Center Account",
        {
            "accrual_advance": accrual_advance,
            "accrual_type": accrual_type,
            "company": company,
            "cost_center": cost_center,
            "is_active": 1,
        },
        [
            "expense_account",
            "liability_account",
        ],
        as_dict=True,
    )

    if not mapping:
        return expense_account, liability_account

    if isinstance(mapping, dict):
        mapped_expense = mapping.get("expense_account")
        mapped_liability = mapping.get("liability_account")
    else:
        mapped_expense = getattr(mapping, "expense_account", None)
        mapped_liability = getattr(mapping, "liability_account", None)

    return (
        expense_account or mapped_expense,
        liability_account or mapped_liability,
    )


def validate_employer_gosi_component_row(row, company=None, employee=None):
    """Validate the minimum Employer GOSI configuration required on a component row."""

    company = company or getattr(row, "company", None)

    if not company:
        frappe.throw(
            _("Employer GOSI component {0} is missing company context from its parent Accrual Advance.").format(
                frappe.bold(getattr(row, "name", ""))
            )
        )

    missing_fields = []

    if not getattr(row, "gosi_employee_category", None):
        missing_fields.append("Employee Category")
    if not getattr(row, "gosi_effective_from", None):
        missing_fields.append("Effective From")
    if not getattr(row, "gosi_salary_components", None):
        missing_fields.append("GOSI Salary Components")
    if not getattr(row, "gosi_employer_rate", None):
        missing_fields.append("Employer GOSI Rate")
    if not getattr(row, "gosi_salary_ceiling", None):
        missing_fields.append("Salary Ceiling")
    if not getattr(row, "formula", None):
        missing_fields.append("Accrual Formula")

    resolved_expense_account, resolved_liability_account = resolve_employer_gosi_accounts(
        row,
        company=company,
        employee=employee,
    )

    if not resolved_expense_account:
        missing_fields.append("Expense Account")
    if not resolved_liability_account:
        missing_fields.append("Payable Account")

    if missing_fields:
        frappe.throw(
            _(
                "Employer GOSI component {0} is missing required fields: {1}"
            ).format(frappe.bold(getattr(row, "name", "")), ", ".join(missing_fields))
        )

    if flt(getattr(row, "gosi_employer_rate", 0) or 0) <= 0:
        frappe.throw(
            _("Employer GOSI component {0} must have a positive Employer GOSI Rate.").format(
                frappe.bold(getattr(row, "name", ""))
            )
        )

    if flt(getattr(row, "gosi_salary_ceiling", 0) or 0) <= 0:
        frappe.throw(
            _("Employer GOSI component {0} must have a positive Salary Ceiling.").format(
                frappe.bold(getattr(row, "name", ""))
            )
        )

    validate_account_configuration(resolved_expense_account, company, "Expense Account")
    validate_account_configuration(resolved_liability_account, company, "Liability Account")

    parse_gosi_salary_component_config(row.gosi_salary_components)


def validate_account_configuration(account_name, company, label):
    """Validate that a configured account is active, belongs to the company, and is not a group."""

    if not account_name:
        frappe.throw(_("Employer GOSI component is missing {0}." ).format(label))

    account = frappe.get_cached_doc("Account", account_name)

    if getattr(account, "disabled", 0):
        frappe.throw(_("Configured {0} {1} is disabled.").format(label, frappe.bold(account_name)))

    if company and getattr(account, "company", None) and account.company != company:
        frappe.throw(
            _("Configured {0} {1} belongs to company {2}, not {3}.").format(
                label,
                frappe.bold(account_name),
                frappe.bold(account.company),
                frappe.bold(company),
            )
        )

    if getattr(account, "is_group", 0):
        frappe.throw(_("Configured {0} {1} must be a ledger account, not a group.").format(label, frappe.bold(account_name)))

    if label == "Expense Account" and getattr(account, "root_type", None) != "Expense":
        frappe.throw(_("Configured Expense Account {0} must have root type Expense.").format(frappe.bold(account_name)))

    if label == "Liability Account" and getattr(account, "root_type", None) != "Liability":
        frappe.throw(_("Configured Liability Account {0} must have root type Liability.").format(frappe.bold(account_name)))


def select_employer_gosi_component_row(accrual_doc, salary_slip, employee):
    """Select the single matching Employer GOSI component row for the payroll period."""

    employer_gosi_rows = [
        row
        for row in (accrual_doc.components or [])
        if row.is_active and getattr(row, "is_employer_gosi", 0)
    ]

    if not employer_gosi_rows:
        return None

    payroll_date = getdate(get_salary_slip_effective_date(salary_slip))
    employee_category = get_employee_gosi_category(employee)

    if not employee_category:
        frappe.throw(
            _(
                "Employee {0} does not have a GOSI Category for payroll date {1} and accrual component Employer GOSI."
            ).format(frappe.bold(employee.name), frappe.bold(str(payroll_date)))
        )

    matching_rows = []
    for row in employer_gosi_rows:
        validate_employer_gosi_component_row(row, accrual_doc.company, employee=employee)

        if row.gosi_employee_category != employee_category:
            continue

        effective_from = getdate(row.gosi_effective_from)
        effective_to = getdate(row.gosi_effective_to) if row.gosi_effective_to else None

        if payroll_date and effective_from and payroll_date < effective_from:
            continue
        if payroll_date and effective_to and payroll_date > effective_to:
            continue

        matching_rows.append(row)

    if not matching_rows:
        frappe.throw(
            _(
                "No Employer GOSI rule matched Employee {0}, Payroll Date {1}, GOSI Category {2}, and Accrual Component Employer GOSI."
            ).format(
                frappe.bold(employee.name),
                frappe.bold(str(payroll_date)),
                frappe.bold(employee_category),
            )
        )

    if len(matching_rows) > 1:
        frappe.throw(
            _(
                "Overlapping Employer GOSI rules matched Employee {0}, Payroll Date {1}, and GOSI Category {2}."
            ).format(
                frappe.bold(employee.name),
                frappe.bold(str(payroll_date)),
                frappe.bold(employee_category),
            )
        )

    return matching_rows[0]


def normalize_salary_component_key(value):
    """Return a safe identifier for a configured salary component label."""

    return (value or "").strip().lower().replace(" ", "_")


def parse_gosi_salary_component_config(raw_config):
    """Parse the configured GOSI salary component mapping from JSON or a native object."""

    if raw_config in (None, ""):
        return []

    if isinstance(raw_config, str):
        try:
            parsed = json.loads(raw_config)
        except json.JSONDecodeError:
            frappe.throw(_("GOSI Salary Components must be valid JSON."))
    else:
        parsed = raw_config

    if isinstance(parsed, dict):
        entries = list(parsed.items())
    elif isinstance(parsed, list):
        entries = [(None, item) for item in parsed]
    else:
        frappe.throw(_("GOSI Salary Components must be a JSON object or array."))

    resolved = []
    seen_aliases = set()
    seen_components = set()

    for alias, component_name in entries:
        alias = normalize_salary_component_key(alias or component_name)
        component_name = (component_name or "").strip()

        if not alias or not component_name:
            frappe.throw(_("GOSI Salary Components entries must not be empty."))

        if alias in seen_aliases:
            frappe.throw(_("Duplicate GOSI salary component alias found: {0}").format(frappe.bold(alias)))

        component_key = normalize_salary_component_key(component_name)
        if component_key in seen_components:
            frappe.throw(
                _("Duplicate GOSI salary component configured: {0}").format(frappe.bold(component_name))
            )

        seen_aliases.add(alias)
        seen_components.add(component_key)
        resolved.append((alias, component_name))

    return resolved


def get_salary_component_amount_lookup(salary_slip):
    """Expose salary component amounts by exact name, normalized name, and abbreviation."""

    variables = {}

    for row in list(getattr(salary_slip, "earnings", []) or []) + list(
        getattr(salary_slip, "deductions", []) or []
    ):
        amount = flt(getattr(row, "amount", 0) or 0)
        component_name = (getattr(row, "salary_component", "") or "").strip()
        abbreviation = (getattr(row, "abbr", "") or "").strip()

        if component_name:
            variables[component_name] = amount
            variables[normalize_salary_component_key(component_name)] = amount

        if abbreviation:
            variables[abbreviation] = amount
            variables[normalize_salary_component_key(abbreviation)] = amount

    return variables


def get_gosi_salary_base(salary_slip, gosi_salary_components):
    """Return the configured GOSI salary base and any alias-specific component values."""

    lookup = get_salary_component_amount_lookup(salary_slip)
    alias_amounts = {}
    missing_components = []
    total_amount = 0

    for alias, component_name in gosi_salary_components:
        lookup_key = normalize_salary_component_key(component_name)
        amount = lookup.get(component_name)

        if amount in (None, ""):
            amount = lookup.get(lookup_key)

        if amount in (None, ""):
            amount = lookup.get(component_name.strip())

        if amount in (None, ""):
            missing_components.append(component_name)
            continue

        amount = flt(amount)
        total_amount += amount
        alias_amounts[alias] = amount

    if missing_components:
        frappe.throw(
            _("Configured GOSI salary components were not found on the Salary Slip: {0}").format(
                ", ".join(missing_components)
            )
        )

    return total_amount, alias_amounts


def get_full_salary(salary_slip, employee=None):
    """Return the employee's full monthly salary for formula evaluation."""

    employee = employee or frappe.get_doc("Employee", salary_slip.employee)

    # Prefer explicit full-salary fields when available, then fall back to gross pay.
    for doc_obj in (salary_slip, employee):
        for fieldname in ("full_salary", "custom_full_salary", "custom_full_monthly_salary"):
            value = getattr(doc_obj, fieldname, None)
            if value not in (None, "", 0):
                return flt(value)

    if getattr(salary_slip, "gross_pay", None) not in (None, "", 0):
        return flt(salary_slip.gross_pay)

    return flt(getattr(salary_slip, "gross_pay", 0) or 0)


def get_service_period(employee, posting_date):
    """Return service years, months and days between DOJ and posting date."""

    date_of_joining = getattr(employee, "date_of_joining", None)
    posting_date = getdate(posting_date) if posting_date else None
    date_of_joining = getdate(date_of_joining) if date_of_joining else None

    if not date_of_joining or not posting_date or posting_date < date_of_joining:
        return {
            "service_years": 0,
            "service_months": 0,
            "service_days": 0,
        }

    delta = relativedelta(posting_date, date_of_joining)

    return {
        "service_years": cint(delta.years),
        "service_months": cint(delta.months),
        "service_days": cint(delta.days),
    }


def get_formula_amount(formula_name, salary_slip, employee=None, extra_variables=None):
    """
    Evaluate accrual formula using salary slip and employee values.

    The Python layer only provides reusable variables; business logic remains
    inside the formula expressions for backward compatibility and flexibility.
    """

    formula = frappe.get_doc("Accrual Formula", formula_name)
    employee = employee or frappe.get_doc("Employee", salary_slip.employee)

    variables = get_formula_variables(
        salary_slip=salary_slip,
        employee=employee,
        extra_variables=extra_variables,
    )

    try:
        amount = frappe.safe_eval(formula.formula_expression, None, variables)

        return flt(amount)

    except Exception:
        frappe.log_error(
            frappe.get_traceback(), f"Accrual Formula Error - {formula_name}"
        )

        frappe.throw(f"Error evaluating Accrual Formula: {formula_name}")


def get_formula_variables(salary_slip, employee=None, extra_variables=None):
    """Build the reusable formula context for accrual expressions."""

    employee = employee or frappe.get_doc("Employee", salary_slip.employee)

    full_salary = get_full_salary(salary_slip, employee=employee)
    service_period = get_service_period(employee, get_salary_slip_effective_date(salary_slip))
    contract_years = flt(getattr(employee, "custom_tunover_of_contract", 0) or 0)
    nationality = (
        getattr(employee, "custom_nationality", None)
        or frappe.db.get_value("Employee", employee.name, "custom_nationality")
        or ""
    ).strip()
    vacation_days = getattr(employee, "custom_vacation_days_per_year", None)

    if vacation_days in (None, ""):
        vacation_days = (
            frappe.db.get_value(
                "Employee",
                employee.name,
                "custom_vacation_days_per_year",
            )
            or 0
        )

    gosi_salary_base = flt(extra_variables.get("gosi_salary_base", full_salary)) if extra_variables else flt(full_salary)

    variables = {
        "full_salary": flt(full_salary),
        "eos_salary": flt(full_salary),
        "gross_salary": flt(getattr(salary_slip, "gross_pay", 0) or 0),
        "net_pay": flt(getattr(salary_slip, "net_pay", 0) or 0),
        "base_salary": flt(gosi_salary_base),
        "base": flt(gosi_salary_base),
        "service_years": cint(service_period.get("service_years", 0)),
        "service_months": cint(service_period.get("service_months", 0)),
        "service_days": cint(service_period.get("service_days", 0)),
        "contract_years": contract_years,
        "nationality": nationality,
        "vacation_days": flt(vacation_days or 0),
        "ticket_amount": flt(getattr(employee, "custom_ticket_amount", 0) or 0),
        "iqama_amount": flt(getattr(employee, "custom_iqama_amount", 0) or 0),
        "medical_amount": flt(getattr(employee, "custom_medical_amount", 0) or 0),
    }

    variables.update(get_salary_component_formula_variables(salary_slip))

    if extra_variables:
        variables.update(extra_variables)

    return variables


def get_salary_component_formula_variables(salary_slip):
    """Expose salary component abbreviations and names to the formula engine."""

    return get_salary_component_amount_lookup(salary_slip)


def get_salary_slip_effective_date(salary_slip):
    """Use the payroll period end date first, then posting date, then start date."""

    return (
        getattr(salary_slip, "end_date", None)
        or getattr(salary_slip, "posting_date", None)
        or getattr(salary_slip, "start_date", None)
    )


def get_employee_gosi_registration_date(employee):
    """Return the employee registration date used to classify Employer GOSI rules."""

    registration_date = (
        getattr(employee, "custom_gosi_registration_date", None)
        or getattr(employee, "custom_employer_gosi_registration_date", None)
    )

    if registration_date:
        return getdate(registration_date)

    return None


def get_employee_gosi_category(employee):
    """Return the employee's configured Employer GOSI category when used manually."""

    return getattr(employee, "custom_gosi_category", None) or None


def build_employer_gosi_formula_variables(salary_slip, employee, employer_gosi_row):
    """Build Employer GOSI-specific formula context from the selected component row."""

    effective_date = getdate(get_salary_slip_effective_date(salary_slip))
    gosi_salary_components = parse_gosi_salary_component_config(employer_gosi_row.gosi_salary_components)
    gosi_salary_base, alias_amounts = get_gosi_salary_base(salary_slip, gosi_salary_components)
    salary_ceiling = flt(employer_gosi_row.gosi_salary_ceiling or 0)
    gosi_salary_after_ceiling = min(gosi_salary_base, salary_ceiling)

    formula_variables = {
        "employer_gosi_rate": flt(employer_gosi_row.gosi_employer_rate or 0) / 100,
        "salary_ceiling": salary_ceiling,
        "employee_category": employer_gosi_row.gosi_employee_category,
        "gosi_effective_date": effective_date,
        "payroll_date": effective_date,
        "gosi_registration_date": get_employee_gosi_registration_date(employee),
        "gosi_salary_base": flt(gosi_salary_base),
        "gosi_salary_after_ceiling": flt(gosi_salary_after_ceiling),
    }

    formula_variables.update(alias_amounts)

    return formula_variables

def get_accrual_accounts(
    accrual_advance,
    accrual_type,
    company,
    cost_center,
    default_expense_account,
    default_liability_account,
    account_cache=None,
):
    """
    Return expense and liability accounts for an accrual component.

    The runtime lookup uses the standalone Accrual Cost Center Account master
    when a matching active record exists for the company, accrual advance,
    accrual type, and employee payroll cost center. If no match is found,
    the component-level default accounts are preserved as a backward-compatible
    fallback.
    """

    if not cost_center:
        return (
            default_expense_account,
            default_liability_account,
        )

    # Reuse a per-ledger cache so repeated component lookups do not hit the
    # standalone master more than once for the same company/cost-center key.
    cache = account_cache if account_cache is not None else {}
    cache_key = (
        accrual_advance,
        accrual_type,
        company,
        cost_center,
    )

    if cache_key in cache:
        return cache[cache_key]

    mapping = frappe.db.get_value(
        "Accrual Cost Center Account",
        {
            "accrual_advance": accrual_advance,
            "accrual_type": accrual_type,
            "company": company,
            "cost_center": cost_center,
            "is_active": 1,
        },
        [
            "expense_account",
            "liability_account",
        ],
        as_dict=True,
    )

    if mapping:
        expense_account = mapping.get("expense_account") if isinstance(mapping, dict) else getattr(mapping, "expense_account", None)
        liability_account = mapping.get("liability_account") if isinstance(mapping, dict) else getattr(mapping, "liability_account", None)

        result = (
            expense_account or default_expense_account,
            liability_account or default_liability_account,
        )
    else:
        result = (
            default_expense_account,
            default_liability_account,
        )

    if account_cache is not None:
        cache[cache_key] = result

    return result

def cancel_salary_slip_accrual(doc, method=None):
    if not doc or not getattr(doc, "name", None):
        return

    slip_name = doc.name
    ledgers = frappe.get_all(
        "Employee Accrual Ledger", filters={"salary_slip": slip_name}, pluck="name"
    )

    for ledger_name in ledgers:
        if not frappe.db.exists("Employee Accrual Ledger", ledger_name):
            continue

        ledger = frappe.get_doc("Employee Accrual Ledger", ledger_name)
        journal_entry_name = ledger.journal_entry or ""
        journal_entry = None
        if journal_entry_name and frappe.db.exists("Journal Entry", journal_entry_name):
            journal_entry = frappe.get_doc("Journal Entry", journal_entry_name)
            if journal_entry.docstatus == 1:
                journal_entry.cancel()

        if ledger.docstatus == 1:
            # Submitted ledgers are retained as cancelled audit records. Move
            # the source name to a non-Link field before cancellation so the
            # standard Payroll Entry flow can delete its cancelled Salary Slip.
            ledger.salary_slip_reference = ledger.salary_slip or slip_name
            ledger.salary_slip = None
            ledger.payroll_entry_reference = (
                getattr(ledger, "payroll_entry", None)
                or getattr(ledger, "payroll_entry_reference", None)
            )
            ledger.payroll_entry = None
            ledger.save(ignore_permissions=True)
            ledger.cancel()
        elif ledger.docstatus == 0:
            ledger.delete()

        # A Draft JE has no accounting impact. Delete it only after its active
        # ledger link has been cancelled/removed so standard link checks apply.
        if journal_entry and journal_entry.docstatus == 0:
            journal_entry.delete()

    process_logs = frappe.get_all(
        "Accrual Process Log",
        filters={"salary_slip": slip_name},
        pluck="name",
    )
    for log_name in process_logs:
        if not frappe.db.exists("Accrual Process Log", log_name):
            continue
        process_log = frappe.get_doc("Accrual Process Log", log_name)
        process_log.salary_slip_reference = process_log.salary_slip or slip_name
        process_log.salary_slip = None
        process_log.status = "Cancelled"
        process_log.message = "Salary Slip cancelled. Accrual reversed."
        process_log.save(ignore_permissions=True)


def create_accrual_journal_entry(ledger):
    """
    Create Journal Entry for Employee Accrual Ledger
    """

    import frappe
    from frappe.utils import flt

    settings = frappe.get_single("Accrual Settings")

    if not settings.create_journal_entry:
        return None
    employee = frappe.get_doc("Employee", ledger.employee)

    cost_center = employee.payroll_cost_center

    if not cost_center:
        frappe.throw(f"Payroll Cost Center not set for Employee {ledger.employee}")

    je = frappe.new_doc("Journal Entry")
    je.voucher_type = "Accrual Entry"
    je.company = ledger.company
    je.posting_date = ledger.posting_date

    je.user_remark = f"Employee Accrual - {ledger.employee}"

    account_party_cache = {}

    def get_party_fields_for_account(account_name):
        if account_name in account_party_cache:
            return account_party_cache[account_name]

        account_type = frappe.db.get_value("Account", account_name, "account_type")
        if account_type not in {"Receivable", "Payable"}:
            frappe.throw(
                _(
                    "Accrual Journal Entry cannot be submitted because Account {0} has Account Type {1}. "
                    "To link Party Type and Party on all rows, set Account Type to Receivable or Payable."
                ).format(
                    frappe.bold(account_name),
                    frappe.bold(account_type or "(blank)"),
                )
            )

        account_party_cache[account_name] = {
            "party_type": "Employee",
            "party": ledger.employee,
        }

        return account_party_cache[account_name]

    for row in ledger.details:

        if not flt(row.amount):
            continue

            # Debit Expense Account
        expense_row = {
            "account": row.expense_account,
            "cost_center": cost_center,
            "debit_in_account_currency": flt(row.amount),
            "credit_in_account_currency": 0,
        }
        expense_row.update(get_party_fields_for_account(row.expense_account))
        je.append("accounts", expense_row)

        # Credit Liability Account
        liability_row = {
            "account": row.liability_account,
            "cost_center": cost_center,
            "debit_in_account_currency": 0,
            "credit_in_account_currency": flt(row.amount),
        }
        liability_row.update(get_party_fields_for_account(row.liability_account))
        je.append("accounts", liability_row)

    # Save Journal Entry
    je.insert(ignore_permissions=True)

    # Auto Submit if enabled
    if settings.auto_submit_journal_entry:
        je.submit()

    # Update Ledger
    ledger.db_set("journal_entry", je.name)

    if je.docstatus == 1:
        ledger.db_set("journal_entry_status", "Submitted")
    else:
        ledger.db_set("journal_entry_status", "Draft")

    return je.name


def create_accrual_process_log(
    salary_slip,
    employee,
    accrual_advance=None,
    ledger=None,
    journal_entry=None,
    status="Success",
    message="",
):
    """
    Create Accrual Process Log
    """

    log = frappe.new_doc("Accrual Process Log")

    log.salary_slip = salary_slip
    log.salary_slip_reference = salary_slip
    log.employee = employee
    log.accrual_advance = accrual_advance
    log.status = status
    log.processed_on = frappe.utils.now()

    if ledger:
        log.employee_accrual_ledger = ledger

    if journal_entry:
        log.journal_entry = journal_entry

    log.message = message

    try:
        log.insert(ignore_permissions=True)
    except Exception:
        frappe.log_error(
            frappe.get_traceback(),
            f"Accrual Process Log creation failed for salary slip {salary_slip}",
        )
        return None

    return log.name


def get_eos_salary(salary_slip):
    """
    Calculate EOS Salary based on EOSB Settings
    """

    eos_salary = 0

    try:
        settings = frappe.get_single("EOSB Settings")

        allowed_components = []

        for row in settings.eosb_salary_components:

            if row.include_in_eosb:

                allowed_components.append(row.salary_component)

        for earning in salary_slip.earnings:

            if earning.salary_component in allowed_components:

                eos_salary += flt(earning.amount)

    except Exception:

        frappe.log_error(frappe.get_traceback(), "EOS Salary Calculation Error")

    return flt(eos_salary)
