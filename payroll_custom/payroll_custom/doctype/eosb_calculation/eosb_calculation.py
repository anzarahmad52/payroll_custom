# /payroll_custom/payroll_custom/doctype/eosb_calculation/eosb_calculation.py

import calendar
import json
import math
from collections.abc import Mapping
from datetime import timedelta
from decimal import Decimal
from numbers import Real

import frappe
from frappe import _
from dateutil.relativedelta import relativedelta
from erpnext.setup.utils import get_exchange_rate

from frappe.model.document import Document
from frappe.utils import flt, getdate

from payroll_custom.payroll_custom.doctype.eosb_settings.eosb_settings import validate_eosb_settings


FULL_AND_FINAL_FIELDS = (
    "name",
    "employee",
    "date_of_joining",
    "relieving_date",
    "transaction_date",
    "company",
    "status",
    "docstatus",
    "total_payable_amount",
    "total_receivable_amount",
    "total_asset_recovery_cost",
)

FULL_AND_FINAL_ROW_FIELDS = (
    "component",
    "reference_document_type",
    "reference_document",
    "account",
    "amount",
    "status",
    "remark",
    "paid_via_salary_slip",
)

FULL_AND_FINAL_ASSET_FIELDS = (
    "reference",
    "asset_name",
    "date",
    "actual_cost",
    "cost",
    "account",
    "action",
    "status",
    "description",
)

ACCRUAL_LEDGER_FIELDS = (
    "name",
    "employee",
    "company",
    "salary_slip",
    "docstatus",
    "amended_from",
    "journal_entry",
)

EOS_ACCRUAL_DETAIL_FIELDS = (
    "name",
    "parent",
    "accrual_type",
    "amount",
)

EMPLOYEE_ADVANCE_FIELDS = (
    "name",
    "employee",
    "company",
    "docstatus",
    "advance_account",
    "paid_amount",
    "claimed_amount",
    "return_amount",
)

EOSB_LIFECYCLE_STATES = ("Draft", "Calculated", "Approved", "Synced to FnF")
EOSB_PROTECTED_STATES = {"Approved", "Synced to FnF"}
EOSB_FINANCIAL_FIELDS = (
    "employee",
    "employee_separation",
    "company",
    "date_of_joining",
    "relieving_date",
    "termination_type",
    "reason_for_termination",
    "last_salary_slip",
    "salary_basis_effective_date",
    "salary_structure_assignment",
    "salary_structure",
    "salary_basis_details",
    "service_years",
    "service_months",
    "service_days",
    "eos_salary",
    "gross_eos_amount",
    "eosb_entitlement_percentage",
    "final_eos_amount",
    "accrued_eos_balance",
    "adjustment_amount",
    "settlement_amount",
)

EOSB_SALARY_BASIS_SOURCE = "EOSB Settings.eosb_salary_components"

FULL_ENTITLEMENT_REASONS = {
    "Article 81 Resignation": "Article 81",
    "End of Fixed Term Contract": "Full EOS Entitlement",
    "Employer Termination": "Full EOS Entitlement",
    "Retirement": "Full EOS Entitlement",
    "Death": "Full EOS Entitlement",
    "Force Majeure": "Full EOS Entitlement",
    "Business Closure": "Full EOS Entitlement",
    "Mutual Agreement": "Full EOS Entitlement",
}

TERMINATION_TYPE_BY_REASON = {
    "Resignation": "Resignation",
    "Article 81 Resignation": "Resignation",
    "Article 80 Termination": "Termination",
    "Employer Termination": "Termination",
    "End of Fixed Term Contract": "End Contract",
}

SUPPORTED_TERMINATION_REASONS = {
    "Resignation",
    "Article 80 Termination",
    *FULL_ENTITLEMENT_REASONS,
}


def _get_effective_salary_structure_assignment(employee, company, effective_date):
    assignments = frappe.get_all(
        "Salary Structure Assignment",
        filters={
            "employee": employee,
            "company": company,
            "docstatus": 1,
            "from_date": ("<=", effective_date),
        },
        fields=["name", "from_date"],
        order_by="from_date desc, name desc",
        limit_page_length=2,
    )
    if not assignments:
        frappe.throw(
            _(
                "No submitted Salary Structure Assignment exists for Employee {0}, "
                "Company {1}, effective on {2}."
            ).format(employee, company, effective_date)
        )

    latest_date = getdate(assignments[0].from_date)
    latest = [row.name for row in assignments if getdate(row.from_date) == latest_date]
    if len(latest) != 1:
        frappe.throw(
            _(
                "Employee {0} has multiple submitted Salary Structure Assignments effective from {1}: {2}."
            ).format(employee, latest_date, ", ".join(sorted(latest)))
        )

    assignment = frappe.get_doc("Salary Structure Assignment", latest[0])
    if assignment.employee != employee or assignment.company != company:
        frappe.throw(_("Resolved Salary Structure Assignment does not match the EOSB employee and company."))
    return assignment


def _evaluate_contractual_salary_components(employee, company, effective_date, assignment, components):
    structure = frappe.get_doc("Salary Structure", assignment.salary_structure)
    if structure.docstatus != 1 or getattr(structure, "is_active", None) != "Yes":
        frappe.throw(_("Salary Structure {0} must be submitted and active.").format(structure.name))
    if structure.company != company:
        frappe.throw(
            _("Salary Structure {0} belongs to company {1}, not {2}.").format(
                structure.name, structure.company, company
            )
        )
    if getattr(structure, "payroll_frequency", None) != "Monthly":
        frappe.throw(
            _("Salary Structure {0} must use Monthly payroll frequency for the EOSB monthly wage basis.").format(
                structure.name
            )
        )

    structure_components = [row.salary_component for row in structure.earnings]
    missing = [component for component in components if component not in structure_components]
    if missing:
        frappe.throw(
            _(
                "Salary Structure {0} cannot resolve configured EOSB Salary Components: {1}. "
                "Update EOSB Settings or the effective Salary Structure before recalculating."
            ).format(structure.name, ", ".join(missing))
        )

    preview = frappe.new_doc("Salary Slip")
    preview.employee = employee
    preview.company = company
    preview.salary_structure = structure.name
    preview.start_date = effective_date
    preview.end_date = effective_date
    preview.total_working_days = 1
    preview.payment_days = 1
    preview.exchange_rate = 1
    preview._salary_structure_assignment = frappe._dict(assignment.as_dict())
    preview._salary_structure_doc = structure
    preview.add_structure_components("earnings")

    company_currency = frappe.get_cached_value("Company", company, "default_currency")
    assignment_currency = assignment.currency or structure.currency or company_currency
    if not company_currency or not assignment_currency:
        frappe.throw(_("Unable to resolve currencies for Salary Structure Assignment {0}.").format(assignment.name))
    exchange_rate = 1
    if assignment_currency != company_currency:
        exchange_rate = get_exchange_rate(assignment_currency, company_currency, effective_date)
        if not isinstance(exchange_rate, Real) or isinstance(exchange_rate, bool) or not math.isfinite(exchange_rate) or exchange_rate <= 0:
            frappe.throw(
                _("Unable to resolve a valid exchange rate from {0} to {1} on {2}.").format(
                    assignment_currency, company_currency, effective_date
                )
            )

    evaluated = {}
    for row in preview.earnings:
        if row.salary_component not in components:
            continue
        if row.salary_component in evaluated:
            frappe.throw(
                _("Salary Structure {0} produced duplicate EOSB Salary Component {1}.").format(
                    structure.name, row.salary_component
                )
            )
        amount = row.default_amount if row.default_amount is not None else row.amount
        if not isinstance(amount, Real) or isinstance(amount, bool) or not math.isfinite(amount):
            frappe.throw(
                _("Salary Structure {0} produced an invalid amount for EOSB Salary Component {1}.").format(
                    structure.name, row.salary_component
                )
            )
        evaluated[row.salary_component] = flt(amount) * exchange_rate

    unresolved = [component for component in components if component not in evaluated]
    if unresolved:
        frappe.throw(
            _(
                "Salary Structure {0} did not produce applicable amounts for configured EOSB Salary Components: {1}."
            ).format(structure.name, ", ".join(unresolved))
        )

    total = round(sum(evaluated.values()), 2)
    if total <= 0:
        frappe.throw(
            _("Contractual EOSB wage resolved from Salary Structure {0} must be greater than zero.").format(
                structure.name
            )
        )
    return structure, evaluated, total


def _validate_full_and_final_child_rows(rows, statement_name, child_label):
    if not isinstance(rows, list):
        frappe.throw(
            _("Full and Final Statement {0} returned an invalid {1} result structure.").format(
                statement_name, child_label
            )
        )

    for row_number, row in enumerate(rows, start=1):
        if not isinstance(row, Mapping):
            frappe.throw(
                _("Full and Final Statement {0} has an invalid {1} row at position {2}.").format(
                    statement_name, child_label, row_number
                )
            )

    return rows


def _get_full_and_final_child_rows(
    doctype, filters, fields, statement_name, child_label
):
    try:
        rows = frappe.get_all(
            doctype,
            filters=filters,
            fields=fields,
            order_by="idx",
        )
    except frappe.QueryTimeoutError as error:
        raise frappe.ValidationError(
            _("Unable to read {0} for Full and Final Statement {1}: {2}").format(
                child_label, statement_name, error
            )
        ) from error

    return _validate_full_and_final_child_rows(rows, statement_name, child_label)


class EOSBCalculation(Document):

    def validate(self):
        previous = EOSBCalculation.validate_lifecycle(self)
        if previous and previous.workflow_status in EOSB_PROTECTED_STATES:
            EOSBCalculation.validate_approved_financial_values(self, previous)
            return

        self.validate_required_inputs()
        self.validate_termination_consistency()
        self.validate_employee_reference()
        self.validate_date_order()
        self.calculate_service_period()
        self.fetch_last_salary_slip()
        self.validate_salary_slip()
        self.validate_eosb_configuration()
        self.validate_employee_separation()
        self.validate_unique_active_calculation()
        self.calculate_eosb()
        self.workflow_status = (
            "Approved"
            if getattr(getattr(self, "flags", None), "eosb_lifecycle_action", None) == "approve"
            else "Calculated"
        )

    def validate_lifecycle(self):
        state = getattr(self, "workflow_status", None) or "Draft"
        if state not in EOSB_LIFECYCLE_STATES:
            frappe.throw(
                _("EOSB Workflow Status {0} is invalid.").format(state)
            )

        get_previous = getattr(self, "get_doc_before_save", None)
        previous = get_previous() if callable(get_previous) else None
        if not previous:
            return None

        previous_state = getattr(previous, "workflow_status", None) or "Draft"
        action = getattr(getattr(self, "flags", None), "eosb_lifecycle_action", None)
        allowed_transition = (
            state == previous_state
            or (previous_state in {"Draft", "Calculated"} and state == "Calculated")
            or (previous_state == "Calculated" and state == "Approved" and action == "approve")
            or (
                previous_state in {"Approved", "Synced to FnF"}
                and state == "Synced to FnF"
                and action == "sync"
            )
            or (
                previous_state in EOSB_PROTECTED_STATES
                and state == "Calculated"
                and action == "reset"
            )
        )
        if not allowed_transition:
            frappe.throw(
                _(
                    "EOSB lifecycle transition from {0} to {1} is not allowed. "
                    "Use the EOSB lifecycle actions."
                ).format(previous_state, state)
            )

        return previous

    def validate_approved_financial_values(self, previous):
        action = getattr(getattr(self, "flags", None), "eosb_lifecycle_action", None)
        if action == "reset":
            return

        changed_fields = [
            fieldname
            for fieldname in EOSB_FINANCIAL_FIELDS
            if getattr(self, fieldname, None) != getattr(previous, fieldname, None)
        ]
        if (
            getattr(previous, "workflow_status", None) == "Synced to FnF"
            and getattr(self, "full_and_final_statement", None)
            != getattr(previous, "full_and_final_statement", None)
        ):
            changed_fields.append("full_and_final_statement")
        if changed_fields:
            frappe.throw(
                _(
                    "Approved EOSB financial values are frozen. Reset approval before changing: {0}."
                ).format(", ".join(changed_fields))
            )

    @frappe.whitelist()
    def approve_eosb(self):
        if getattr(self, "workflow_status", None) == "Approved":
            return getattr(self, "journal_entry", None)
        if getattr(self, "workflow_status", None) != "Calculated":
            frappe.throw(_("Only a Calculated EOSB can be approved."))
        if self.is_new():
            frappe.throw(_("Save the EOSB Calculation before approval."))

        stored = frappe.db.get_value(
            "EOSB Calculation",
            self.name,
            ["workflow_status", "journal_entry"],
            as_dict=True,
            for_update=True,
        )
        if not stored:
            frappe.throw(_("EOSB Calculation {0} no longer exists.").format(self.name))
        if stored.workflow_status in EOSB_PROTECTED_STATES:
            self.workflow_status = stored.workflow_status
            self.journal_entry = stored.journal_entry
            return stored.journal_entry

        self.flags.eosb_lifecycle_action = "approve"
        self.workflow_status = "Approved"
        self.save()
        journal_entry = self.create_final_true_up_journal_entry()
        if journal_entry:
            self.save()
        return getattr(self, "journal_entry", None)

    @frappe.whitelist()
    def reset_approval(self):
        if getattr(self, "workflow_status", None) not in EOSB_PROTECTED_STATES:
            frappe.throw(_("Only an Approved or Synced EOSB can be reset."))
        if getattr(self, "journal_entry", None):
            try:
                journal_entry = frappe.get_doc("Journal Entry", self.journal_entry)
            except frappe.DoesNotExistError:
                frappe.throw(
                    _("EOSB true-up Journal Entry {0} no longer exists.").format(self.journal_entry)
                )
            if journal_entry.docstatus != 2:
                frappe.throw(
                    _(
                        "Cancel the EOSB true-up Journal Entry {0} before resetting approval."
                    ).format(self.journal_entry)
                )
            self.journal_entry = None

        statement = self.get_linked_full_and_final(required=False)
        if statement and statement.docstatus != 0:
            frappe.throw(
                _(
                    "Full and Final Statement {0} is not Draft. Use the standard cancel/amend lifecycle "
                    "before resetting EOSB approval."
                ).format(statement.name)
            )
        if statement:
            rows = self.get_eosb_payable_rows(statement)
            for row in rows:
                statement.remove(row)
            if rows:
                statement.save()

        self.flags.eosb_lifecycle_action = "reset"
        self.workflow_status = "Calculated"
        self.save()

    def validate_eosb_account(self, account_name, root_type, label):
        if not account_name:
            frappe.throw(_("EOSB Settings requires {0}.").format(label))
        try:
            account = frappe.get_cached_doc("Account", account_name)
        except frappe.DoesNotExistError:
            frappe.throw(_("Configured {0} {1} does not exist.").format(label, account_name))

        if getattr(account, "company", None) != self.company:
            frappe.throw(
                _("Configured {0} {1} belongs to company {2}, not {3}.").format(
                    label, account_name, getattr(account, "company", None), self.company
                )
            )
        if getattr(account, "disabled", 0):
            frappe.throw(_("Configured {0} {1} is disabled.").format(label, account_name))
        if getattr(account, "is_group", 0):
            frappe.throw(_("Configured {0} {1} must be a ledger account.").format(label, account_name))
        if getattr(account, "root_type", None) != root_type:
            frappe.throw(
                _("Configured {0} {1} must have root type {2}.").format(
                    label, account_name, root_type
                )
            )

    def resolve_employee_cost_center(self):
        try:
            employee = frappe.get_cached_doc("Employee", self.employee)
        except frappe.DoesNotExistError:
            frappe.throw(_("Employee {0} no longer exists.").format(self.employee))

        if getattr(employee, "name", None) != self.employee:
            frappe.throw(
                _("Loaded Employee {0} does not match EOSB Employee {1}.").format(
                    getattr(employee, "name", None), self.employee
                )
            )
        if getattr(employee, "company", None) != self.company:
            frappe.throw(
                _("Employee {0} belongs to company {1}, not {2}.").format(
                    self.employee, getattr(employee, "company", None), self.company
                )
            )

        cost_center_name = getattr(employee, "payroll_cost_center", None)
        if not cost_center_name:
            frappe.throw(
                _(
                    "Unable to determine Cost Center for Employee {0}. Configure the employee "
                    "Payroll Cost Center before creating the EOSB Journal Entry."
                ).format(self.employee)
            )

        try:
            cost_center = frappe.get_cached_doc("Cost Center", cost_center_name)
        except frappe.DoesNotExistError:
            frappe.throw(_("Employee Cost Center {0} no longer exists.").format(cost_center_name))

        if getattr(cost_center, "company", None) != self.company:
            frappe.throw(
                _("Employee Cost Center {0} belongs to company {1}, not {2}.").format(
                    cost_center_name, getattr(cost_center, "company", None), self.company
                )
            )
        if getattr(cost_center, "disabled", 0):
            frappe.throw(_("Employee Cost Center {0} is disabled.").format(cost_center_name))
        if getattr(cost_center, "is_group", 0):
            frappe.throw(
                _("Employee Cost Center {0} must be a leaf Cost Center.").format(cost_center_name)
            )

        return cost_center_name

    def create_final_true_up_journal_entry(self):
        if getattr(self, "journal_entry", None):
            if not frappe.db.exists("Journal Entry", self.journal_entry):
                frappe.throw(
                    _("EOSB true-up Journal Entry {0} no longer exists.").format(self.journal_entry)
                )
            return self.journal_entry

        settings = frappe.get_single("EOSB Settings")
        if not getattr(settings, "auto_create_journal_entry", 0):
            return None

        amount = getattr(self, "adjustment_amount", None)
        if (
            not isinstance(amount, Real)
            or isinstance(amount, bool)
            or not math.isfinite(amount)
        ):
            frappe.throw(_("EOSB Adjustment Amount must be a finite numeric value before approval."))
        if round(amount, 2) == 0:
            return None

        expense_account = getattr(settings, "eos_expense_account", None)
        liability_account = getattr(settings, "eos_liability_account", None)
        self.validate_eosb_account(expense_account, "Expense", "EOS Expense Account")
        self.validate_eosb_account(liability_account, "Liability", "EOS Liability Account")
        cost_center = self.resolve_employee_cost_center()

        absolute_amount = abs(round(amount, 2))
        remark_template = getattr(settings, "journal_entry_remark", None) or "EOSB True-up - {employee}"
        try:
            remark = remark_template.format(
                employee=self.employee,
                eosb_calculation=self.name,
            )
        except (KeyError, ValueError) as error:
            raise frappe.ValidationError(
                _("EOSB Journal Entry Remark template is invalid: {0}").format(error)
            ) from error

        journal_entry = frappe.new_doc("Journal Entry")
        journal_entry.voucher_type = "Journal Entry"
        journal_entry.company = self.company
        journal_entry.posting_date = self.relieving_date
        journal_entry.user_remark = remark
        expense_row = {
            "account": expense_account,
            "cost_center": cost_center,
            "debit_in_account_currency": absolute_amount if amount > 0 else 0,
            "credit_in_account_currency": absolute_amount if amount < 0 else 0,
        }
        liability_row = {
            "account": liability_account,
            "debit_in_account_currency": absolute_amount if amount < 0 else 0,
            "credit_in_account_currency": absolute_amount if amount > 0 else 0,
        }
        debit_row, credit_row = (
            (expense_row, liability_row) if amount > 0 else (liability_row, expense_row)
        )
        journal_entry.append("accounts", debit_row)
        journal_entry.append("accounts", credit_row)
        journal_entry.insert()
        if getattr(settings, "auto_submit_journal_entry", 0):
            journal_entry.submit()

        self.journal_entry = journal_entry.name
        return journal_entry.name

    def get_linked_full_and_final(self, required=True, for_update=False):
        statement_name = getattr(self, "full_and_final_statement", None)
        if not statement_name:
            if required:
                frappe.throw(_("Select a Full and Final Statement before synchronizing EOSB."))
            return None
        if for_update:
            existing_name = frappe.db.get_value(
                "Full and Final Statement",
                statement_name,
                "name",
                for_update=True,
            )
            if not existing_name:
                frappe.throw(
                    _("Full and Final Statement {0} no longer exists.").format(statement_name)
                )
        try:
            statement = frappe.get_doc("Full and Final Statement", statement_name)
        except frappe.DoesNotExistError:
            frappe.throw(
                _("Full and Final Statement {0} no longer exists.").format(statement_name)
            )

        if statement.employee != self.employee:
            frappe.throw(
                _("Full and Final Statement {0} belongs to employee {1}, not EOSB employee {2}.").format(
                    statement_name, statement.employee, self.employee
                )
            )
        statement_company = getattr(statement, "company", None)
        if statement_company and statement_company != self.company:
            frappe.throw(
                _("Full and Final Statement {0} belongs to company {1}, not EOSB company {2}.").format(
                    statement_name, statement_company, self.company
                )
            )
        if statement.docstatus == 2:
            frappe.throw(_("Full and Final Statement {0} is cancelled.").format(statement_name))
        return statement

    def get_eosb_payable_rows(self, statement):
        return [
            row
            for row in (getattr(statement, "payables", None) or [])
            if getattr(row, "reference_document_type", None) == self.doctype
            and getattr(row, "reference_document", None) == self.name
        ]

    def get_outstanding_employee_advances(self):
        try:
            advances = frappe.get_all(
                "Employee Advance",
                filters={
                    "employee": self.employee,
                    "company": self.company,
                    "docstatus": 1,
                },
                fields=EMPLOYEE_ADVANCE_FIELDS,
                order_by="posting_date, creation, name",
            )
        except frappe.QueryTimeoutError as error:
            raise frappe.ValidationError(
                _("Unable to read outstanding Employee Advances for employee {0}: query timed out.").format(
                    self.employee
                )
            ) from error

        if not isinstance(advances, list):
            frappe.throw(
                _("Employee Advance query for employee {0} returned an invalid result structure.").format(
                    self.employee
                )
            )

        outstanding = []
        seen_names = set()
        for advance in advances:
            if not isinstance(advance, Mapping):
                frappe.throw(_("Employee Advance source has an invalid result structure."))
            advance = dict(advance)
            advance_name = advance.get("name")
            if not isinstance(advance_name, str) or not advance_name.strip():
                frappe.throw(_("Employee Advance source is missing a valid document name."))
            if advance_name in seen_names:
                frappe.throw(_("Employee Advance {0} was returned more than once.").format(advance_name))
            seen_names.add(advance_name)
            if (
                advance.get("employee") != self.employee
                or advance.get("company") != self.company
                or advance.get("docstatus") != 1
            ):
                frappe.throw(
                    _("Employee Advance {0} does not belong to the submitted EOSB employee/company scope.").format(
                        advance_name
                    )
                )

            amounts = []
            for fieldname in ("paid_amount", "claimed_amount", "return_amount"):
                value = advance.get(fieldname)
                if value is None:
                    value = 0
                if (
                    not isinstance(value, (Real, Decimal))
                    or isinstance(value, bool)
                    or not math.isfinite(value)
                ):
                    frappe.throw(
                        _("Employee Advance {0} has an invalid {1}.").format(
                            advance_name, fieldname
                        )
                    )
                amounts.append(value)

            recoverable = amounts[0] - amounts[1] - amounts[2]
            if not math.isfinite(recoverable):
                frappe.throw(
                    _("Employee Advance {0} recoverable balance must be finite.").format(advance_name)
                )
            if recoverable > 0:
                if not advance.get("advance_account"):
                    frappe.throw(
                        _("Employee Advance {0} is missing its Advance Account.").format(advance_name)
                    )
                self.validate_eosb_account(
                    advance["advance_account"],
                    "Asset",
                    _("Employee Advance {0} Account").format(advance_name),
                )
                advance["recoverable_amount"] = recoverable
                outstanding.append(advance)

        return outstanding

    def synchronize_employee_advance_receivables(self, statement):
        outstanding = self.get_outstanding_employee_advances()
        outstanding_by_name = {row["name"]: row for row in outstanding}
        referenced_rows = {}
        placeholders = []
        for row in (getattr(statement, "receivables", None) or []):
            if getattr(row, "reference_document_type", None) != "Employee Advance":
                continue
            reference = getattr(row, "reference_document", None)
            if reference:
                referenced_rows.setdefault(reference, []).append(row)
            elif getattr(row, "component", None) == "Employee Advance":
                placeholders.append(row)

        duplicates = sorted(
            reference for reference, rows in referenced_rows.items() if len(rows) > 1
        )
        if duplicates:
            frappe.throw(
                _("Full and Final Statement {0} contains duplicate Employee Advance rows: {1}.").format(
                    statement.name, ", ".join(duplicates)
                )
            )
        if len(placeholders) > 1:
            frappe.throw(
                _("Full and Final Statement {0} contains multiple Employee Advance placeholders.").format(
                    statement.name
                )
            )

        for reference, rows in referenced_rows.items():
            if reference not in outstanding_by_name:
                statement.remove(rows[0])

        available_placeholder = placeholders[0] if placeholders else None
        for advance in outstanding:
            existing = referenced_rows.get(advance["name"])
            if existing:
                receivable = existing[0]
            elif available_placeholder:
                receivable = available_placeholder
                available_placeholder = None
            else:
                receivable = statement.append("receivables", {})

            receivable.component = "Employee Advance"
            receivable.reference_document_type = "Employee Advance"
            receivable.reference_document = advance["name"]
            receivable.account = advance["advance_account"]
            receivable.amount = advance["recoverable_amount"]
            receivable.status = "Settled"
            receivable.paid_via_salary_slip = 0
            receivable.remark = "Outstanding Employee Advance {0}".format(advance["name"])

        if available_placeholder and not outstanding:
            statement.remove(available_placeholder)

    @frappe.whitelist()
    def sync_eosb_to_full_and_final(self):
        if getattr(self, "workflow_status", None) not in {"Approved", "Synced to FnF"}:
            frappe.throw(_("Approve the EOSB Calculation before synchronizing to Full and Final."))
        if self.is_new():
            frappe.throw(_("Save the EOSB Calculation before synchronizing to Full and Final."))

        statement = self.get_linked_full_and_final(for_update=True)
        if statement.docstatus == 1:
            frappe.throw(
                _(
                    "Full and Final Statement {0} is submitted. Cancel and amend it through the "
                    "standard lifecycle before changing EOSB."
                ).format(statement.name)
            )

        settings = frappe.get_single("EOSB Settings")
        liability_account = getattr(settings, "eos_liability_account", None)
        self.validate_eosb_account(liability_account, "Liability", "EOS Liability Account")

        eosb_rows = self.get_eosb_payable_rows(statement)
        if len(eosb_rows) > 1:
            frappe.throw(
                _("Full and Final Statement {0} contains duplicate EOSB payable rows.").format(
                    statement.name
                )
            )

        appended_payable = False
        if eosb_rows:
            payable = eosb_rows[0]
        else:
            gratuity_rows = [
                row
                for row in (getattr(statement, "payables", None) or [])
                if getattr(row, "component", None) == "Gratuity"
            ]
            linked_gratuity_rows = [
                row for row in gratuity_rows if getattr(row, "reference_document", None)
            ]
            if linked_gratuity_rows:
                frappe.throw(
                    _(
                        "Full and Final Statement {0} already contains a linked standard Gratuity payable. "
                        "Remove the competing Gratuity source before synchronizing EOSB."
                    ).format(statement.name)
                )
            if len(gratuity_rows) > 1:
                frappe.throw(
                    _("Full and Final Statement {0} contains multiple Gratuity placeholders.").format(
                        statement.name
                    )
                )
            if gratuity_rows:
                payable = gratuity_rows[0]
            else:
                payable = statement.append("payables", {})
                appended_payable = True

        synchronized_fields = {
            "component": "Gratuity",
            "reference_document_type": self.doctype,
            "reference_document": self.name,
            "account": liability_account,
            "amount": self.final_eos_amount,
            "status": "Settled",
            "paid_via_salary_slip": 0,
            "remark": "EOSB payable from EOSB Calculation {0}".format(self.name),
        }
        original_values = {
            fieldname: getattr(payable, fieldname, None)
            for fieldname in synchronized_fields
        }
        original_receivables = list(getattr(statement, "receivables", None) or [])
        original_receivable_values = {
            id(row): {
                fieldname: getattr(row, fieldname, None)
                for fieldname in FULL_AND_FINAL_ROW_FIELDS
            }
            for row in original_receivables
        }
        try:
            for fieldname, value in synchronized_fields.items():
                setattr(payable, fieldname, value)
            self.synchronize_employee_advance_receivables(statement)
            statement.save()
        except Exception:
            if appended_payable:
                statement.remove(payable)
            else:
                for fieldname, value in original_values.items():
                    setattr(payable, fieldname, value)
            statement.receivables[:] = original_receivables
            for row in original_receivables:
                for fieldname, value in original_receivable_values[id(row)].items():
                    setattr(row, fieldname, value)
            raise

        self.flags.eosb_lifecycle_action = "sync"
        self.workflow_status = "Synced to FnF"
        self.save()
        return statement.name

    def validate_required_inputs(self):
        required_fields = (
            ("employee", _("Employee")),
            ("date_of_joining", _("Date of Joining")),
            ("relieving_date", _("Relieving Date")),
            ("reason_for_termination", _("Reason for Termination")),
        )
        missing_fields = [
            label
            for fieldname, label in required_fields
            if not str(getattr(self, fieldname, None) or "").strip()
        ]

        if missing_fields:
            frappe.throw(
                _(
                    "EOSB calculation requires {0}. Complete the missing field(s) before calculating EOSB."
                ).format(", ".join(missing_fields))
            )

    def validate_termination_reason(self):
        reason = getattr(self, "reason_for_termination", None)
        if (
            not isinstance(reason, str)
            or reason != reason.strip()
            or reason not in SUPPORTED_TERMINATION_REASONS
        ):
            frappe.throw(
                _(
                    "Termination reason {0} is unsupported or invalid. Select a supported "
                    "Reason for Termination before calculating EOSB."
                ).format(reason)
            )

        return reason

    def validate_termination_consistency(self):
        reason = EOSBCalculation.validate_termination_reason(self)
        expected_type = TERMINATION_TYPE_BY_REASON.get(reason)
        termination_type = getattr(self, "termination_type", None)

        if expected_type and termination_type != expected_type:
            frappe.throw(
                _(
                    "Termination Type {0} is incompatible with Reason for Termination {1}. "
                    "Select Termination Type {2}."
                ).format(termination_type, reason, expected_type)
            )

    def validate_employee_reference(self):
        if not isinstance(self.employee, str):
            frappe.throw(
                _("Employee reference {0} is invalid. Select an existing Employee.").format(
                    self.employee
                )
            )

        if not frappe.db.exists("Employee", self.employee):
            frappe.throw(
                _("Employee {0} does not exist. Select an existing Employee.").format(
                    self.employee
                )
            )

    def validate_date_order(self):
        joining_date = getdate(self.date_of_joining)
        relieving_date = getdate(self.relieving_date)
        invalid_fields = [
            label
            for value, label in (
                (joining_date, _("Date of Joining")),
                (relieving_date, _("Relieving Date")),
            )
            if value is None
        ]
        if invalid_fields:
            frappe.throw(
                _("EOSB calculation requires a valid date for {0}.").format(
                    ", ".join(invalid_fields)
                )
            )

        if relieving_date < joining_date:
            frappe.throw(
                _(
                    "Relieving Date cannot be before Date of Joining. "
                    "Correct the dates before calculating EOSB."
                )
            )

    def calculate_service_period(self):
        if not self.date_of_joining or not self.relieving_date:
            return

        doj = getdate(self.date_of_joining)
        rel = getdate(self.relieving_date)

        exclusive_duration = relativedelta(rel, doj)
        is_exact_calendar_boundary = rel != doj and exclusive_duration.days == 0
        duration = (
            exclusive_duration
            if is_exact_calendar_boundary
            else relativedelta(rel + timedelta(days=1), doj)
        )

        years = duration.years
        months = duration.months
        days = duration.days
        residual_month = doj + relativedelta(years=years, months=months)
        days_in_residual_month = calendar.monthrange(
            residual_month.year, residual_month.month
        )[1]

        self.service_years = round(
            years + (months / 12) + (days / days_in_residual_month / 12),
            3,
        )
        self.service_months = months
        self.service_days = days

        self.service_period_text = f"{years} Years {months} Months {days} Days"

    def fetch_last_salary_slip(self):
        if not self.employee:
            return

        salary_slip = frappe.db.get_value(
            "Salary Slip",
            {"employee": self.employee, "docstatus": 1},
            "name",
            order_by="end_date desc",
        )

        self.last_salary_slip = salary_slip

    def validate_salary_slip(self):
        if not self.last_salary_slip:
            return
        salary_slip = frappe.get_doc("Salary Slip", self.last_salary_slip)
        if salary_slip.docstatus != 1:
            frappe.throw(_("Salary Slip {0} must be submitted.").format(self.last_salary_slip))
        if salary_slip.employee != self.employee or salary_slip.company != self.company:
            frappe.throw(
                _("Salary Slip {0} does not match the EOSB employee and company.").format(
                    self.last_salary_slip
                )
            )

    def validate_eosb_configuration(self):
        settings = frappe.get_single("EOSB Settings")
        if getattr(settings, "enable_eosb_processing", 1) == 0:
            frappe.throw(
                _(
                    "EOSB Processing is disabled in EOSB Settings. Enable it before calculating EOSB."
                )
            )
        self._configured_eosb_salary_components = validate_eosb_settings(settings)

    def validate_employee_separation(self):
        if not getattr(self, "employee_separation", None):
            return

        separation_employee = frappe.db.get_value(
            "Employee Separation", self.employee_separation, "employee"
        )
        if not separation_employee:
            frappe.throw(
                _("Employee Separation {0} does not exist.").format(self.employee_separation)
            )

        if separation_employee != self.employee:
            frappe.throw(
                _(
                    "Employee Separation {0} belongs to employee {1}, not EOSB employee {2}."
                ).format(self.employee_separation, separation_employee, self.employee)
            )

        if not frappe.db.exists("Employee", separation_employee):
            frappe.throw(
                _("Employee {0} referenced by Employee Separation {1} does not exist.").format(
                    separation_employee, self.employee_separation
                )
            )

        employee_relieving_date = frappe.db.get_value(
            "Employee", separation_employee, "relieving_date"
        )
        if not employee_relieving_date:
            return

        try:
            parsed_employee_relieving_date = getdate(employee_relieving_date)
        except (TypeError, ValueError, frappe.ValidationError):
            parsed_employee_relieving_date = None

        if parsed_employee_relieving_date is None:
            frappe.throw(
                _("Employee {0} has an invalid Relieving Date {1}.").format(
                    separation_employee, employee_relieving_date
                )
            )

        if parsed_employee_relieving_date != getdate(self.relieving_date):
            frappe.throw(
                _(
                    "EOSB Relieving Date {0} conflicts with Employee {1} Relieving Date {2}."
                ).format(self.relieving_date, separation_employee, employee_relieving_date)
            )

    def validate_unique_active_calculation(self):
        separation = getattr(self, "employee_separation", None)
        if not separation:
            return

        filters = {"employee_separation": separation}
        if getattr(self, "name", None):
            filters["name"] = ("!=", self.name)
        existing = frappe.db.exists("EOSB Calculation", filters)
        if existing:
            frappe.throw(
                _(
                    "Employee Separation {0} already has EOSB Calculation {1}. "
                    "Use the existing calculation instead of creating a duplicate."
                ).format(separation, existing)
            )

    def get_full_and_final_sources(self):
        if not self.employee:
            return []

        try:
            statements = frappe.get_all(
                "Full and Final Statement",
                filters={"employee": self.employee, "docstatus": ("!=", 2)},
                fields=FULL_AND_FINAL_FIELDS,
                order_by="transaction_date desc, creation desc",
            )
        except frappe.QueryTimeoutError as error:
            raise frappe.ValidationError(
                _(
                    "Unable to read Full and Final Statement sources for employee {0}: "
                    "the query timed out."
                ).format(self.employee)
            ) from error

        if not isinstance(statements, list):
            frappe.throw(
                _(
                    "Full and Final Statement query for employee {0} returned an invalid result structure."
                ).format(self.employee)
            )

        sources = []
        for statement in statements:
            if not isinstance(statement, Mapping):
                frappe.throw(
                    _("Full and Final Statement source for employee {0} has an invalid structure.").format(
                        self.employee
                    )
                )

            source = dict(statement)
            statement_name = source.get("name")
            if not isinstance(statement_name, str) or not statement_name.strip():
                frappe.throw(
                    _(
                        "Full and Final Statement source for employee {0} is missing a valid document name."
                    ).format(self.employee)
                )

            source_employee = source.get("employee")
            if source_employee and source_employee != self.employee:
                frappe.throw(
                    _(
                        "Full and Final Statement {0} belongs to employee {1}, not EOSB employee {2}."
                    ).format(statement_name, source_employee, self.employee)
                )

            child_filters = {
                "parent": statement_name,
                "parenttype": "Full and Final Statement",
            }
            payables = _get_full_and_final_child_rows(
                "Full and Final Outstanding Statement",
                {**child_filters, "parentfield": "payables"},
                FULL_AND_FINAL_ROW_FIELDS,
                statement_name,
                "payables",
            )
            receivables = _get_full_and_final_child_rows(
                "Full and Final Outstanding Statement",
                {**child_filters, "parentfield": "receivables"},
                FULL_AND_FINAL_ROW_FIELDS,
                statement_name,
                "receivables",
            )
            assets_allocated = _get_full_and_final_child_rows(
                "Full and Final Asset",
                {**child_filters, "parentfield": "assets_allocated"},
                FULL_AND_FINAL_ASSET_FIELDS,
                statement_name,
                "assets_allocated",
            )
            source["payables"] = payables
            source["receivables"] = receivables
            source["assets_allocated"] = assets_allocated
            sources.append(source)

        return sources

    @frappe.whitelist()
    def get_settlement_overview(self):
        """Return read-only standard settlement signals without calculating or posting them."""
        if not self.employee:
            frappe.throw(_("Select an Employee before reviewing settlement items."))

        full_and_final_sources = self.get_full_and_final_sources()
        outstanding_advances = self.get_outstanding_employee_advances()

        standard_statement = frappe.get_doc(
            {
                "doctype": "Full and Final Statement",
                "employee": self.employee,
                "company": self.company,
                "date_of_joining": self.date_of_joining,
                "relieving_date": self.relieving_date,
            }
        )
        get_assets = getattr(standard_statement, "get_assets_movement", None)
        if not callable(get_assets):
            frappe.throw(
                _("Standard Full and Final asset review is unavailable in the installed HRMS version.")
            )
        assigned_assets = get_assets()
        if not isinstance(assigned_assets, list):
            frappe.throw(_("Standard Full and Final asset review returned an invalid result structure."))

        return {
            "full_and_final_statements": [source["name"] for source in full_and_final_sources],
            "outstanding_employee_advances": [
                {
                    "name": advance["name"],
                    "recoverable_amount": advance["recoverable_amount"],
                }
                for advance in outstanding_advances
            ],
            "assigned_assets": assigned_assets,
        }

    def calculate_eosb(self):
        if not self.employee:
            return

        EOSBCalculation.validate_termination_reason(self)

        eos_salary = self.get_eos_salary()
        if (
            not isinstance(eos_salary, Real)
            or isinstance(eos_salary, bool)
            or not math.isfinite(eos_salary)
        ):
            frappe.throw(_("Contractual EOSB wage must be a finite numeric value."))

        service_years = self.service_years
        if service_years is not None and (
            not isinstance(service_years, Real)
            or isinstance(service_years, bool)
            or not math.isfinite(service_years)
        ):
            frappe.throw(_("Service Years must be a finite numeric value."))

        service_years = service_years or 0

        self.eos_salary = eos_salary

        gross_amount = self.calculate_gross_eos(eos_salary, service_years)
        if (
            not isinstance(gross_amount, Real)
            or isinstance(gross_amount, bool)
            or not math.isfinite(gross_amount)
        ):
            frappe.throw(_("Gross EOS Amount must be a finite numeric value."))

        self.gross_eos_amount = gross_amount

        entitlement = self.get_entitlement_percentage()
        if (
            not isinstance(entitlement, Real)
            or isinstance(entitlement, bool)
            or not math.isfinite(entitlement)
        ):
            frappe.throw(_("EOSB Entitlement Percentage must be a finite numeric value."))

        if entitlement < 0 or entitlement > 100:
            frappe.throw(_("EOSB Entitlement Percentage must be between 0 and 100."))

        self.eosb_entitlement_percentage = entitlement

        final_amount = gross_amount * (entitlement / 100)
        if not math.isfinite(final_amount):
            frappe.throw(_("Final EOS Amount calculation must produce a finite numeric value."))

        self.final_eos_amount = round(final_amount, 2)

        self.calculated_eos_amount = self.final_eos_amount

        accrued_eos_balance = self.resolve_accrued_eos_balance()
        if (
            not isinstance(accrued_eos_balance, Real)
            or isinstance(accrued_eos_balance, bool)
            or not math.isfinite(accrued_eos_balance)
        ):
            frappe.throw(_("Resolved Accrued EOS Balance must be a finite numeric value."))

        self.accrued_eos_balance = accrued_eos_balance

        self.calculate_adjustment()

        self.eos_formula_details = (
            f"EOS Salary: {eos_salary}\n"
            f"Service Years: {self.service_years}\n"
            f"Gross EOS: {gross_amount}\n"
            f"Entitlement: {entitlement}%\n"
            f"Final EOS: {self.final_eos_amount}"
        )

    def get_eos_salary(self):
        configured_components = getattr(self, "_configured_eosb_salary_components", None)
        if configured_components is None:
            EOSBCalculation.validate_eosb_configuration(self)
            configured_components = self._configured_eosb_salary_components

        effective_date = getdate(self.relieving_date)
        assignment = _get_effective_salary_structure_assignment(
            self.employee, self.company, effective_date
        )
        structure, component_amounts, total = _evaluate_contractual_salary_components(
            self.employee,
            self.company,
            effective_date,
            assignment,
            configured_components,
        )
        self.salary_basis_effective_date = effective_date
        self.salary_structure_assignment = assignment.name
        self.salary_structure = structure.name
        self.salary_basis_details = json.dumps(
            {
                "effective_date": str(effective_date),
                "salary_structure_assignment": assignment.name,
                "salary_structure": structure.name,
                "components": [
                    {"salary_component": component, "amount": component_amounts[component]}
                    for component in configured_components
                ],
                "total": total,
            },
            ensure_ascii=False,
            sort_keys=True,
        )
        return total

    def resolve_accrued_eos_balance(self):
        joining_date = getdate(self.date_of_joining)
        relieving_date = getdate(self.relieving_date)

        try:
            ledgers = frappe.get_all(
                "Employee Accrual Ledger",
                filters={"employee": self.employee, "company": self.company},
                fields=ACCRUAL_LEDGER_FIELDS,
                order_by="creation, name",
            )
        except frappe.QueryTimeoutError as error:
            raise frappe.ValidationError(
                _(
                    "Unable to resolve accrued EOSB for employee {0}: "
                    "the Employee Accrual Ledger query timed out."
                ).format(self.employee)
            ) from error
        except Exception as error:
            raise frappe.ValidationError(
                _("Unable to resolve accrued EOSB for employee {0}: {1}").format(
                    self.employee, error
                )
            ) from error

        if not isinstance(ledgers, list):
            frappe.throw(
                _("Employee Accrual Ledger query for employee {0} returned an invalid result structure.").format(
                    self.employee
                )
            )

        ledger_by_name = {}
        for ledger in ledgers:
            if not isinstance(ledger, Mapping):
                frappe.throw(
                    _("Employee Accrual Ledger source for employee {0} has an invalid structure.").format(
                        self.employee
                    )
                )

            ledger = dict(ledger)
            ledger_name = ledger.get("name")
            if not isinstance(ledger_name, str) or not ledger_name.strip():
                frappe.throw(
                    _("Employee Accrual Ledger source for employee {0} is missing a valid document name.").format(
                        self.employee
                    )
                )
            if ledger_name in ledger_by_name:
                frappe.throw(
                    _("Employee Accrual Ledger {0} was returned more than once while resolving accrued EOSB.").format(
                        ledger_name
                    )
                )
            if ledger.get("employee") != self.employee or ledger.get("company") != self.company:
                frappe.throw(
                    _(
                        "Employee Accrual Ledger {0} does not belong to EOSB employee {1} "
                        "and company {2}."
                    ).format(ledger_name, self.employee, self.company)
                )

            ledger_by_name[ledger_name] = ledger

        active_ledgers = {
            name: ledger
            for name, ledger in ledger_by_name.items()
            if ledger.get("docstatus") != 2
        }
        amendment_successors = {}
        for ledger_name, ledger in active_ledgers.items():
            amended_from = ledger.get("amended_from")
            if amended_from:
                amendment_successors.setdefault(amended_from, []).append(ledger_name)
            if amended_from and amended_from in active_ledgers:
                frappe.throw(
                    _(
                        "Employee Accrual Ledgers {0} and {1} have ambiguous amendment precedence. "
                        "Cancel the superseded ledger before calculating EOSB."
                    ).format(amended_from, ledger_name)
                )
        for amended_from, successors in amendment_successors.items():
            if len(successors) > 1:
                frappe.throw(
                    _(
                        "Employee Accrual Ledger {0} has multiple active amendments: {1}. "
                        "Accrued EOSB cannot be resolved unambiguously."
                    ).format(amended_from, ", ".join(sorted(successors)))
                )

        total = 0
        seen_detail_names = set()
        for ledger_name, ledger in active_ledgers.items():
            salary_slip_name = ledger.get("salary_slip")
            if not isinstance(salary_slip_name, str) or not salary_slip_name.strip():
                frappe.throw(
                    _("Employee Accrual Ledger {0} is not linked to a valid Salary Slip.").format(
                        ledger_name
                    )
                )

            try:
                salary_slip = frappe.get_doc("Salary Slip", salary_slip_name)
            except frappe.DoesNotExistError:
                continue

            if salary_slip.employee != self.employee:
                frappe.throw(
                    _(
                        "Salary Slip {0} linked to Employee Accrual Ledger {1} belongs to employee {2}, "
                        "not EOSB employee {3}."
                    ).format(salary_slip_name, ledger_name, salary_slip.employee, self.employee)
                )
            if salary_slip.company != self.company:
                frappe.throw(
                    _(
                        "Salary Slip {0} linked to Employee Accrual Ledger {1} belongs to company {2}, "
                        "not EOSB company {3}."
                    ).format(salary_slip_name, ledger_name, salary_slip.company, self.company)
                )
            if salary_slip.docstatus != 1:
                continue

            start_date_value = getattr(salary_slip, "start_date", None)
            end_date_value = getattr(salary_slip, "end_date", None)
            try:
                start_date = getdate(start_date_value) if start_date_value else None
                end_date = getdate(end_date_value) if end_date_value else None
            except (TypeError, ValueError, frappe.ValidationError):
                start_date = end_date = None
            if not start_date or not end_date or end_date < start_date:
                frappe.throw(
                    _(
                        "Salary Slip {0} linked to Employee Accrual Ledger {1} has an invalid payroll period."
                    ).format(salary_slip_name, ledger_name)
                )

            if end_date < joining_date or start_date > relieving_date:
                continue
            if start_date < joining_date or end_date > relieving_date:
                frappe.throw(
                    _(
                        "Salary Slip {0} linked to Employee Accrual Ledger {1} overlaps the EOSB employment "
                        "period boundary. Accrued EOSB cannot be prorated automatically."
                    ).format(salary_slip_name, ledger_name)
                )

            try:
                details = frappe.get_all(
                    "Employee Accrual Ledger Detail",
                    filters={
                        "parent": ledger_name,
                        "parenttype": "Employee Accrual Ledger",
                        "parentfield": "details",
                        "accrual_type": "EOS",
                    },
                    fields=EOS_ACCRUAL_DETAIL_FIELDS,
                    order_by="idx, name",
                )
            except frappe.QueryTimeoutError as error:
                raise frappe.ValidationError(
                    _("Unable to resolve EOS accrual details for Employee Accrual Ledger {0}: query timed out.").format(
                        ledger_name
                    )
                ) from error
            except Exception as error:
                raise frappe.ValidationError(
                    _("Unable to resolve EOS accrual details for Employee Accrual Ledger {0}: {1}").format(
                        ledger_name, error
                    )
                ) from error

            if not isinstance(details, list):
                frappe.throw(
                    _("Employee Accrual Ledger {0} returned an invalid EOS detail result structure.").format(
                        ledger_name
                    )
                )

            for detail in details:
                if not isinstance(detail, Mapping):
                    frappe.throw(
                        _("Employee Accrual Ledger {0} contains an invalid EOS detail row.").format(
                            ledger_name
                        )
                    )
                detail = dict(detail)
                detail_name = detail.get("name")
                if not isinstance(detail_name, str) or not detail_name.strip():
                    frappe.throw(
                        _("Employee Accrual Ledger {0} contains an EOS detail without a valid name.").format(
                            ledger_name
                        )
                    )
                if detail_name in seen_detail_names:
                    frappe.throw(
                        _("Employee Accrual Ledger Detail {0} was returned more than once while resolving accrued EOSB.").format(
                            detail_name
                        )
                    )
                seen_detail_names.add(detail_name)
                if detail.get("parent") != ledger_name or detail.get("accrual_type") != "EOS":
                    frappe.throw(
                        _("Employee Accrual Ledger Detail {0} is not a valid EOS detail for ledger {1}.").format(
                            detail_name, ledger_name
                        )
                    )

                amount = detail.get("amount")
                if amount is None:
                    amount = 0
                if (
                    not isinstance(amount, Real)
                    or isinstance(amount, bool)
                    or not math.isfinite(amount)
                ):
                    frappe.throw(
                        _("Employee Accrual Ledger Detail {0} has an invalid EOS accrual amount.").format(
                            detail_name
                        )
                    )
                total += amount
                if not math.isfinite(total):
                    frappe.throw(_("Accrued EOS Balance calculation must produce a finite numeric value."))

        return total

    def calculate_gross_eos(self, eos_salary, service_years):
        if service_years <= 5:

            return round(eos_salary * 0.5 * service_years, 2)

        first_five = eos_salary * 0.5 * 5

        remaining = eos_salary * (service_years - 5)

        return round(first_five + remaining, 2)

    def get_entitlement_percentage(self):
        years = self.service_years or 0
        reason = EOSBCalculation.validate_termination_reason(self)

        if reason == "Resignation":
            self.labor_law_article = "Article 85"
            if years < 2:
                return 0
            if years < 5:
                return 33.33
            if years < 10:
                return 66.67
            return 100

        if reason == "Article 80 Termination":
            self.labor_law_article = "Article 80"
            return 0

        self.labor_law_article = FULL_ENTITLEMENT_REASONS[reason]
        return 100

    def calculate_adjustment(self):

        accrued = self.accrued_eos_balance
        if accrued is not None and (
            not isinstance(accrued, Real) or isinstance(accrued, bool) or not math.isfinite(accrued)
        ):
            frappe.throw(_("Accrued EOS Balance must be a finite numeric value."))

        accrued = accrued or 0

        final_eos = self.final_eos_amount or 0

        adjustment = final_eos - accrued
        if not math.isfinite(adjustment):
            frappe.throw(_("EOSB Adjustment Amount calculation must produce a finite numeric value."))

        self.adjustment_amount = round(adjustment, 2)

        self.settlement_amount = round(final_eos, 2)
