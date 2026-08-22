import frappe
from frappe import _
from frappe.utils import flt
from hrms.hr.doctype.employee_advance.employee_advance import (
	EmployeeAdvance,
	EmployeeAdvanceOverPayment,
)


def _references_advance(row, advance_name):
	return (
		row.get("against_voucher_type") == "Employee Advance"
		and row.get("against_voucher") == advance_name
	) or (
		row.get("advance_voucher_type") == "Employee Advance"
		and row.get("advance_voucher_no") == advance_name
	)


def _ledger_totals(rows, advance_name, employee, company):
	paid_amount = 0
	return_amount = 0
	seen = set()
	for row in rows:
		row_name = row.get("name")
		if row_name in seen:
			continue
		seen.add(row_name)
		if (
			row.get("docstatus") != 1
			or row.get("is_cancelled")
			or row.get("party_type") != "Employee"
			or row.get("party") != employee
			or row.get("company") != company
			or not _references_advance(row, advance_name)
		):
			continue
		paid_amount += flt(row.get("debit"))
		if row.get("voucher_type") != "Expense Claim":
			return_amount += flt(row.get("credit"))
	return paid_amount, return_amount


class CompatibleEmployeeAdvance(EmployeeAdvance):
	"""Read Employee Advance payment state from legacy or unified GL references."""

	def set_total_advance_paid(self):
		rows = frappe.get_all(
			"GL Entry",
			filters={
				"party_type": "Employee",
				"party": self.employee,
				"company": self.company,
				"docstatus": 1,
				"is_cancelled": 0,
			},
			or_filters=[
				["against_voucher_type", "=", "Employee Advance"],
				["advance_voucher_type", "=", "Employee Advance"],
			],
			fields=[
				"name",
				"company",
				"party_type",
				"party",
				"docstatus",
				"is_cancelled",
				"voucher_type",
				"against_voucher_type",
				"against_voucher",
				"advance_voucher_type",
				"advance_voucher_no",
				"debit",
				"credit",
			],
		)
		paid_amount, return_amount = _ledger_totals(rows, self.name, self.employee, self.company)

		if paid_amount:
			paid_amount = flt(paid_amount) / flt(self.exchange_rate)
		if return_amount:
			return_amount = flt(return_amount) / flt(self.exchange_rate)

		paid_amount = flt(paid_amount, self.precision("paid_amount"))
		if paid_amount > flt(self.advance_amount, self.precision("paid_amount")):
			frappe.throw(
				_("Row {0}# Paid Amount cannot be greater than requested advance amount"),
				EmployeeAdvanceOverPayment,
			)

		precision = self.precision("return_amount")
		return_amount = flt(return_amount, precision)
		if return_amount > 0 and return_amount > flt(self.paid_amount - self.claimed_amount, precision):
			frappe.throw(_("Return amount cannot be greater than unclaimed amount"))

		self.db_set("paid_amount", paid_amount)
		self.db_set("return_amount", return_amount)
		self.set_status(update=True)
