import frappe
from frappe.utils import flt


def _get_payroll_payable_account_from_slip(slip):
	payable = slip.get("payroll_payable_account")
	if payable:
		return payable

	if slip.get("payroll_entry"):
		payable = frappe.db.get_value("Payroll Entry", slip.payroll_entry, "payroll_payable_account")
		if payable:
			return payable

	company = slip.get("company")
	for dt, field in [
		("Payroll Settings", "payroll_payable_account"),
		("Company", "default_payroll_payable_account"),
		("Company", "default_payable_account"),
	]:
		try:
			val = (
				frappe.db.get_single_value(dt, field)
				if dt == "Payroll Settings"
				else frappe.db.get_value(dt, company, field)
			)
			if val:
				return val
		except Exception:
			pass

	frappe.throw(
		"Payroll Payable Account not found. Please set Payroll Payable Account in Payroll Entry "
		"or configure Payroll Settings/Company defaults."
	)


def _get_component_expense_account(salary_component: str, company: str):
	acc = frappe.db.get_value(
		"Salary Component Account",
		{"parent": salary_component, "company": company},
		"account",
	)

	if not acc:
		try:
			if frappe.get_meta("Salary Component").has_field("account"):
				acc = frappe.db.get_value("Salary Component", salary_component, "account")
		except Exception:
			pass

	return acc


def _validate_not_stock_account(account: str, title: str):
	if not account:
		return

	acc_type, is_group = frappe.db.get_value("Account", account, ["account_type", "is_group"])
	if is_group:
		frappe.throw(f"'{title}' is mapped to GROUP account '{account}'. Please select a ledger account.")

	if acc_type in ("Stock", "Stock Received But Not Billed"):
		frappe.throw(
			f"'{title}' is mapped to STOCK account '{account}'.\n\n"
			"Stock accounts can only be updated via Stock Transactions.\n"
			"Fix Salary Component → Accounts mapping to an Expense/Payable account."
		)


def _get_employee_cost_center(employee: str):
	"""
	Employee cost center fieldnames differ by setups.
	We try common ones safely.
	"""
	if not employee:
		return None

	employee_fields = []
	meta = frappe.get_meta("Employee")
	for f in ["cost_center", "payroll_cost_center", "default_cost_center"]:
		if meta.has_field(f):
			employee_fields.append(f)

	if not employee_fields:
		return None

	values = frappe.db.get_value("Employee", employee, employee_fields, as_dict=True)
	if not values:
		return None

	for f in employee_fields:
		if values.get(f):
			return values.get(f)

	return None


def _get_company_default_cost_center(company: str):
	"""
	Company default cost center field name also varies.
	We'll try common ones, then Global Defaults.
	"""
	if company:
		for f in ["cost_center", "default_cost_center"]:
			try:
				if frappe.get_meta("Company").has_field(f):
					val = frappe.db.get_value("Company", company, f)
					if val:
						return val
			except Exception:
				pass

	try:
		# sometimes Global Defaults has default_cost_center
		if frappe.get_meta("Global Defaults").has_field("default_cost_center"):
			val = frappe.db.get_single_value("Global Defaults", "default_cost_center")
			if val:
				return val
	except Exception:
		pass

	return None


def _resolve_cost_center(doc):
	"""
	Force Cost Center to come from Employee first.
	Then slip / payroll entry / company default.
	"""
	# 1) Employee cost center
	cc = _get_employee_cost_center(doc.employee)
	if cc:
		return cc

	# 2) Salary Slip cost center
	cc = doc.get("cost_center")
	if cc:
		return cc

	# 3) Payroll Entry cost center
	if doc.get("payroll_entry"):
		try:
			if frappe.get_meta("Payroll Entry").has_field("cost_center"):
				cc = frappe.db.get_value("Payroll Entry", doc.payroll_entry, "cost_center")
				if cc:
					return cc
		except Exception:
			pass

	# 4) Company default cost center
	cc = _get_company_default_cost_center(doc.company)
	if cc:
		return cc

	return None


def create_salary_slip_journal_entry(doc, method=None):
	rule = _get_company_rule(doc.company)
	if not rule or not rule.get("enabled"):
		return

	# prevent duplicates
	existing_je = doc.get("custom_salary_slip_journal_entry")
	if existing_je:
		return

	credit_account = rule.get("credit_account_override") or _get_payroll_payable_account_from_slip(doc)
	_validate_not_stock_account(credit_account, "Payroll Payable / Accrued")

	posting_date = doc.posting_date or doc.end_date or frappe.utils.today()

	# ✅ resolve cost center (employee first)
	cost_center = _resolve_cost_center(doc)
	if not cost_center:
		frappe.throw(
			f"Cost Center is missing for Salary Slip {doc.name} (Employee {doc.employee}).\n"
			"Set Cost Center on Employee OR set default Cost Center on Company."
		)

	je = frappe.new_doc("Journal Entry")
	je.voucher_type = "Journal Entry"
	je.company = doc.company
	je.posting_date = posting_date
	je.user_remark = f"Salary Slip JE: {doc.name} | Employee: {doc.employee}"

	# Allowed reference types only
	ref_type = "Payroll Entry" if doc.get("payroll_entry") else ""
	ref_name = doc.get("payroll_entry") if doc.get("payroll_entry") else ""

	total_debit = 0.0

	for row in (doc.earnings or []):
		amount = flt(row.amount)
		if amount <= 0:
			continue

		account = _get_component_expense_account(row.salary_component, doc.company)
		if not account:
			frappe.throw(
				f"Missing account mapping for Salary Component '{row.salary_component}' "
				f"for company '{doc.company}'.\n"
				"Set it in Salary Component → Accounts."
			)

		_validate_not_stock_account(account, f"Salary Component: {row.salary_component}")

		je.append(
			"accounts",
			{
				"account": account,
				"debit_in_account_currency": amount,
				"credit_in_account_currency": 0,
				"party_type": "Employee",
				"party": doc.employee,
				"cost_center": cost_center,  # ✅ always set
				"reference_type": ref_type,
				"reference_name": ref_name,
			},
		)
		total_debit += amount

	if total_debit > 0:
		je.append(
			"accounts",
			{
				"account": credit_account,
				"debit_in_account_currency": 0,
				"credit_in_account_currency": flt(total_debit),
				"party_type": "Employee",
				"party": doc.employee,
				"cost_center": cost_center,  # ✅ also set
				"reference_type": ref_type,
				"reference_name": ref_name,
			},
		)

	je.flags.ignore_permissions = True
	je.insert()
	je.submit()

	if frappe.get_meta("Salary Slip").has_field("custom_salary_slip_journal_entry"):
		doc.db_set("custom_salary_slip_journal_entry", je.name, update_modified=False)


def cancel_salary_slip_journal_entry(doc, method=None):
	je_name = doc.get("custom_salary_slip_journal_entry")
	if not je_name:
		return

	if frappe.db.exists("Journal Entry", je_name):
		je = frappe.get_doc("Journal Entry", je_name)
		if je.docstatus == 1:
			je.cancel()

	if frappe.get_meta("Salary Slip").has_field("custom_salary_slip_journal_entry"):
		doc.db_set("custom_salary_slip_journal_entry", "", update_modified=False)


def _get_company_rule(company):
	settings = frappe.get_single("Salary Slip JE Settings")
	rows = getattr(settings, "company_rules", None) or []
	for r in rows:
		if r.company == company:
			return r.as_dict()
	return None
