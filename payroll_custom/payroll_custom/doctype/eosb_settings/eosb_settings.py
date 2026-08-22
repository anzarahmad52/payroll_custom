# Copyright (c) 2026, Payroll Custom and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from payroll_custom.payroll_custom.doctype.eosb_salary_component.eosb_salary_component import (
	validate_salary_component,
)


class EOSBSettings(Document):
	def validate(self):
		validate_eosb_settings(self)


def validate_eosb_settings(settings):
	rows = getattr(settings, "eosb_salary_components", None) or []
	if not rows:
		frappe.throw(
			_(
				"EOSB salary components are not configured. Open EOSB Settings and include "
				"at least one salary component in EOSB."
			)
		)

	included_rows = [row for row in rows if getattr(row, "include_in_eosb", 0)]
	if not included_rows:
		frappe.throw(
			_(
				"No EOSB salary component is included. Open EOSB Settings and enable "
				"Include in EOSB for at least one salary component."
			)
		)

	configured_components = set()
	included_components = []
	for row in included_rows:
		component = validate_salary_component(row)
		if component in configured_components:
			frappe.throw(
				_(
					"Salary Component {0} is included more than once in EOSB Settings. "
					"Keep only one included row for this component."
				).format(
					frappe.bold(component),
				)
			)

		configured_components.add(component)
		included_components.append(component)

	return included_components
