import json
from collections import Counter

import frappe
from frappe import _
from frappe.desk.reportview import get_match_cond
from frappe.utils import cint, flt, get_first_day, getdate, nowdate


ACCRUAL_TYPES = ("EOS", "Vacation", "Ticket", "Iqama", "Employer GOSI")


def validate_reporting_access():
	if not frappe.has_permission("Employee Accrual Ledger", "read"):
		frappe.throw(_("You do not have permission to view accrual reporting."), frappe.PermissionError)


def get_permission_condition(doctype, reference):
	"""Return an alias-safe SQL condition containing Frappe's user match rules."""
	match_condition = get_match_cond(doctype)
	if not match_condition:
		return "1 = 1"

	table = f"`tab{doctype}`"
	return f"{reference} IN (SELECT {table}.name FROM {table} WHERE 1 = 1 {match_condition})"


def get_reporting_permission_conditions():
	return [
		get_permission_condition("Employee Accrual Ledger", "ledger.name"),
		get_permission_condition("Employee", "ledger.employee"),
	]


def build_detail_conditions(filters=None):
	filters = frappe._dict(filters or {})
	conditions = ["ledger.docstatus < 2", *get_reporting_permission_conditions()]
	values = {}
	direct_filters = {
		"company": "ledger.company",
		"employee": "ledger.employee",
		"department": "employee.department",
		"designation": "employee.designation",
		"cost_center": "employee.payroll_cost_center",
		"gosi_category": "employee.custom_gosi_category",
		"accrual_type": "detail.accrual_type",
	}
	for fieldname, column in direct_filters.items():
		value = filters.get(fieldname)
		if value:
			if fieldname == "gosi_category" and value == "Blank/Unassigned":
				conditions.append("COALESCE(employee.custom_gosi_category, '') = ''")
			else:
				conditions.append(f"{column} = %({fieldname})s")
				values[fieldname] = value

	if filters.get("from_date"):
		conditions.append("ledger.posting_date >= %(from_date)s")
		values["from_date"] = getdate(filters.from_date)
	if filters.get("to_date"):
		conditions.append("ledger.posting_date <= %(to_date)s")
		values["to_date"] = getdate(filters.to_date)

	return " AND ".join(conditions), values


@frappe.whitelist()
def get_dashboard_data(filters=None):
	validate_reporting_access()
	filters = frappe._dict(frappe.parse_json(filters) if isinstance(filters, str) else (filters or {}))
	conditions, values = build_detail_conditions(filters)
	exceptions = _collect_exception_rows(filters)

	return {
		"kpis": get_kpis(conditions, values, filters),
		"charts": get_charts(conditions, values),
		"current_gosi_rates": get_current_gosi_rates(filters),
		"reconciliation": get_reconciliation(filters, limit=25),
		"gosi_analysis": get_gosi_analysis(filters, limit=50),
		"exception_counts": dict(Counter(row.issue_type for row in exceptions)),
		"exceptions": exceptions[:100],
	}


def get_kpis(conditions, values, filters):
	period_values = dict(values)
	today = getdate(nowdate())
	period_values.update(
		{
			"current_month_start": get_first_day(today),
			"current_year_start": today.replace(month=1, day=1),
			"today": today,
		}
	)
	row = frappe.db.sql(
		f"""
		SELECT
			COALESCE(SUM(detail.amount), 0) AS total_accrual,
			COALESCE(SUM(CASE WHEN detail.accrual_type = 'EOS' THEN detail.amount ELSE 0 END), 0) AS eos,
			COALESCE(SUM(CASE WHEN detail.accrual_type = 'Vacation' THEN detail.amount ELSE 0 END), 0) AS vacation,
			COALESCE(SUM(CASE WHEN detail.accrual_type = 'Ticket' THEN detail.amount ELSE 0 END), 0) AS ticket,
			COALESCE(SUM(CASE WHEN detail.accrual_type = 'Iqama' THEN detail.amount ELSE 0 END), 0) AS iqama,
			COALESCE(SUM(CASE WHEN detail.accrual_type = 'Employer GOSI' THEN detail.amount ELSE 0 END), 0) AS employer_gosi,
			COALESCE(SUM(CASE WHEN ledger.posting_date BETWEEN %(current_month_start)s AND %(today)s THEN detail.amount ELSE 0 END), 0) AS current_month_accrual,
			COALESCE(SUM(CASE WHEN ledger.posting_date BETWEEN %(current_year_start)s AND %(today)s THEN detail.amount ELSE 0 END), 0) AS current_year_accrual,
			COALESCE(SUM(CASE WHEN detail.accrual_type = 'Employer GOSI' AND ledger.posting_date BETWEEN %(current_month_start)s AND %(today)s THEN detail.amount ELSE 0 END), 0) AS current_month_gosi,
			COALESCE(SUM(CASE WHEN detail.accrual_type = 'Employer GOSI' AND ledger.posting_date BETWEEN %(current_year_start)s AND %(today)s THEN detail.amount ELSE 0 END), 0) AS current_year_gosi,
			COUNT(DISTINCT ledger.employee) AS employees,
			COUNT(DISTINCT ledger.salary_slip) AS salary_slips,
			COUNT(DISTINCT ledger.name) AS ledgers,
			COUNT(DISTINCT NULLIF(ledger.journal_entry, '')) AS journal_entries,
			COUNT(DISTINCT CASE WHEN journal_entry.docstatus = 1 THEN journal_entry.name END) AS submitted_journal_entries,
			COUNT(DISTINCT CASE WHEN journal_entry.docstatus = 0 THEN journal_entry.name END) AS draft_journal_entries,
			COUNT(DISTINCT CASE WHEN COALESCE(ledger.journal_entry, '') = '' THEN ledger.name END) AS unposted
		FROM `tabEmployee Accrual Ledger Detail` detail
		INNER JOIN `tabEmployee Accrual Ledger` ledger ON ledger.name = detail.parent
		INNER JOIN `tabEmployee` employee ON employee.name = ledger.employee
		LEFT JOIN `tabJournal Entry` journal_entry ON journal_entry.name = ledger.journal_entry
		WHERE {conditions}
		""",
		period_values,
		as_dict=True,
	)[0]

	employee_conditions = [
		"employee.status = 'Active'",
		"COALESCE(employee.custom_gosi_category, '') = ''",
		get_permission_condition("Employee", "employee.name"),
	]
	employee_values = {}
	if filters.get("company"):
		employee_conditions.append("employee.company = %(employee_company)s")
		employee_values["employee_company"] = filters.company
	if filters.get("employee"):
		employee_conditions.append("employee.name = %(missing_employee)s")
		employee_values["missing_employee"] = filters.employee
	if filters.get("cost_center"):
		employee_conditions.append("employee.payroll_cost_center = %(missing_cost_center)s")
		employee_values["missing_cost_center"] = filters.cost_center
	if filters.get("gosi_category") and filters.gosi_category != "Blank/Unassigned":
		missing_category = 0
	else:
		missing_category = frappe.db.sql(
			f"SELECT COUNT(*) FROM `tabEmployee` employee WHERE {' AND '.join(employee_conditions)}",
			employee_values,
		)[0][0]

	failed = _count_failed_logs(filters)
	gosi_categories = _get_gosi_category_metrics(conditions, values)
	return {
		**{
			key: flt(row.get(key))
			for key in (
				"total_accrual", "current_month_accrual", "current_year_accrual", "eos", "vacation",
				"ticket", "iqama", "employer_gosi", "current_month_gosi", "current_year_gosi",
			)
		},
		**{
			key: cint(row.get(key))
			for key in (
				"employees", "salary_slips", "ledgers", "journal_entries", "submitted_journal_entries",
				"draft_journal_entries", "unposted",
			)
		},
		"failed_unposted": cint(row.unposted) + failed,
		"missing_gosi_category": cint(missing_category),
		"gosi_categories": gosi_categories,
	}


def _get_gosi_category_metrics(conditions, values):
	return frappe.db.sql(
		f"""
		SELECT COALESCE(NULLIF(employee.custom_gosi_category, ''), 'Blank/Unassigned') AS category,
			SUM(detail.amount) AS amount
		FROM `tabEmployee Accrual Ledger Detail` detail
		INNER JOIN `tabEmployee Accrual Ledger` ledger ON ledger.name = detail.parent
		INNER JOIN `tabEmployee` employee ON employee.name = ledger.employee
		WHERE {conditions} AND detail.accrual_type = 'Employer GOSI'
		GROUP BY COALESCE(NULLIF(employee.custom_gosi_category, ''), 'Blank/Unassigned')
		ORDER BY category
		""",
		values,
		as_dict=True,
	)


def get_current_gosi_rates(filters):
	conditions = [
		"advance.is_active = 1",
		"component.is_active = 1",
		"component.is_employer_gosi = 1",
		"component.gosi_effective_from <= %(rate_date)s",
		"(component.gosi_effective_to IS NULL OR component.gosi_effective_to >= %(rate_date)s)",
		get_permission_condition("Accrual Advance", "advance.name"),
	]
	values = {"rate_date": getdate(nowdate())}
	if filters.get("company"):
		conditions.append("advance.company = %(rate_company)s")
		values["rate_company"] = filters.company
	if filters.get("gosi_category") and filters.gosi_category != "Blank/Unassigned":
		conditions.append("component.gosi_employee_category = %(rate_category)s")
		values["rate_category"] = filters.gosi_category

	return frappe.db.sql(
		f"""
		SELECT advance.company, component.gosi_employee_category AS category,
			component.gosi_employer_rate AS rate, component.gosi_effective_from AS effective_from,
			component.gosi_effective_to AS effective_to
		FROM `tabAccrual Component` component
		INNER JOIN `tabAccrual Advance` advance ON advance.name = component.parent
		WHERE {' AND '.join(conditions)}
		ORDER BY advance.company, component.gosi_employee_category, component.gosi_effective_from
		""",
		values,
		as_dict=True,
	)


def _count_failed_logs(filters):
	salary_slip_source = "COALESCE(NULLIF(process.salary_slip, ''), process.salary_slip_reference)"
	conditions = [
		"process.status = 'Failed'",
		get_permission_condition("Accrual Process Log", "process.name"),
		get_permission_condition("Salary Slip", salary_slip_source),
	]
	values = {}
	if filters.get("company"):
		conditions.append("salary_slip.company = %(failed_company)s")
		values["failed_company"] = filters.company
	if filters.get("employee"):
		conditions.append("process.employee = %(failed_employee)s")
		values["failed_employee"] = filters.employee
	if filters.get("from_date"):
		conditions.append("DATE(process.processed_on) >= %(failed_from_date)s")
		values["failed_from_date"] = getdate(filters.from_date)
	if filters.get("to_date"):
		conditions.append("DATE(process.processed_on) <= %(failed_to_date)s")
		values["failed_to_date"] = getdate(filters.to_date)
	return cint(
		frappe.db.sql(
			f"SELECT COUNT(*) FROM `tabAccrual Process Log` process "
			f"LEFT JOIN `tabSalary Slip` salary_slip ON salary_slip.name = {salary_slip_source} "
			f"WHERE {' AND '.join(conditions)}",
			values,
		)[0][0]
	)


def get_charts(conditions, values):
	monthly = frappe.db.sql(
		f"""
		SELECT DATE_FORMAT(ledger.posting_date, '%%Y-%%m') AS label,
			SUM(CASE WHEN detail.accrual_type = 'EOS' THEN detail.amount ELSE 0 END) AS eos,
			SUM(CASE WHEN detail.accrual_type = 'Vacation' THEN detail.amount ELSE 0 END) AS vacation,
			SUM(CASE WHEN detail.accrual_type = 'Ticket' THEN detail.amount ELSE 0 END) AS ticket,
			SUM(CASE WHEN detail.accrual_type = 'Iqama' THEN detail.amount ELSE 0 END) AS iqama,
			SUM(CASE WHEN detail.accrual_type = 'Employer GOSI' THEN detail.amount ELSE 0 END) AS employer_gosi
		FROM `tabEmployee Accrual Ledger Detail` detail
		INNER JOIN `tabEmployee Accrual Ledger` ledger ON ledger.name = detail.parent
		INNER JOIN `tabEmployee` employee ON employee.name = ledger.employee
		WHERE {conditions}
		GROUP BY DATE_FORMAT(ledger.posting_date, '%%Y-%%m') ORDER BY label
		""",
		values,
		as_dict=True,
	)

	return {
		"type": _grouped_chart("detail.accrual_type", conditions, values),
		"monthly": monthly,
		"gosi_monthly": [
			{"label": row.label, "value": row.employer_gosi}
			for row in monthly
		],
		"department": _grouped_chart("COALESCE(employee.department, 'Unassigned')", conditions, values),
		"cost_center": _grouped_chart("COALESCE(employee.payroll_cost_center, 'Unassigned')", conditions, values),
		"company": _grouped_chart("ledger.company", conditions, values),
		"gosi_category": _grouped_chart(
			"COALESCE(NULLIF(employee.custom_gosi_category, ''), 'Blank/Unassigned')",
			conditions + " AND detail.accrual_type = 'Employer GOSI'",
			values,
		),
		"employees": _grouped_chart("CONCAT(ledger.employee, ' - ', employee.employee_name)", conditions, values, limit=10),
		"accounts": _get_account_summary(conditions, values),
	}


def _grouped_chart(group_expression, conditions, values, limit=12):
	return frappe.db.sql(
		f"""
		SELECT {group_expression} AS label, SUM(detail.amount) AS value
		FROM `tabEmployee Accrual Ledger Detail` detail
		INNER JOIN `tabEmployee Accrual Ledger` ledger ON ledger.name = detail.parent
		INNER JOIN `tabEmployee` employee ON employee.name = ledger.employee
		WHERE {conditions}
		GROUP BY {group_expression}
		ORDER BY value DESC LIMIT {cint(limit)}
		""",
		values,
		as_dict=True,
	)


def _get_account_summary(conditions, values):
	row = frappe.db.sql(
		f"""
		SELECT COALESCE(SUM(account.debit_in_account_currency), 0) AS expense,
			COALESCE(SUM(account.credit_in_account_currency), 0) AS liability
		FROM `tabJournal Entry Account` account
		INNER JOIN (
			SELECT DISTINCT ledger.journal_entry
			FROM `tabEmployee Accrual Ledger Detail` detail
			INNER JOIN `tabEmployee Accrual Ledger` ledger ON ledger.name = detail.parent
			INNER JOIN `tabEmployee` employee ON employee.name = ledger.employee
			WHERE {conditions} AND COALESCE(ledger.journal_entry, '') != ''
		) filtered_journal_entry ON filtered_journal_entry.journal_entry = account.parent
		""",
		values,
		as_dict=True,
	)[0]
	return [{"label": _("Expense"), "value": flt(row.expense)}, {"label": _("Liability/Payable"), "value": flt(row.liability)}]


def get_reconciliation(filters=None, limit=100):
	filters = frappe._dict(filters or {})
	reconciliation_filters = frappe._dict(filters.copy())
	accrual_type = reconciliation_filters.pop("accrual_type", None)
	conditions, values = build_detail_conditions(reconciliation_filters)
	if accrual_type:
		conditions += (
			" AND EXISTS (SELECT 1 FROM `tabEmployee Accrual Ledger Detail` detail_filter "
			"WHERE detail_filter.parent = ledger.name AND detail_filter.accrual_type = %(reconciliation_accrual_type)s)"
		)
		values["reconciliation_accrual_type"] = accrual_type
	values["reconciliation_limit"] = min(max(cint(limit), 1), 500)
	return frappe.db.sql(
		f"""
		SELECT ledger.name AS employee_accrual_ledger, ledger.employee, employee.employee_name,
			ledger.company, ledger.posting_date, ledger.journal_entry,
			SUM(detail.amount) AS ledger_amount,
			COALESCE(je_total.total_debit, 0) AS journal_debit,
			COALESCE(je_total.total_credit, 0) AS journal_credit,
			SUM(detail.amount) - COALESCE(je_total.total_debit, 0) AS difference,
			CASE
				WHEN COALESCE(ledger.journal_entry, '') = '' THEN 'Missing Journal Entry'
				WHEN journal_entry.docstatus = 2 THEN 'Cancelled'
				WHEN journal_entry.docstatus = 0 THEN 'Draft'
				WHEN ABS(SUM(detail.amount) - COALESCE(je_total.total_debit, 0)) > 0.005
					OR ABS(SUM(detail.amount) - COALESCE(je_total.total_credit, 0)) > 0.005 THEN 'Unbalanced'
				ELSE 'Balanced'
			END AS reconciliation_status
		FROM `tabEmployee Accrual Ledger Detail` detail
		INNER JOIN `tabEmployee Accrual Ledger` ledger ON ledger.name = detail.parent
		INNER JOIN `tabEmployee` employee ON employee.name = ledger.employee
		LEFT JOIN `tabJournal Entry` journal_entry ON journal_entry.name = ledger.journal_entry
		LEFT JOIN (
			SELECT parent, SUM(debit_in_account_currency) AS total_debit,
				SUM(credit_in_account_currency) AS total_credit
			FROM `tabJournal Entry Account` GROUP BY parent
		) je_total ON je_total.parent = ledger.journal_entry
		WHERE {conditions}
		GROUP BY ledger.name, ledger.employee, employee.employee_name, ledger.company, ledger.posting_date,
			ledger.journal_entry, journal_entry.docstatus, je_total.total_debit, je_total.total_credit
		ORDER BY ledger.posting_date DESC
		LIMIT %(reconciliation_limit)s
		""",
		values,
		as_dict=True,
	)


def get_gosi_analysis(filters=None, limit=100):
	from payroll_custom.payroll_custom.report.accrual_management_report.accrual_management_report import (
		_enrich_gosi_details,
		_get_report_rows,
	)

	filters = frappe._dict(filters or {})
	filters.accrual_type = "Employer GOSI"
	conditions, values = build_detail_conditions(filters)
	values.update({"limit_start": 0, "page_length": min(max(cint(limit), 1), 500)})
	rows = _get_report_rows(conditions, values)
	_enrich_gosi_details(rows)
	return rows


def get_exception_rows(filters=None, limit=200):
	validate_reporting_access()
	filters = frappe._dict(filters or {})
	return _collect_exception_rows(filters)[: min(max(cint(limit), 1), 1000)]


def _collect_exception_rows(filters):
	rows = []
	rows.extend(_missing_gosi_categories(filters))
	rows.extend(_component_configuration_issues(filters))
	rows.extend(_missing_cost_center_mappings(filters))
	rows.extend(_salary_slip_gosi_component_issues(filters))
	rows.extend(_salary_slips_without_ledgers(filters))
	rows.extend(_ledger_and_journal_issues(filters))
	rows.extend(_orphan_journal_entries(filters))
	rows.extend(_reconciliation_mismatches(filters))
	rows.extend(_journal_entry_account_issues(filters))
	rows.extend(_failed_process_logs(filters))
	rows.extend(_duplicate_ledgers(filters))
	severity_order = {"Critical": 0, "Error": 1, "Warning": 2}
	rows.sort(key=lambda row: (severity_order.get(row.get("severity"), 9), row.get("issue_type") or ""))
	return rows


def _missing_gosi_categories(filters):
	conditions = [
		"status = 'Active'",
		"COALESCE(custom_gosi_category, '') = ''",
		get_permission_condition("Employee", "name"),
	]
	values = {}
	if filters.get("company"):
		conditions.append("company = %(company)s")
		values["company"] = filters.company
	if filters.get("employee"):
		conditions.append("name = %(employee)s")
		values["employee"] = filters.employee
	return [
		_issue("Missing GOSI Category", "Warning", row.company, row.name, "Employee", row.name, _("Active employee has no GOSI Category."))
		for row in frappe.db.sql(
			f"SELECT name, company FROM `tabEmployee` WHERE {' AND '.join(conditions)} LIMIT 250", values, as_dict=True
		)
	]


def _component_configuration_issues(filters):
	conditions = [
		"component.is_active = 1",
		get_permission_condition("Accrual Advance", "advance.name"),
	]
	values = {}
	if filters.get("company"):
		conditions.append("advance.company = %(component_company)s")
		values["component_company"] = filters.company
	components = frappe.db.sql(
		f"""
		SELECT component.*, advance.company
		FROM `tabAccrual Component` component
		INNER JOIN `tabAccrual Advance` advance ON advance.name = component.parent
		WHERE {' AND '.join(conditions)}
		""",
		values,
		as_dict=True,
	)
	issues = []
	for row in components:
		missing = []
		if not row.expense_account:
			missing.append(_("Expense Account"))
		if not row.liability_account:
			missing.append(_("Liability/Payable Account"))
		if row.is_employer_gosi:
			for fieldname, label in (
				("gosi_employee_category", _("GOSI Category")),
				("gosi_effective_from", _("Effective From")),
				("gosi_employer_rate", _("Employer Rate")),
				("gosi_salary_ceiling", _("Salary Ceiling")),
				("gosi_salary_components", _("Salary Components")),
			):
				if not row.get(fieldname):
					missing.append(label)
			if row.gosi_salary_components:
				try:
					parsed = json.loads(row.gosi_salary_components)
					if not isinstance(parsed, (dict, list)) or not parsed:
						raise ValueError
				except (TypeError, ValueError, json.JSONDecodeError):
					missing.append(_("Valid GOSI Salary Components JSON"))
		if missing:
			issues.append(
				_issue(
					"Employer GOSI Configuration" if row.is_employer_gosi else "Accrual Component Account",
					"Error", row.company, None, "Accrual Advance", row.parent,
					_("{0} is missing: {1}").format(row.accrual_type, ", ".join(missing)),
				)
			)
	return issues


def _missing_cost_center_mappings(filters):
	conditions = [
		"advance.is_active = 1",
		"component.is_active = 1",
		"mapping.name IS NULL",
		get_permission_condition("Accrual Advance", "advance.name"),
	]
	values = {}
	if filters.get("company"):
		conditions.append("advance.company = %(mapping_company)s")
		values["mapping_company"] = filters.company
	if filters.get("cost_center"):
		conditions.append("employee_cost_center.cost_center = %(mapping_cost_center)s")
		values["mapping_cost_center"] = filters.cost_center
	rows = frappe.db.sql(
		f"""
		SELECT advance.company, component.parent, component.accrual_type, employee_cost_center.cost_center,
			component.expense_account, component.liability_account
		FROM `tabAccrual Component` component
		INNER JOIN `tabAccrual Advance` advance ON advance.name = component.parent
		INNER JOIN (
			SELECT DISTINCT company, payroll_cost_center AS cost_center
			FROM `tabEmployee` WHERE status = 'Active' AND COALESCE(payroll_cost_center, '') != ''
		) employee_cost_center ON employee_cost_center.company = advance.company
		LEFT JOIN `tabAccrual Cost Center Account` mapping
			ON mapping.accrual_advance = component.parent
			AND mapping.accrual_type = component.accrual_type
			AND mapping.company = advance.company
			AND mapping.cost_center = employee_cost_center.cost_center
			AND mapping.is_active = 1
		WHERE {' AND '.join(conditions)} LIMIT 250
		""",
		values,
		as_dict=True,
	)
	issues = []
	for row in rows:
		fallback = bool(row.expense_account and row.liability_account)
		detail = _("No exact account mapping exists for {0} / {1}.").format(row.accrual_type, row.cost_center)
		if fallback:
			detail += " " + _("Runtime will use the component default accounts.")
		issues.append(
			_issue(
				"Missing Cost Center Account Mapping", "Warning" if fallback else "Error", row.company, None,
				"Accrual Advance", row.parent, detail,
			)
		)
	return issues


def _salary_slip_gosi_component_issues(filters):
	from payroll_custom.payroll_custom.utils.accrual import (
		normalize_salary_component_key,
		parse_gosi_salary_component_config,
	)

	conditions = ["salary_slip.docstatus = 1", "component.is_active = 1", "component.is_employer_gosi = 1"]
	conditions.extend(
		[
			get_permission_condition("Salary Slip", "salary_slip.name"),
			get_permission_condition("Employee", "salary_slip.employee"),
			get_permission_condition("Accrual Advance", "advance.name"),
		]
	)
	values = {}
	if filters.get("company"):
		conditions.append("salary_slip.company = %(gosi_slip_company)s")
		values["gosi_slip_company"] = filters.company
	if filters.get("employee"):
		conditions.append("salary_slip.employee = %(gosi_slip_employee)s")
		values["gosi_slip_employee"] = filters.employee
	if filters.get("from_date"):
		conditions.append("salary_slip.posting_date >= %(gosi_slip_from_date)s")
		values["gosi_slip_from_date"] = getdate(filters.from_date)
	if filters.get("to_date"):
		conditions.append("salary_slip.posting_date <= %(gosi_slip_to_date)s")
		values["gosi_slip_to_date"] = getdate(filters.to_date)
	rows = frappe.db.sql(
		f"""
		SELECT salary_slip.name, salary_slip.employee, salary_slip.company,
			component.parent AS accrual_advance, component.gosi_salary_components
		FROM `tabSalary Slip` salary_slip
		INNER JOIN `tabEmployee` employee ON employee.name = salary_slip.employee
		INNER JOIN `tabAccrual Advance` advance ON advance.company = salary_slip.company AND advance.is_active = 1
		INNER JOIN `tabAccrual Component` component ON component.parent = advance.name
			AND component.gosi_employee_category = employee.custom_gosi_category
			AND component.gosi_effective_from <= COALESCE(salary_slip.end_date, salary_slip.posting_date)
			AND (component.gosi_effective_to IS NULL OR component.gosi_effective_to >= COALESCE(salary_slip.end_date, salary_slip.posting_date))
		WHERE {' AND '.join(conditions)} LIMIT 250
		""",
		values,
		as_dict=True,
	)
	if not rows:
		return []

	slip_names = sorted({row.name for row in rows})
	details = frappe.get_all(
		"Salary Detail",
		filters={"parent": ["in", slip_names], "parenttype": "Salary Slip"},
		fields=["parent", "salary_component"],
	)
	components_by_slip = {}
	for detail in details:
		components_by_slip.setdefault(detail.parent, set()).add(normalize_salary_component_key(detail.salary_component))

	issues = []
	for row in rows:
		try:
			configured = parse_gosi_salary_component_config(row.gosi_salary_components)
		except Exception:
			continue
		missing = [
			component_name for unused_alias, component_name in configured
			if normalize_salary_component_key(component_name) not in components_by_slip.get(row.name, set())
		]
		if missing:
			issues.append(
				_issue(
					"Salary Slip Missing GOSI Component", "Critical", row.company, row.employee, "Salary Slip", row.name,
					_("Configured GOSI salary components are missing: {0}").format(", ".join(missing)), row.name,
				)
			)
	return issues


def _salary_slips_without_ledgers(filters):
	conditions = [
		"salary_slip.docstatus = 1",
		"advance.is_active = 1",
		"ledger.name IS NULL",
		get_permission_condition("Salary Slip", "salary_slip.name"),
		get_permission_condition("Employee", "salary_slip.employee"),
		get_permission_condition("Accrual Advance", "advance.name"),
	]
	values = {}
	if filters.get("company"):
		conditions.append("salary_slip.company = %(slip_company)s")
		values["slip_company"] = filters.company
	if filters.get("employee"):
		conditions.append("salary_slip.employee = %(slip_employee)s")
		values["slip_employee"] = filters.employee
	if filters.get("from_date"):
		conditions.append("salary_slip.posting_date >= %(slip_from_date)s")
		values["slip_from_date"] = getdate(filters.from_date)
	if filters.get("to_date"):
		conditions.append("salary_slip.posting_date <= %(slip_to_date)s")
		values["slip_to_date"] = getdate(filters.to_date)
	rows = frappe.db.sql(
		f"""
		SELECT salary_slip.name, salary_slip.employee, salary_slip.company, advance.name AS accrual_advance
		FROM `tabSalary Slip` salary_slip
		INNER JOIN `tabAccrual Advance` advance ON advance.company = salary_slip.company
		LEFT JOIN `tabEmployee Accrual Ledger` ledger ON ledger.salary_slip = salary_slip.name
			AND ledger.accrual_advance = advance.name AND ledger.docstatus < 2
		WHERE {' AND '.join(conditions)} LIMIT 250
		""",
		values,
		as_dict=True,
	)
	return [
		_issue("Salary Slip Without Accrual Ledger", "Critical", row.company, row.employee, "Salary Slip", row.name,
			_("No ledger exists for Accrual Advance {0}.").format(row.accrual_advance), salary_slip=row.name)
		for row in rows
	]


def _ledger_and_journal_issues(filters):
	conditions = ["ledger.docstatus < 2", *get_reporting_permission_conditions()]
	values = {}
	if filters.get("company"):
		conditions.append("ledger.company = %(ledger_company)s")
		values["ledger_company"] = filters.company
	if filters.get("employee"):
		conditions.append("ledger.employee = %(ledger_employee)s")
		values["ledger_employee"] = filters.employee
	if filters.get("from_date"):
		conditions.append("ledger.posting_date >= %(ledger_from_date)s")
		values["ledger_from_date"] = getdate(filters.from_date)
	if filters.get("to_date"):
		conditions.append("ledger.posting_date <= %(ledger_to_date)s")
		values["ledger_to_date"] = getdate(filters.to_date)
	rows = frappe.db.sql(
		f"""
		SELECT ledger.name, ledger.employee, ledger.company, ledger.salary_slip, ledger.journal_entry,
			ledger.total_accrual_amount, employee.payroll_cost_center, journal_entry.docstatus,
			detail.name AS detail_name, detail.expense_account, detail.liability_account
		FROM `tabEmployee Accrual Ledger` ledger
		INNER JOIN `tabEmployee` employee ON employee.name = ledger.employee
		LEFT JOIN `tabEmployee Accrual Ledger Detail` detail ON detail.parent = ledger.name
		LEFT JOIN `tabJournal Entry` journal_entry ON journal_entry.name = ledger.journal_entry
		WHERE {' AND '.join(conditions)} AND (
			COALESCE(ledger.journal_entry, '') = '' OR journal_entry.docstatus IN (0, 2)
			OR COALESCE(detail.expense_account, '') = '' OR COALESCE(detail.liability_account, '') = ''
			OR COALESCE(employee.payroll_cost_center, '') = '' OR COALESCE(ledger.total_accrual_amount, 0) = 0
		) LIMIT 300
		""",
		values,
		as_dict=True,
	)
	issues = []
	seen = set()
	for row in rows:
		if not row.journal_entry:
			key = (row.name, "missing-je")
			if key not in seen:
				issues.append(_issue("Accrual Ledger Without Journal Entry", "Critical", row.company, row.employee,
					"Employee Accrual Ledger", row.name, _("The accrual ledger has no Journal Entry."), row.salary_slip))
				seen.add(key)
		elif row.docstatus == 0:
			key = (row.name, "draft-je")
			if key not in seen:
				issues.append(_issue("Draft Journal Entry", "Warning", row.company, row.employee, "Journal Entry",
					row.journal_entry, _("Accrual Journal Entry is still Draft."), row.salary_slip))
				seen.add(key)
		elif row.docstatus == 2:
			key = (row.name, "cancelled-je")
			if key not in seen:
				issues.append(_issue("Cancelled Journal Entry", "Error", row.company, row.employee, "Journal Entry",
					row.journal_entry, _("Accrual Journal Entry is Cancelled."), row.salary_slip))
				seen.add(key)
		if not row.expense_account or not row.liability_account:
			if not row.expense_account:
				issues.append(_issue("Missing Expense Account", "Critical", row.company, row.employee,
					"Employee Accrual Ledger", row.name, _("Ledger detail {0} has no Expense Account.").format(row.detail_name), row.salary_slip))
			if not row.liability_account:
				issues.append(_issue("Missing Liability/Payable Account", "Critical", row.company, row.employee,
					"Employee Accrual Ledger", row.name, _("Ledger detail {0} has no Liability/Payable Account.").format(row.detail_name), row.salary_slip))
		if not row.payroll_cost_center:
			key = (row.name, "missing-cost-center")
			if key not in seen:
				issues.append(_issue("Missing Employee Cost Center", "Critical", row.company, row.employee,
					"Employee Accrual Ledger", row.name, _("Employee has no Payroll Cost Center."), row.salary_slip))
				seen.add(key)
		if not flt(row.total_accrual_amount):
			key = (row.name, "zero-ledger")
			if key not in seen:
				issues.append(_issue("Zero Amount Ledger", "Warning", row.company, row.employee,
					"Employee Accrual Ledger", row.name, _("Accrual Ledger total amount is zero."), row.salary_slip))
				seen.add(key)
	return issues


def _orphan_journal_entries(filters):
	conditions = [
		"journal_entry.voucher_type = 'Accrual Entry'",
		"ledger.name IS NULL",
		get_permission_condition("Journal Entry", "journal_entry.name"),
	]
	values = {}
	if filters.get("company"):
		conditions.append("journal_entry.company = %(orphan_company)s")
		values["orphan_company"] = filters.company
	if filters.get("from_date"):
		conditions.append("journal_entry.posting_date >= %(orphan_from_date)s")
		values["orphan_from_date"] = getdate(filters.from_date)
	if filters.get("to_date"):
		conditions.append("journal_entry.posting_date <= %(orphan_to_date)s")
		values["orphan_to_date"] = getdate(filters.to_date)
	rows = frappe.db.sql(
		f"""
		SELECT journal_entry.name, journal_entry.company, journal_entry.posting_date
		FROM `tabJournal Entry` journal_entry
		LEFT JOIN `tabEmployee Accrual Ledger` ledger ON ledger.journal_entry = journal_entry.name
		WHERE {' AND '.join(conditions)} LIMIT 200
		""",
		values,
		as_dict=True,
	)
	return [
		_issue("Orphan Accrual Entry Journal Entry", "Critical", row.company, None, "Journal Entry", row.name,
			_("Accrual Entry Journal Entry is not linked from an Employee Accrual Ledger."))
		for row in rows
	]


def _reconciliation_mismatches(filters):
	return [
		_issue(
			"Journal Entry Amount Mismatch", "Critical", row.company, row.employee,
			"Employee Accrual Ledger", row.employee_accrual_ledger,
			_("Ledger {0}, JE Debit {1}, JE Credit {2}.").format(
				row.ledger_amount, row.journal_debit, row.journal_credit
			),
		)
		for row in get_reconciliation(filters, limit=500)
		if row.reconciliation_status == "Unbalanced"
	]


def _journal_entry_account_issues(filters):
	conditions = [
		"COALESCE(account.account, '') = ''",
		*get_reporting_permission_conditions(),
		get_permission_condition("Journal Entry", "journal_entry.name"),
	]
	values = {}
	if filters.get("company"):
		conditions.append("journal_entry.company = %(je_account_company)s")
		values["je_account_company"] = filters.company
	rows = frappe.db.sql(
		f"""
		SELECT journal_entry.name, journal_entry.company, ledger.employee, ledger.salary_slip, account.idx
		FROM `tabJournal Entry Account` account
		INNER JOIN `tabJournal Entry` journal_entry ON journal_entry.name = account.parent
		INNER JOIN `tabEmployee Accrual Ledger` ledger ON ledger.journal_entry = journal_entry.name
		WHERE {' AND '.join(conditions)} LIMIT 100
		""",
		values,
		as_dict=True,
	)
	return [
		_issue("Journal Entry Row Missing Account", "Critical", row.company, row.employee, "Journal Entry", row.name,
			_("Journal Entry account row {0} has no Account.").format(row.idx), row.salary_slip)
		for row in rows
	]


def _failed_process_logs(filters):
	conditions = ["status = 'Failed'"]
	conditions.extend(
		[
			get_permission_condition("Accrual Process Log", "name"),
			get_permission_condition("Employee", "employee"),
		]
	)
	values = {}
	if filters.get("employee"):
		conditions.append("employee = %(process_employee)s")
		values["process_employee"] = filters.employee
	if filters.get("from_date"):
		conditions.append("DATE(processed_on) >= %(process_from_date)s")
		values["process_from_date"] = getdate(filters.from_date)
	if filters.get("to_date"):
		conditions.append("DATE(processed_on) <= %(process_to_date)s")
		values["process_to_date"] = getdate(filters.to_date)
	rows = frappe.db.sql(
		f"SELECT name, employee, COALESCE(NULLIF(salary_slip, ''), salary_slip_reference) AS salary_slip, message "
		f"FROM `tabAccrual Process Log` WHERE {' AND '.join(conditions)} LIMIT 250",
		values,
		as_dict=True,
	)
	return [
		_issue("Failed Accrual Processing", "Critical", None, row.employee, "Accrual Process Log", row.name,
			row.message or _("Accrual processing failed."), row.salary_slip)
		for row in rows
	]


def _duplicate_ledgers(filters):
	conditions = [
		"docstatus < 2",
		get_permission_condition("Employee Accrual Ledger", "name"),
		get_permission_condition("Employee", "employee"),
	]
	values = {}
	if filters.get("company"):
		conditions.append("company = %(duplicate_company)s")
		values["duplicate_company"] = filters.company
	rows = frappe.db.sql(
		f"""
		SELECT MIN(name) AS name, employee, company, salary_slip, accrual_advance, COUNT(*) AS duplicate_count
		FROM `tabEmployee Accrual Ledger` WHERE {' AND '.join(conditions)}
		GROUP BY employee, salary_slip, accrual_advance HAVING COUNT(*) > 1 LIMIT 100
		""",
		values,
		as_dict=True,
	)
	return [
		_issue("Duplicate Accrual Processing", "Critical", row.company, row.employee, "Employee Accrual Ledger", row.name,
			_("{0} ledgers exist for Salary Slip {1} and Accrual Advance {2}.").format(row.duplicate_count, row.salary_slip, row.accrual_advance), row.salary_slip)
		for row in rows
	]


def _issue(issue_type, severity, company, employee, reference_doctype, reference_name, detail, salary_slip=None):
	return frappe._dict(
		issue_type=issue_type,
		severity=severity,
		company=company,
		employee=employee,
		salary_slip=salary_slip,
		reference_doctype=reference_doctype,
		reference_name=reference_name,
		detail=detail,
	)
