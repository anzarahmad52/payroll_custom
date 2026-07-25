import frappe
from frappe import _
from frappe.utils import cint, flt, getdate
from dateutil.relativedelta import relativedelta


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
    ledger.payroll_entry = salary_slip.payroll_entry
    ledger.accrual_advance = accrual_advance
    ledger.posting_date = salary_slip.posting_date

    total_amount = calculate_accruals(ledger, salary_slip, accrual_advance)

    ledger.total_accrual_amount = total_amount

    ledger.insert(ignore_permissions=True)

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

    for row in accrual_doc.components:

        if not row.is_active:
            continue

        amount = get_formula_amount(row.formula, salary_slip)
        expense_account, liability_account = get_accrual_accounts(
            accrual_advance=accrual_advance,
            accrual_type=row.accrual_type,
            company=salary_slip.company,
            cost_center=cost_center,
            default_expense_account=row.expense_account,
            default_liability_account=row.liability_account,
            account_cache=account_cache,
        )

        ledger.append(
            "details",
            {
                "accrual_type": row.accrual_type,
                "accrual_advance": accrual_advance,
                "accrual_formula": row.formula,
                "amount": amount,
                "expense_account": expense_account,
                "liability_account": liability_account,
                "remarks": row.journal_entry_remark,
            },
        )

        total_amount += flt(amount)

    return total_amount


def get_base_salary(salary_slip):
    """Return the basic salary from the salary slip earnings, if present."""

    for earning in getattr(salary_slip, "earnings", []) or []:
        if earning.salary_component and earning.salary_component.lower() == "basic":
            return flt(earning.amount)

    return flt(0)


def get_full_salary(salary_slip, employee=None):
    """Return the employee's full monthly salary for formula evaluation."""

    employee = employee or frappe.get_doc("Employee", salary_slip.employee)

    # Prefer explicit full-salary fields when available, then fall back to the
    # salary slip's gross pay and finally the basic salary for compatibility.
    for doc_obj in (salary_slip, employee):
        for fieldname in ("full_salary", "custom_full_salary", "custom_full_monthly_salary"):
            value = getattr(doc_obj, fieldname, None)
            if value not in (None, "", 0):
                return flt(value)

    if getattr(salary_slip, "gross_pay", None) not in (None, "", 0):
        return flt(salary_slip.gross_pay)

    return get_base_salary(salary_slip)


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


def get_formula_amount(formula_name, salary_slip):
    """
    Evaluate accrual formula using salary slip and employee values.

    The Python layer only provides reusable variables; business logic remains
    inside the formula expressions for backward compatibility and flexibility.
    """

    formula = frappe.get_doc("Accrual Formula", formula_name)
    employee = frappe.get_doc("Employee", salary_slip.employee)

    base_salary = get_base_salary(salary_slip)
    full_salary = get_full_salary(salary_slip, employee=employee)
    service_period = get_service_period(employee, salary_slip.posting_date)
    contract_years = flt(getattr(employee, "custom_tunover_of_contract", 0) or 0)
    nationality = (frappe.db.get_value("Employee", employee.name, "custom_nationality") or "").strip()
    vacation_days = frappe.db.get_value(
        "Employee",
        employee.name,
        "custom_vacation_days_per_year"
    ) or 0

    variables = {
        "full_salary": flt(full_salary),
        "eos_salary": flt(full_salary),
        "gross_salary": flt(getattr(salary_slip, "gross_pay", 0) or 0),
        "net_pay": flt(getattr(salary_slip, "net_pay", 0) or 0),
        "base_salary": flt(base_salary),
        "service_years": cint(service_period.get("service_years", 0)),
        "service_months": cint(service_period.get("service_months", 0)),
        "service_days": cint(service_period.get("service_days", 0)),
        "contract_years": contract_years,
        "nationality": nationality,
        "vacation_days": vacation_days,
        "ticket_amount": flt(getattr(employee, "custom_ticket_amount", 0) or 0),
        "iqama_amount": flt(getattr(employee, "custom_iqama_amount", 0) or 0),
        "medical_amount": flt(getattr(employee, "custom_medical_amount", 0) or 0),
    }

    try:
        amount = frappe.safe_eval(formula.formula_expression, None, variables)

        return flt(amount)

    except Exception:
        frappe.log_error(
            frappe.get_traceback(), f"Accrual Formula Error - {formula_name}"
        )

        frappe.throw(f"Error evaluating Accrual Formula: {formula_name}")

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
    employee = getattr(doc, "employee", None)

    ledgers = frappe.get_all(
        "Employee Accrual Ledger", filters={"salary_slip": slip_name}, pluck="name"
    )

    for ledger_name in ledgers:
        try:
            if not frappe.db.exists("Employee Accrual Ledger", ledger_name):
                frappe.log_error(
                    f"Skipping missing Employee Accrual Ledger during cancellation: {ledger_name}",
                    "Accrual cancellation skipped",
                )
                continue

            ledger = frappe.get_doc("Employee Accrual Ledger", ledger_name)
            journal_entry_name = ledger.journal_entry or ""

            try:
                if journal_entry_name and frappe.db.exists("Journal Entry", journal_entry_name):
                    je = frappe.get_doc("Journal Entry", journal_entry_name)
                    if je.docstatus == 1:
                        je.cancel()
            except Exception:
                frappe.log_error(
                    frappe.get_traceback(),
                    f"Accrual JE cancellation failed for ledger {ledger_name}",
                )

            try:
                if ledger.docstatus == 1:
                    ledger.cancel()
                elif ledger.docstatus == 0:
                    ledger.delete()
            except Exception:
                frappe.log_error(
                    frappe.get_traceback(),
                    f"Accrual ledger cancellation failed for {ledger_name}",
                )

            create_accrual_process_log(
                salary_slip=slip_name,
                employee=employee,
                accrual_advance=ledger.accrual_advance,
                ledger=ledger_name,
                journal_entry=journal_entry_name,
                status="Cancelled",
                message="Salary Slip cancelled. Accrual reversed.",
            )
        except Exception:
            frappe.log_error(
                frappe.get_traceback(),
                f"Accrual cancellation failed for salary slip {slip_name} and ledger {ledger_name}",
            )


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

    for row in ledger.details:

        if not flt(row.amount):
            continue

            # Debit Expense Account
        je.append(
            "accounts",
            {
                "account": row.expense_account,
                "party_type": "Employee",
                "party": ledger.employee,
                "cost_center": cost_center,
                "debit_in_account_currency": flt(row.amount),
                "credit_in_account_currency": 0,
            },
        )

        # Credit Liability Account
        je.append(
            "accounts",
            {
                "account": row.liability_account,
                "party_type": "Employee",
                "party": ledger.employee,
                "cost_center": cost_center,
                "debit_in_account_currency": 0,
                "credit_in_account_currency": flt(row.amount),
            },
        )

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
