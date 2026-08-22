# Copyright (c) 2026, Payroll Custom and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class EOSBSalaryComponent(Document):
	def validate(self):
		validate_salary_component(self)


def validate_salary_component(row):
	component = (getattr(row, "salary_component", None) or "").strip()
	row_number = getattr(row, "idx", None) or ""
	if not component:
		frappe.throw(
			_(
				"Row {0}: Salary Component is missing. Select a valid Salary Component "
				"in EOSB Settings."
			).format(row_number)
		)

	details = frappe.db.get_value(
		"Salary Component",
		component,
		["name", "disabled", "type"],
		as_dict=True,
	)
	if not details:
		frappe.throw(
			_(
				"Row {0}: Salary Component {1} does not exist. Select a valid Salary Component "
				"in EOSB Settings."
			).format(row_number, frappe.bold(component))
		)

	if getattr(details, "disabled", 0):
		frappe.throw(_("Row {0}: Salary Component {1} is disabled.").format(row_number, frappe.bold(component)))

	if getattr(details, "type", None) != "Earning":
		frappe.throw(
			_("Row {0}: Salary Component {1} is not an Earning component.").format(
				row_number, frappe.bold(component)
			)
		)

	return component
