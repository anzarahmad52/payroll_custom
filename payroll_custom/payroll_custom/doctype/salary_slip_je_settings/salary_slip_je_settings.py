import frappe
from frappe.model.document import Document


class SalarySlipJESettings(Document):
    def validate(self):
        # Basic validation: no duplicate companies in rules
        companies = [r.company for r in (self.company_rules or []) if r.company]
        if len(companies) != len(set(companies)):
            frappe.throw("Duplicate Company found in Company Rules.")
