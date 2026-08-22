import frappe
from frappe import _


def reconcile_employee_advances(doc, method=None):
	"""Reconcile referenced advances after standard Payment Entry ledger updates."""
	advance_names = {
		row.reference_name
		for row in doc.get("references") or []
		if row.reference_doctype == "Employee Advance" and row.reference_name
	}
	for advance_name in sorted(advance_names):
		if not frappe.db.exists("Employee Advance", advance_name):
			frappe.throw(_("Employee Advance {0} does not exist.").format(advance_name))

		advance = frappe.get_doc("Employee Advance", advance_name)
		if advance.docstatus != 1:
			continue
		if advance.company != doc.company:
			frappe.throw(
				_("Employee Advance {0} belongs to company {1}, not {2}.").format(
					advance.name, advance.company, doc.company
				)
			)
		if doc.party_type != "Employee" or advance.employee != doc.party:
			frappe.throw(
				_("Employee Advance {0} does not belong to Payment Entry employee {1}.").format(
					advance.name, doc.party
				)
			)

		advance.set_total_advance_paid()
