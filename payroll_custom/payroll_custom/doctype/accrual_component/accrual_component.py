# Copyright (c) 2026, Payroll Custom and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document


class AccrualComponent(Document):
	def validate(self):
		if not self.is_employer_gosi:
			return

		missing_fields = []
		if not self.gosi_employee_category:
			missing_fields.append(_("GOSI Employee Category"))
		if not self.gosi_effective_from:
			missing_fields.append(_("GOSI Effective From"))
		if not self.gosi_employer_rate:
			missing_fields.append(_("GOSI Employer Rate"))
		if not self.gosi_salary_ceiling:
			missing_fields.append(_("GOSI Salary Ceiling"))
		if not self.expense_account:
			missing_fields.append(_("Expense Account"))
		if not self.liability_account:
			missing_fields.append(_("Liability Account"))
		if not self.formula:
			missing_fields.append(_("Accrual Formula"))

		if missing_fields:
			frappe.throw(
				_("Employer GOSI component {0} is missing required fields: {1}").format(
					frappe.bold(self.name or self.idx or ""), ", ".join(missing_fields)
				)
			)
