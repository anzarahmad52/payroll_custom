import frappe
from frappe import _
from frappe.utils import flt


def process_salary_slip_accrual(doc, method=None):
    """
    Main Entry Point
    Called from Salary Slip on_submit hook
    """

    settings = frappe.get_single("Accrual Settings")

    if not settings.enable_accrual_processing:
        return

    if not settings.create_on_salary_slip_submit:
        return

    accruals = frappe.get_all("Accrual Advance", filters={"is_active": 1}, pluck="name")

    for accrual in accruals:
        create_employee_accrual_ledger(doc, accrual)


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

    for row in accrual_doc.components:

        if not row.is_active:
            continue

        amount = get_formula_amount(row.formula, salary_slip)

        ledger.append(
            "details",
            {
                "accrual_type": row.accrual_type,
                "accrual_advance": accrual_advance,
                "accrual_formula": row.formula,
                "amount": amount,
                "expense_account": row.expense_account,
                "liability_account": row.liability_account,
                "remarks": row.journal_entry_remark,
            },
        )

        total_amount += flt(amount)

    return total_amount


def get_formula_amount(formula_name, salary_slip):
    """
    Evaluate accrual formula using salary slip and employee values.
    """

    import frappe
    from frappe.utils import flt

    formula = frappe.get_doc("Accrual Formula", formula_name)

    employee = frappe.get_doc("Employee", salary_slip.employee)

    # Get Basic Salary
    base_salary = 0

    for earning in salary_slip.earnings:
        if earning.salary_component and earning.salary_component.lower() == "basic":
            base_salary = flt(earning.amount)
            break

    # Variables available in formula
    variables = {
        "base_salary": flt(base_salary),
        "gross_salary": flt(salary_slip.gross_pay or 0),
        "net_pay": flt(salary_slip.net_pay or 0),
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


def cancel_salary_slip_accrual(doc, method=None):

    ledgers = frappe.get_all(
        "Employee Accrual Ledger", filters={"salary_slip": doc.name}, pluck="name"
    )

    for ledger_name in ledgers:

        ledger = frappe.get_doc("Employee Accrual Ledger", ledger_name)

        # Cancel JE
        if ledger.journal_entry:
            je = frappe.get_doc("Journal Entry", ledger.journal_entry)

            if je.docstatus == 1:
                je.cancel()

        # Cancel Ledger
        if ledger.docstatus == 1:
            ledger.cancel()

        elif ledger.docstatus == 0:
            ledger.delete()

        create_accrual_process_log(
            salary_slip=doc.name,
            employee=doc.employee,
            accrual_advance=ledger.accrual_advance,
            ledger=ledger.name,
            journal_entry=ledger.journal_entry,
            status="Cancelled",
            message="Salary Slip cancelled. Accrual reversed.",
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
    je.voucher_type = "Journal Entry"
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

    log.insert(ignore_permissions=True)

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
