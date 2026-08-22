from collections import defaultdict
from types import SimpleNamespace

import frappe
from frappe import _
from frappe.utils import cint, flt, getdate

from payroll_custom.payroll_custom.utils.accrual import (
	get_gosi_salary_base,
	parse_gosi_salary_component_config,
)
from payroll_custom.payroll_custom.utils.accrual_reporting import get_reporting_permission_conditions


REPORT_ACCRUAL_TYPES = ("EOS", "Vacation", "Ticket", "Iqama", "Employer GOSI")


def execute(filters=None):
	filters = frappe._dict(filters or {})
	_validate_permissions()

	conditions, values = _build_conditions(filters)
	page_length = min(max(cint(filters.get("page_length") or 250), 1), 1000)
	page = max(cint(filters.get("page") or 1), 1)
	values.update({"limit_start": (page - 1) * page_length, "page_length": page_length})

	data = _get_report_rows(conditions, values)
	_enrich_process_status(data)
	_enrich_gosi_details(data)

	summary = _get_summary(conditions, values)
	chart = _get_type_chart(summary)

	return get_columns(), data, None, chart, _get_report_summary(summary)


def _validate_permissions():
	if not frappe.has_permission("Employee Accrual Ledger", "read"):
		frappe.throw(_("You do not have permission to view Employee Accrual Ledger."), frappe.PermissionError)


def _build_conditions(filters):
	conditions = ["ledger.docstatus < 2", *get_reporting_permission_conditions()]
	values = {}

	field_filters = {
		"company": "ledger.company",
		"employee": "ledger.employee",
		"department": "employee.department",
		"designation": "employee.designation",
		"cost_center": "employee.payroll_cost_center",
		"accrual_type": "detail.accrual_type",
		"salary_slip": "ledger.salary_slip",
		"payroll_entry": "ledger.payroll_entry",
		"accrual_advance": "ledger.accrual_advance",
		"journal_entry": "ledger.journal_entry",
	}
	for fieldname, column in field_filters.items():
		if filters.get(fieldname):
			conditions.append(f"{column} = %({fieldname})s")
			values[fieldname] = filters.get(fieldname)

	if filters.get("employee_name"):
		conditions.append("employee.employee_name LIKE %(employee_name)s")
		values["employee_name"] = f"%{filters.employee_name}%"

	if filters.get("gosi_category"):
		if filters.gosi_category == "Blank/Unassigned":
			conditions.append("COALESCE(employee.custom_gosi_category, '') = ''")
		else:
			conditions.append("employee.custom_gosi_category = %(gosi_category)s")
			values["gosi_category"] = filters.gosi_category

	if filters.get("from_date"):
		conditions.append("ledger.posting_date >= %(from_date)s")
		values["from_date"] = getdate(filters.from_date)
	if filters.get("to_date"):
		conditions.append("ledger.posting_date <= %(to_date)s")
		values["to_date"] = getdate(filters.to_date)

	if filters.get("payroll_period"):
		conditions.append(
			"CONCAT(COALESCE(salary_slip.start_date, ''), ' to ', COALESCE(salary_slip.end_date, '')) = %(payroll_period)s"
		)
		values["payroll_period"] = filters.payroll_period

	if filters.get("journal_entry_status"):
		status_conditions = {
			"Draft": "journal_entry.docstatus = 0",
			"Submitted": "journal_entry.docstatus = 1",
			"Cancelled": "journal_entry.docstatus = 2",
			"Missing": "COALESCE(ledger.journal_entry, '') = ''",
		}
		conditions.append(status_conditions[filters.journal_entry_status])

	if filters.get("process_status"):
		conditions.append(
			"EXISTS (SELECT 1 FROM `tabAccrual Process Log` process_filter "
			"WHERE process_filter.salary_slip = ledger.salary_slip "
			"AND COALESCE(process_filter.accrual_advance, '') = COALESCE(ledger.accrual_advance, '') "
			"AND process_filter.status = %(process_status)s)"
		)
		values["process_status"] = filters.process_status

	return " AND ".join(conditions), values


def _get_report_rows(conditions, values):
	return frappe.db.sql(
		f"""
		SELECT
			detail.name AS detail_name,
			ledger.name AS employee_accrual_ledger,
			ledger.posting_date,
			ledger.employee,
			employee.employee_name,
			ledger.company,
			employee.department,
			employee.designation,
			employee.payroll_cost_center AS cost_center,
			COALESCE(employee.custom_gosi_category, '') AS gosi_category,
			ledger.salary_slip,
			ledger.payroll_entry,
			ledger.accrual_advance,
			salary_slip.start_date AS payroll_start_date,
			salary_slip.end_date AS payroll_end_date,
			CONCAT(COALESCE(salary_slip.start_date, ''), ' to ', COALESCE(salary_slip.end_date, '')) AS payroll_period,
			detail.accrual_type,
			detail.accrual_formula,
			detail.formula_value,
			detail.amount AS accrual_amount,
			detail.expense_account,
			detail.liability_account,
			ledger.journal_entry,
			CASE
				WHEN COALESCE(ledger.journal_entry, '') = '' THEN 'Missing'
				WHEN journal_entry.docstatus = 0 THEN 'Draft'
				WHEN journal_entry.docstatus = 1 THEN 'Submitted'
				WHEN journal_entry.docstatus = 2 THEN 'Cancelled'
				ELSE 'Missing'
			END AS journal_entry_status,
			CASE ledger.docstatus WHEN 0 THEN 'Draft' WHEN 1 THEN 'Submitted' ELSE 'Cancelled' END AS ledger_status,
			detail.remarks
		FROM `tabEmployee Accrual Ledger Detail` detail
		INNER JOIN `tabEmployee Accrual Ledger` ledger ON ledger.name = detail.parent
		INNER JOIN `tabEmployee` employee ON employee.name = ledger.employee
		LEFT JOIN `tabSalary Slip` salary_slip ON salary_slip.name = ledger.salary_slip
		LEFT JOIN `tabJournal Entry` journal_entry ON journal_entry.name = ledger.journal_entry
		WHERE {conditions}
		ORDER BY ledger.posting_date DESC, ledger.employee, detail.idx
		LIMIT %(limit_start)s, %(page_length)s
		""",
		values,
		as_dict=True,
	)


def _enrich_process_status(data):
	keys = {(row.salary_slip, row.accrual_advance) for row in data if row.salary_slip}
	if not keys:
		return

	salary_slips = sorted({key[0] for key in keys})
	logs = frappe.get_all(
		"Accrual Process Log",
		filters={"salary_slip": ["in", salary_slips]},
		fields=["salary_slip", "accrual_advance", "status", "message", "processed_on"],
		order_by="processed_on desc",
	)
	latest = {}
	for log in logs:
		latest.setdefault((log.salary_slip, log.accrual_advance), log)

	for row in data:
		log = latest.get((row.salary_slip, row.accrual_advance))
		row.process_status = log.status if log else ""
		row.process_message = log.message if log else ""


def _enrich_gosi_details(data):
	gosi_rows = [row for row in data if row.accrual_type == "Employer GOSI"]
	if not gosi_rows:
		return

	advances = sorted({row.accrual_advance for row in gosi_rows if row.accrual_advance})
	components = frappe.get_all(
		"Accrual Component",
		filters={"parent": ["in", advances], "is_active": 1, "is_employer_gosi": 1},
		fields=[
			"name", "parent", "gosi_employee_category", "gosi_effective_from", "gosi_effective_to",
			"gosi_employer_rate", "gosi_salary_ceiling", "gosi_salary_components",
		],
		order_by="gosi_effective_from desc",
	)

	component_map = defaultdict(list)
	for component in components:
		component_map[(component.parent, component.gosi_employee_category)].append(component)

	salary_slips = sorted({row.salary_slip for row in gosi_rows if row.salary_slip})
	salary_details = []
	for child_doctype in ("Salary Detail",):
		salary_details.extend(
			frappe.get_all(
				child_doctype,
				filters={"parent": ["in", salary_slips], "parenttype": "Salary Slip"},
				fields=["parent", "salary_component", "abbr", "amount"],
			)
		)
	details_by_slip = defaultdict(list)
	for detail in salary_details:
		details_by_slip[detail.parent].append(SimpleNamespace(**detail))

	for row in gosi_rows:
		row.gosi_metadata_source = _("Reconstructed from current configuration")
		payroll_date = getdate(row.payroll_end_date or row.posting_date)
		matches = [
			component
			for component in component_map.get((row.accrual_advance, row.gosi_category), [])
			if component.gosi_effective_from
			and payroll_date >= getdate(component.gosi_effective_from)
			and (not component.gosi_effective_to or payroll_date <= getdate(component.gosi_effective_to))
		]
		if len(matches) != 1:
			row.gosi_rule_status = _("Missing rule") if not matches else _("Overlapping rules")
			continue

		component = matches[0]
		row.gosi_effective_from = component.gosi_effective_from
		row.gosi_effective_to = component.gosi_effective_to
		row.gosi_employer_rate = component.gosi_employer_rate
		row.gosi_salary_ceiling = component.gosi_salary_ceiling
		row.gosi_salary_components = component.gosi_salary_components
		row.gosi_rule_status = _("Matched")

		try:
			configured_components = parse_gosi_salary_component_config(component.gosi_salary_components)
			salary_slip = SimpleNamespace(
				earnings=details_by_slip.get(row.salary_slip, []),
				deductions=[],
			)
			salary_base, unused_aliases = get_gosi_salary_base(salary_slip, configured_components)
			row.gosi_salary_base = salary_base
			row.gosi_salary_after_ceiling = min(flt(salary_base), flt(component.gosi_salary_ceiling))
		except Exception:
			row.gosi_rule_status = _("Salary components unavailable")


def _get_summary(conditions, values):
	rows = frappe.db.sql(
		f"""
		SELECT
			detail.accrual_type,
			SUM(detail.amount) AS amount
		FROM `tabEmployee Accrual Ledger Detail` detail
		INNER JOIN `tabEmployee Accrual Ledger` ledger ON ledger.name = detail.parent
		INNER JOIN `tabEmployee` employee ON employee.name = ledger.employee
		LEFT JOIN `tabSalary Slip` salary_slip ON salary_slip.name = ledger.salary_slip
		LEFT JOIN `tabJournal Entry` journal_entry ON journal_entry.name = ledger.journal_entry
		WHERE {conditions}
		GROUP BY detail.accrual_type
		""",
		values,
		as_dict=True,
	)
	overall = frappe.db.sql(
		f"""
		SELECT COUNT(DISTINCT ledger.employee) AS employee_count,
			COUNT(DISTINCT ledger.salary_slip) AS salary_slip_count,
			COUNT(DISTINCT NULLIF(ledger.journal_entry, '')) AS journal_entry_count,
			COUNT(DISTINCT ledger.name) AS ledger_count
		FROM `tabEmployee Accrual Ledger Detail` detail
		INNER JOIN `tabEmployee Accrual Ledger` ledger ON ledger.name = detail.parent
		INNER JOIN `tabEmployee` employee ON employee.name = ledger.employee
		LEFT JOIN `tabSalary Slip` salary_slip ON salary_slip.name = ledger.salary_slip
		LEFT JOIN `tabJournal Entry` journal_entry ON journal_entry.name = ledger.journal_entry
		WHERE {conditions}
		""",
		values,
		as_dict=True,
	)[0]
	by_type = {row.accrual_type: flt(row.amount) for row in rows}
	return {
		"by_type": by_type,
		"total": sum(by_type.values()),
		"employee_count": cint(overall.employee_count),
		"salary_slip_count": cint(overall.salary_slip_count),
		"journal_entry_count": cint(overall.journal_entry_count),
		"ledger_count": cint(overall.ledger_count),
	}


def _get_report_summary(summary):
	items = [{"label": _("Total Accrual"), "value": summary["total"], "datatype": "Currency"}]
	for accrual_type in REPORT_ACCRUAL_TYPES:
		items.append(
			{"label": _(accrual_type), "value": summary["by_type"].get(accrual_type, 0), "datatype": "Currency"}
		)
	items.extend(
		[
			{"label": _("Employees"), "value": summary["employee_count"], "datatype": "Int"},
			{"label": _("Salary Slips"), "value": summary["salary_slip_count"], "datatype": "Int"},
			{"label": _("Journal Entries"), "value": summary["journal_entry_count"], "datatype": "Int"},
		]
	)
	return items


def _get_type_chart(summary):
	labels = list(REPORT_ACCRUAL_TYPES)
	return {
		"data": {
			"labels": labels,
			"datasets": [{"name": _("Accrual Amount"), "values": [summary["by_type"].get(label, 0) for label in labels]}],
		},
		"type": "bar",
		"colors": ["#2F6B5F"],
	}


def get_columns():
	return [
		{"fieldname": "posting_date", "label": _("Posting Date"), "fieldtype": "Date", "width": 105},
		{"fieldname": "employee", "label": _("Employee"), "fieldtype": "Link", "options": "Employee", "width": 125},
		{"fieldname": "employee_name", "label": _("Employee Name"), "fieldtype": "Data", "width": 160},
		{"fieldname": "company", "label": _("Company"), "fieldtype": "Link", "options": "Company", "width": 140},
		{"fieldname": "department", "label": _("Department"), "fieldtype": "Link", "options": "Department", "width": 130},
		{"fieldname": "designation", "label": _("Designation"), "fieldtype": "Link", "options": "Designation", "width": 130},
		{"fieldname": "cost_center", "label": _("Cost Center"), "fieldtype": "Link", "options": "Cost Center", "width": 150},
		{"fieldname": "gosi_category", "label": _("GOSI Category"), "fieldtype": "Data", "width": 145},
		{"fieldname": "salary_slip", "label": _("Salary Slip"), "fieldtype": "Link", "options": "Salary Slip", "width": 155},
		{"fieldname": "payroll_period", "label": _("Payroll Period"), "fieldtype": "Data", "width": 180},
		{"fieldname": "accrual_type", "label": _("Accrual Type"), "fieldtype": "Data", "width": 120},
		{"fieldname": "accrual_formula", "label": _("Accrual Formula"), "fieldtype": "Link", "options": "Accrual Formula", "width": 190},
		{"fieldname": "formula_value", "label": _("Formula Value"), "fieldtype": "Data", "width": 110},
		{"fieldname": "accrual_amount", "label": _("Accrual Amount"), "fieldtype": "Currency", "width": 125},
		{"fieldname": "expense_account", "label": _("Expense Account"), "fieldtype": "Link", "options": "Account", "width": 180},
		{"fieldname": "liability_account", "label": _("Liability/Payable Account"), "fieldtype": "Link", "options": "Account", "width": 190},
		{"fieldname": "journal_entry", "label": _("Journal Entry"), "fieldtype": "Link", "options": "Journal Entry", "width": 150},
		{"fieldname": "journal_entry_status", "label": _("JE Status"), "fieldtype": "Data", "width": 95},
		{"fieldname": "ledger_status", "label": _("Ledger Status"), "fieldtype": "Data", "width": 105},
		{"fieldname": "process_status", "label": _("Process Status"), "fieldtype": "Data", "width": 105},
		{"fieldname": "gosi_effective_from", "label": _("GOSI Effective From"), "fieldtype": "Date", "width": 135},
		{"fieldname": "gosi_effective_to", "label": _("GOSI Effective To"), "fieldtype": "Date", "width": 125},
		{"fieldname": "gosi_salary_components", "label": _("GOSI Salary Components"), "fieldtype": "Data", "width": 210},
		{"fieldname": "gosi_salary_base", "label": _("GOSI Salary Base"), "fieldtype": "Currency", "width": 130},
		{"fieldname": "gosi_salary_ceiling", "label": _("GOSI Ceiling"), "fieldtype": "Currency", "width": 115},
		{"fieldname": "gosi_salary_after_ceiling", "label": _("Salary After Ceiling"), "fieldtype": "Currency", "width": 145},
		{"fieldname": "gosi_employer_rate", "label": _("Employer Rate"), "fieldtype": "Percent", "width": 110},
		{"fieldname": "gosi_rule_status", "label": _("GOSI Rule Status"), "fieldtype": "Data", "width": 150},
		{"fieldname": "gosi_metadata_source", "label": _("GOSI Metadata Source"), "fieldtype": "Data", "width": 245},
		{"fieldname": "employee_accrual_ledger", "label": _("Accrual Ledger"), "fieldtype": "Link", "options": "Employee Accrual Ledger", "width": 145},
		{"fieldname": "remarks", "label": _("Remarks"), "fieldtype": "Data", "width": 180},
	]
