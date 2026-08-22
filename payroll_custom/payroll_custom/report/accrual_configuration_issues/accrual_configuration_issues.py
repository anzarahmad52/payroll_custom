import frappe
from frappe import _

from payroll_custom.payroll_custom.utils.accrual_reporting import get_exception_rows


def execute(filters=None):
	rows = get_exception_rows(frappe._dict(filters or {}), limit=1000)
	return get_columns(), rows


def get_columns():
	return [
		{"fieldname": "severity", "label": _("Severity"), "fieldtype": "Data", "width": 90},
		{"fieldname": "issue_type", "label": _("Issue"), "fieldtype": "Data", "width": 220},
		{"fieldname": "company", "label": _("Company"), "fieldtype": "Link", "options": "Company", "width": 140},
		{"fieldname": "employee", "label": _("Employee"), "fieldtype": "Link", "options": "Employee", "width": 130},
		{"fieldname": "salary_slip", "label": _("Salary Slip"), "fieldtype": "Link", "options": "Salary Slip", "width": 160},
		{"fieldname": "reference_doctype", "label": _("Reference Type"), "fieldtype": "Data", "width": 170},
		{"fieldname": "reference_name", "label": _("Reference"), "fieldtype": "Dynamic Link", "options": "reference_doctype", "width": 180},
		{"fieldname": "detail", "label": _("What Is Missing / Invalid"), "fieldtype": "Data", "width": 480},
	]