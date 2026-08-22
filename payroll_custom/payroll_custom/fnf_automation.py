import math
from collections.abc import Mapping
from numbers import Real

import frappe
from frappe import _
from frappe.utils import flt


AUTO_REMARK = "[Payroll Custom Auto]"
MANAGED_TYPES = {"EOSB Calculation", "Employee Advance", "Leave Encashment", "Loan", "Salary Slip"}


def _finite_amount(value, label):
	value = value or 0
	if not isinstance(value, Real) or isinstance(value, bool) or not math.isfinite(value):
		frappe.throw(_("{0} must be a finite numeric amount.").format(label))
	return flt(value)


def _require_user():
	if frappe.session.user == "Guest":
		frappe.throw(_("Login is required to review or build a settlement."), frappe.PermissionError)


def _get_statement(name, write=False):
	_require_user()
	statement = frappe.get_doc("Full and Final Statement", name)
	statement.check_permission("write" if write else "read")
	if write and statement.docstatus != 0:
		frappe.throw(
			_("Full and Final Statement {0} is not Draft. Use the standard cancel/amend lifecycle.").format(name)
		)
	return statement


def _validate_scope(statement):
	if not statement.employee or not statement.company:
		frappe.throw(_("Full and Final Statement requires an Employee and Company."))
	employee = frappe.get_cached_doc("Employee", statement.employee)
	employee.check_permission("read")
	if employee.company != statement.company:
		frappe.throw(
			_("Employee {0} belongs to company {1}, not {2}.").format(
				statement.employee, employee.company, statement.company
			)
		)
	return employee


def _get_eosb_source(statement):
	rows = frappe.get_list(
		"EOSB Calculation",
		filters={
			"employee": statement.employee,
			"company": statement.company,
			"workflow_status": ("in", ["Approved", "Synced to FnF"]),
		},
		fields=["name", "final_eos_amount", "adjustment_amount"],
		order_by="modified desc",
	)
	if len(rows) > 1:
		frappe.throw(
			_("Employee {0} has multiple approved EOSB Calculations: {1}.").format(
				statement.employee, ", ".join(row.name for row in rows)
			)
		)
	if not rows:
		return None
	row = rows[0]
	settings = frappe.get_single("EOSB Settings")
	account = settings.eos_liability_account
	if not account:
		frappe.throw(_("EOSB Settings requires EOS Liability Account before building settlement."))
	return {
		"component": "Gratuity",
		"reference_document_type": "EOSB Calculation",
		"reference_document": row.name,
		"account": account,
		"amount": _finite_amount(row.final_eos_amount, _("Final EOSB Amount")),
		"status": "Settled",
		"paid_via_salary_slip": 0,
		"remark": f"{AUTO_REMARK} EOSB payable from {row.name}",
	}


def _get_advance_sources(statement):
	rows = frappe.get_list(
		"Employee Advance",
		filters={"employee": statement.employee, "company": statement.company, "docstatus": 1},
		fields=["name", "advance_account", "paid_amount", "claimed_amount", "return_amount"],
		order_by="posting_date, creation, name",
	)
	result = []
	for row in rows:
		amount = (
			_finite_amount(row.paid_amount, _("Employee Advance Paid Amount"))
			- _finite_amount(row.claimed_amount, _("Employee Advance Claimed Amount"))
			- _finite_amount(row.return_amount, _("Employee Advance Returned Amount"))
		)
		if amount <= 0:
			continue
		if not row.advance_account:
			frappe.throw(_("Employee Advance {0} is missing its Advance Account.").format(row.name))
		result.append(
			{
				"component": "Employee Advance",
				"reference_document_type": "Employee Advance",
				"reference_document": row.name,
				"account": row.advance_account,
				"amount": amount,
				"status": "Settled",
				"paid_via_salary_slip": 0,
				"remark": f"{AUTO_REMARK} Outstanding Employee Advance {row.name}",
			}
		)
	return result


def _get_salary_sources(statement):
	from hrms.hr.doctype.full_and_final_statement.full_and_final_statement import get_account_and_amount

	rows = frappe.get_list(
		"Salary Slip",
		filters={"employee": statement.employee, "company": statement.company, "status": "Withheld", "docstatus": ("!=", 2)},
		fields=["name"],
		order_by="end_date, name",
	)
	result = []
	for row in rows:
		account, amount = get_account_and_amount("Salary Slip", row.name)
		if not account:
			frappe.throw(_("Salary Slip {0} has no payable account for settlement.").format(row.name))
		result.append(
			{
				"component": "Salary Slip",
				"reference_document_type": "Salary Slip",
				"reference_document": row.name,
				"account": account,
				"amount": _finite_amount(amount, _("Salary Slip Net Pay")),
				"status": "Settled",
				"paid_via_salary_slip": 1,
				"remark": f"{AUTO_REMARK} Withheld final salary {row.name}",
			}
		)
	return result


def _get_leave_sources(statement):
	rows = frappe.get_list(
		"Leave Encashment",
		filters={"employee": statement.employee, "company": statement.company, "docstatus": 1},
		fields=["name", "encashment_amount", "additional_salary"],
		order_by="encashment_date, name",
	)
	result = []
	for row in rows:
		additional_salaries = frappe.get_list(
			"Additional Salary",
			filters={
				"employee": statement.employee,
				"company": statement.company,
				"docstatus": 1,
				"ref_doctype": "Leave Encashment",
				"ref_docname": row.name,
			},
			fields=["name", "salary_component", "amount"],
			order_by="creation, name",
		)
		if len(additional_salaries) != 1:
			frappe.throw(
				_("Leave Encashment {0} requires exactly one submitted Additional Salary source.").format(
					row.name
				)
			)

		additional_salary = additional_salaries[0]
		amount = _finite_amount(row.encashment_amount, _("Leave Encashment Amount"))
		additional_amount = _finite_amount(additional_salary.amount, _("Leave Additional Salary Amount"))
		if amount <= 0:
			frappe.throw(_("Leave Encashment {0} must have a positive encashment amount.").format(row.name))
		if amount != additional_amount:
			frappe.throw(
				_("Leave Encashment {0} amount does not match Additional Salary {1}.").format(
					row.name, additional_salary.name
				)
			)

		account = frappe.db.get_value(
			"Salary Component Account",
			{"parent": additional_salary.salary_component, "company": statement.company},
			"account",
			cache=True,
		)
		if not account:
			frappe.throw(
				_("Salary Component {0} requires an account for company {1} to settle Leave Encashment {2}.").format(
					additional_salary.salary_component, statement.company, row.name
				)
			)

		result.append(
			{
				"component": "Leave Encashment",
				"reference_document_type": "Leave Encashment",
				"reference_document": row.name,
				"account": account,
				"amount": amount,
				"status": "Settled",
				"paid_via_salary_slip": 0,
				"remark": f"{AUTO_REMARK} Leave Encashment payable from {row.name}",
			}
		)
	return result


def _get_loan_sources(statement):
	if "lending" not in frappe.get_installed_apps() or not frappe.db.exists("DocType", "Loan"):
		return []
	rows = frappe.get_list(
		"Loan",
		filters={
			"applicant_type": "Employee",
			"applicant": statement.employee,
			"company": statement.company,
			"docstatus": 1,
			"status": ("!=", "Closed"),
		},
		fields=["name", "payment_account", "total_payment", "total_amount_paid"],
		order_by="posting_date, name",
	)
	result = []
	for row in rows:
		amount = _finite_amount(row.total_payment, _("Loan Total Payment")) - _finite_amount(
			row.total_amount_paid, _("Loan Total Amount Paid")
		)
		if amount <= 0:
			continue
		if not row.payment_account:
			frappe.throw(_("Loan {0} is missing its Payment Account.").format(row.name))
		result.append(
			{
				"component": "Loan",
				"reference_document_type": "Loan",
				"reference_document": row.name,
				"account": row.payment_account,
				"amount": amount,
				"status": "Settled",
				"paid_via_salary_slip": 0,
				"remark": f"{AUTO_REMARK} Outstanding Loan {row.name}",
			}
		)
	return result


def collect_sources(statement):
	payables = _get_salary_sources(statement)
	eosb = _get_eosb_source(statement)
	if eosb:
		payables.append(eosb)
	leaves = _get_leave_sources(statement)
	payables.extend(leaves)
	receivables = _get_advance_sources(statement) + _get_loan_sources(statement)
	return payables, receivables, leaves


def _row_key(row):
	return (getattr(row, "reference_document_type", None), getattr(row, "reference_document", None))


def _reconcile_table(statement, fieldname, sources):
	table = list(statement.get(fieldname) or [])
	existing = {}
	for row in table:
		key = _row_key(row)
		if key[0] in MANAGED_TYPES and key[1]:
			existing.setdefault(key, []).append(row)
	duplicates = [key for key, rows in existing.items() if len(rows) > 1]
	if duplicates:
		frappe.throw(_("Full and Final Statement contains duplicate source rows: {0}.").format(duplicates))

	desired = {(row["reference_document_type"], row["reference_document"]): row for row in sources}
	for key, rows in existing.items():
		if key not in desired and (getattr(rows[0], "remark", None) or "").startswith(AUTO_REMARK):
			statement.remove(rows[0])
	for key, values in desired.items():
		row = existing.get(key, [None])[0]
		if row is None:
			row = next(
				(
					candidate
					for candidate in table
					if not _row_key(candidate)[1]
					and getattr(candidate, "component", None) == values["component"]
				),
				None,
			)
			if row is None:
				row = statement.append(fieldname, {})
				table.append(row)
		for fieldname_to_set, value in values.items():
			setattr(row, fieldname_to_set, value)


def build_or_refresh(statement):
	employee = _validate_scope(statement)
	payables, receivables, leaves = collect_sources(statement)
	_reconcile_table(statement, "payables", payables)
	_reconcile_table(statement, "receivables", receivables)
	statement.get_assets_statements()
	statement.save()
	return make_review(statement, employee=employee, leave_sources=leaves)


def make_review(statement, employee=None, leave_sources=None):
	employee = employee or _validate_scope(statement)
	payables = list(statement.get("payables") or [])
	receivables = list(statement.get("receivables") or [])
	assets = list(statement.get("assets_allocated") or [])
	leave_sources = leave_sources if leave_sources is not None else collect_sources(statement)[2]
	blockers = []
	warnings = []

	separations = frappe.get_list(
		"Employee Separation", filters={"employee": statement.employee}, pluck="name", limit_page_length=2
	)
	if not separations:
		blockers.append(_("No Employee Separation is linked to this employee."))
	if not getattr(employee, "payroll_cost_center", None):
		blockers.append(_("Employee Payroll Cost Center is missing."))
	active_fnf = frappe.get_list(
		"Full and Final Statement",
		filters={"employee": statement.employee, "docstatus": ("!=", 2), "name": ("!=", statement.name)},
		pluck="name",
		limit_page_length=2,
	)
	if active_fnf:
		blockers.append(_("Another active Full and Final Statement exists: {0}.").format(", ".join(active_fnf)))
	if not any(_row_key(row)[0] == "EOSB Calculation" for row in payables):
		blockers.append(_("No approved EOSB Calculation payable is linked."))
	pending_assets = [row for row in assets if row.action == "Return" and row.status == "Owned"]
	if pending_assets:
		blockers.append(_("Employee has outstanding company assets pending standard return."))

	total_payables = sum(_finite_amount(row.amount, _("Payable Amount")) for row in payables)
	total_receivables = sum(_finite_amount(row.amount, _("Receivable Amount")) for row in receivables)
	asset_recovery = sum(
		_finite_amount(row.cost, _("Asset Recovery Cost")) for row in assets if row.action == "Recover Cost"
	)
	total_receivables += asset_recovery
	status = "BLOCKED" if blockers else "WARNING" if warnings else "READY"
	return {
		"status": status,
		"blockers": blockers,
		"warnings": warnings,
		"total_payables": total_payables,
		"total_receivables": total_receivables,
		"net_settlement": total_payables - total_receivables,
		"payable_count": len(payables),
		"receivable_count": len(receivables),
		"pending_asset_count": len(pending_assets),
		"leave_source_count": len(leave_sources),
	}


@frappe.whitelist()
def build_settlement(name):
	statement = _get_statement(name, write=True)
	return build_or_refresh(statement)


@frappe.whitelist()
def refresh_settlement(name):
	return build_settlement(name)


@frappe.whitelist()
def review_settlement(name):
	statement = _get_statement(name, write=False)
	return make_review(statement)
