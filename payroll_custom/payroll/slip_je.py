import frappe
from frappe.utils import flt


# ================================
# 🔹 ACCOUNT HELPERS
# ================================

def _get_payroll_payable_account_from_slip(slip):
    if slip.get("payroll_payable_account"):
        return slip.payroll_payable_account

    if slip.get("payroll_entry"):
        acc = frappe.db.get_value(
            "Payroll Entry",
            slip.payroll_entry,
            "payroll_payable_account"
        )
        if acc:
            return acc

    company = slip.get("company")

    for dt, field in [
        ("Payroll Settings", "payroll_payable_account"),
        ("Company", "default_payroll_payable_account"),
        ("Company", "default_payable_account"),
    ]:
        try:
            val = (
                frappe.db.get_single_value(dt, field)
                if dt == "Payroll Settings"
                else frappe.db.get_value(dt, company, field)
            )
            if val:
                return val
        except Exception:
            pass

    frappe.throw("Payroll Payable Account not found")


def _get_component_account(salary_component, company):
    acc = frappe.db.get_value(
        "Salary Component Account",
        {"parent": salary_component, "company": company},
        "account"
    )

    if not acc:
        try:
            if frappe.get_meta("Salary Component").has_field("account"):
                acc = frappe.db.get_value("Salary Component", salary_component, "account")
        except Exception:
            pass

    return acc


def _get_component_account_by_cost_center(salary_component, company, cost_center):
    """
    STRICT resolver:
    ONLY exact mapping allowed (no fallback)
    """

    acc = frappe.db.get_value(
        "Salary Component Cost Center Account",
        {
            "salary_component": salary_component,
            "company": company,
            "cost_center": cost_center,
        },
        "account",
    )

    if not acc:
        frappe.throw(
            f"Mapping missing for:\n"
            f"Component: {salary_component}\n"
            f"Cost Center: {cost_center}"
        )

    return acc


def _validate_account(account, title):
    if not account:
        frappe.throw(f"Account missing for {title}")

    acc_type, is_group = frappe.db.get_value(
        "Account",
        account,
        ["account_type", "is_group"]
    )

    if is_group:
        frappe.throw(f"{title}: '{account}' is a GROUP account")

    if acc_type in ("Stock", "Stock Received But Not Billed"):
        frappe.throw(
            f"{title}: '{account}' is a STOCK account.\n"
            "Use Expense / Liability account instead."
        )


# ================================
# 🔹 COST CENTER LOGIC
# ================================

def _get_employee_cost_center(employee):
    meta = frappe.get_meta("Employee")

    for f in ["payroll_cost_center", "cost_center", "default_cost_center"]:
        if meta.has_field(f):
            val = frappe.db.get_value("Employee", employee, f)
            if val:
                return val

    return None


def _get_company_cost_center(company):
    for f in ["cost_center", "default_cost_center"]:
        try:
            if frappe.get_meta("Company").has_field(f):
                val = frappe.db.get_value("Company", company, f)
                if val:
                    return val
        except Exception:
            pass

    try:
        val = frappe.db.get_single_value("Global Defaults", "default_cost_center")
        if val:
            return val
    except Exception:
        pass

    return None


def _resolve_cost_center(doc):
    # kept for compatibility (NOT USED)
    return (
        _get_employee_cost_center(doc.employee)
        or doc.get("cost_center")
        or _get_company_cost_center(doc.company)
    )


# ================================
# 🔹 MAIN JE CREATION
# ================================

def create_salary_slip_journal_entry(doc, method=None):

    rule = _get_company_rule(doc.company)
    if not rule or not rule.get("enabled"):
        return

    if doc.get("custom_salary_slip_journal_entry"):
        return

    if doc.docstatus != 1:
        return

    company = doc.company
    employee = doc.employee

    # ✅ STRICT: ONLY Employee Payroll Cost Center
    cost_center = _get_employee_cost_center(employee)

    if not cost_center:
        frappe.throw(f"Employee {employee} has no Payroll Cost Center")

    payable_account = (
        rule.get("credit_account_override")
        or _get_payroll_payable_account_from_slip(doc)
    )

    _validate_account(payable_account, "Payroll Payable")

    posting_date = doc.posting_date or doc.end_date

    je = frappe.new_doc("Journal Entry")
    je.voucher_type = "Payroll Entry"
    je.company = company
    je.posting_date = posting_date
    je.user_remark = f"Salary Slip JE: {doc.name}"

    ref_type = "Payroll Entry" if doc.get("payroll_entry") else ""
    ref_name = doc.get("payroll_entry") if doc.get("payroll_entry") else ""

    total_earnings = 0
    total_deductions = 0

    # ======================
    # 1️⃣ EARNINGS
    # ======================
    for row in doc.earnings or []:
        amount = flt(row.amount)
        if amount <= 0:
            continue

        account = _get_component_account_by_cost_center(
            row.salary_component,
            company,
            cost_center
        )

        _validate_account(account, f"Earning: {row.salary_component}")

        je.append("accounts", {
            "account": account,
            "debit_in_account_currency": amount,
            "credit_in_account_currency": 0,
            "party_type": "Employee",
            "party": employee,
            "cost_center": cost_center,
            "reference_type": ref_type,
            "reference_name": ref_name,
        })

        total_earnings += amount

    # ======================
    # 2️⃣ DEDUCTIONS
    # ======================
    for row in doc.deductions or []:
        amount = flt(row.amount)
        if amount <= 0:
            continue

        account = _get_component_account_by_cost_center(
            row.salary_component,
            company,
            cost_center
        )

        _validate_account(account, f"Deduction: {row.salary_component}")

        je.append("accounts", {
            "account": account,
            "debit_in_account_currency": 0,
            "credit_in_account_currency": amount,
            "party_type": "Employee",
            "party": employee,
            "cost_center": cost_center,
            "reference_type": ref_type,
            "reference_name": ref_name,
        })

        total_deductions += amount

    # ======================
    # 3️⃣ NET PAY
    # ======================
    net_pay = total_earnings - total_deductions

    if net_pay != 0:
        je.append("accounts", {
            "account": payable_account,
            "debit_in_account_currency": 0,
            "credit_in_account_currency": net_pay,
            "party_type": "Employee",
            "party": employee,
            "cost_center": cost_center,
            "reference_type": ref_type,
            "reference_name": ref_name,
        })

    je.flags.ignore_permissions = True
    je.insert()
    je.submit()

    if frappe.get_meta("Salary Slip").has_field("custom_salary_slip_journal_entry"):
        doc.db_set("custom_salary_slip_journal_entry", je.name, update_modified=False)


# ================================
# 🔹 CANCEL JE
# ================================

def cancel_salary_slip_journal_entry(doc, method=None):
    je_name = doc.get("custom_salary_slip_journal_entry")

    if not je_name:
        return

    if frappe.db.exists("Journal Entry", je_name):
        je = frappe.get_doc("Journal Entry", je_name)
        if je.docstatus == 1:
            je.cancel()

    if frappe.get_meta("Salary Slip").has_field("custom_salary_slip_journal_entry"):
        doc.db_set("custom_salary_slip_journal_entry", "", update_modified=False)


# ================================
# 🔹 SETTINGS
# ================================

def _get_company_rule(company):
    settings = frappe.get_single("Salary Slip JE Settings")
    rows = getattr(settings, "company_rules", []) or []

    for r in rows:
        if r.company == company:
            return r.as_dict()

    return None