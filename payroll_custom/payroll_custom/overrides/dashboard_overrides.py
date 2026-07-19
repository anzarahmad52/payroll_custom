import frappe

from hrms.payroll.doctype.payroll_entry.payroll_entry_dashboard import get_data as get_payroll_entry_dashboard_data


def get_dashboard_for_payroll_entry(data):
	data = data or get_payroll_entry_dashboard_data()

	transactions = data.setdefault("transactions", [])
	if not transactions:
		transactions.append({"items": []})

	if frappe.get_meta("Employee Accrual Ledger").has_field("payroll_entry"):
		items = transactions[0].setdefault("items", [])
		if "Employee Accrual Ledger" not in items:
			items.append("Employee Accrual Ledger")

		non_standard_fieldnames = data.setdefault("non_standard_fieldnames", {})
		non_standard_fieldnames.setdefault("Employee Accrual Ledger", "payroll_entry")

	return data