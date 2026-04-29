import frappe
from frappe.model.document import Document


class SalaryComponentCostCenterAccount(Document):

    def validate(self):
        self.validate_duplicate()

    def validate_duplicate(self):
        exists = frappe.db.exists(
            "Salary Component Cost Center Account",
            {
                "salary_component": self.salary_component,
                "company": self.company,
                "cost_center": self.cost_center,
                "name": ["!=", self.name],
            },
        )

        if exists:
            frappe.throw(
                f"Mapping already exists for:\n"
                f"Component: {self.salary_component}\n"
                f"Cost Center: {self.cost_center}"
            )