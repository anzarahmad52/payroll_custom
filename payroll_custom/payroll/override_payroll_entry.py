import frappe

try:
    from hrms.payroll.doctype.payroll_entry.payroll_entry import (
        PayrollEntry,
        get_salary_structure,
        remove_payrolled_employees,
        set_fields_to_select,
        set_filter_conditions,
    )
except Exception:
    from erpnext.hr.doctype.payroll_entry.payroll_entry import (
        PayrollEntry,
        get_salary_structure,
        remove_payrolled_employees,
        set_fields_to_select,
        set_filter_conditions,
    )

# try:
# 	from hrms.payroll.doctype.payroll_entry.payroll_entry import PayrollEntry
# except Exception:
# 	from erpnext.hr.doctype.payroll_entry.payroll_entry import PayrollEntry  # type: ignore


SETTINGS_DOTYPE = "Salary Slip JE Settings"


def _get_settings_doc():
	try:
		return frappe.get_single(SETTINGS_DOTYPE)
	except Exception:
		return None


def is_slip_wise_je_enabled_for_company(company: str) -> bool:
	if not company:
		return False

	settings = _get_settings_doc()
	if not settings:
		return False

	child_table_field_candidates = [
		"company_rules",
		"companies",
		"rules",
		"salary_slip_je_company_rule",
		"salary_slip_je_company_rules",
	]

	rows = None
	for f in child_table_field_candidates:
		if hasattr(settings, f):
			rows = getattr(settings, f)
			if rows:
				break

	if not rows:
		return False

	enabled_field_candidates = ["enabled", "is_enabled", "active", "enable"]

	for r in rows:
		row_company = getattr(r, "company", None)
		if row_company != company:
			continue

		for ef in enabled_field_candidates:
			if hasattr(r, ef):
				return bool(getattr(r, ef))

		return True

	return False


def _clear_bulk_je_field_if_exists(doc):
	"""
	Across HRMS versions the Payroll Entry field name differs.
	We clear the field only if it exists in this site schema.
	"""
	meta = frappe.get_meta("Payroll Entry")

	possible_fields = [
		"journal_entry",
		"accrual_jv",
		"accrual_journal_entry",
		"payroll_journal_entry",
		"salary_slip_jv",
		"salary_slip_journal_entry",
	]

	for f in possible_fields:
		if meta.has_field(f):
			try:
				doc.db_set(f, None, update_modified=False)
			except Exception:
				pass
			return


class CustomPayrollEntry(PayrollEntry):
	"""
	Skip standard Payroll Entry bulk accrual JE creation
	when slip-wise JE is enabled for this company.

	Also exclude Supplier Sponsorship employees
	from Payroll Entry employee fetching.
	"""

	@frappe.whitelist()
	def fill_employee_details(self):

		filters = self.make_filters()

		SalaryStructureAssignment = frappe.qb.DocType(
			"Salary Structure Assignment"
		)

		Employee = frappe.qb.DocType(
			"Employee"
		)

		sal_struct = get_salary_structure(
			filters.company,
			filters.currency,
			filters.salary_slip_based_on_timesheet,
			filters.payroll_frequency,
		)

		if not sal_struct:
			frappe.throw("No Salary Structure found.")

		query = (
			frappe.qb.from_(Employee)
			.join(SalaryStructureAssignment)
			.on(Employee.name == SalaryStructureAssignment.employee)
			.where(
				(SalaryStructureAssignment.docstatus == 1)
				& (Employee.status != "Inactive")
				& (Employee.company == filters.company)
				& (
					(Employee.date_of_joining <= filters.end_date)
					| (Employee.date_of_joining.isnull())
				)
				& (
					(Employee.relieving_date >= filters.start_date)
					| (Employee.relieving_date.isnull())
				)
				& (
					SalaryStructureAssignment.salary_structure.isin(
						sal_struct
					)
				)
				& (
					SalaryStructureAssignment.payroll_payable_account
					== filters.payroll_payable_account
				)
				& (
					filters.end_date
					>= SalaryStructureAssignment.from_date
				)
			)
		)

		# Sponsorship Filter
		try:
			settings = frappe.get_single(
				"Sponsorship Settings"
			)

			if (
				settings.enable_sponsorship_payroll_control
				and settings.exclude_supplier_sponsorship
			):
				query = query.where(
					(
						Employee.custom_sponsorship_type
						!= "Supplier Sponsorship"
					)
					| (
						Employee.custom_sponsorship_type.isnull()
					)
				)
		except Exception:
			pass

		query = set_fields_to_select(query)

		query = set_filter_conditions(
			query,
			filters,
			qb_object=Employee
		)

		employees = query.run(as_dict=True)

		self.set("employees", [])

		if employees:

			employees_to_check = {
				emp.employee: emp
				for emp in employees
			}

			employees = remove_payrolled_employees(
				employees_to_check,
				filters.start_date,
				filters.end_date
			)

			if isinstance(employees, dict):
				employees = list(employees.values())

			self.set(
				"employees",
				employees
			)
			# employees = remove_payrolled_employees(
			# 	employees_to_check,
			# 	filters.start_date,
			# 	filters.end_date
			# )

			# self.set(
			# 	"employees",
			# 	list(employees.values())
			# )

		self.number_of_employees = len(
			self.employees
		)

		self.update_employees_with_withheld_salaries()

		return self.get_employees_with_unmarked_attendance()

	def make_accrual_jv_entry(self, submitted_salary_slips=None):  # noqa

		company = getattr(self, "company", None)

		if company and is_slip_wise_je_enabled_for_company(company):

			_clear_bulk_je_field_if_exists(self)

			try:
				self.add_comment(
					"Comment",
					"Slip-wise Salary Slip JE is enabled for this company. "
					"Skipping standard Payroll Entry Accrual Journal Entry.",
				)
			except Exception:
				pass

			return None

		return super().make_accrual_jv_entry(
			submitted_salary_slips
		)

	def on_cancel(self):
		return super().on_cancel()