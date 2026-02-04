import frappe

try:
	from hrms.payroll.doctype.payroll_entry.payroll_entry import PayrollEntry
except Exception:
	from erpnext.hr.doctype.payroll_entry.payroll_entry import PayrollEntry  # type: ignore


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
	"""

	def make_accrual_jv_entry(self, submitted_salary_slips=None):  # noqa
		company = getattr(self, "company", None)

		if company and is_slip_wise_je_enabled_for_company(company):
			# ✅ Do NOT create bulk JE
			_clear_bulk_je_field_if_exists(self)

			# optional comment
			try:
				self.add_comment(
					"Comment",
					"Slip-wise Salary Slip JE is enabled for this company. "
					"Skipping standard Payroll Entry Accrual Journal Entry.",
				)
			except Exception:
				pass

			return None

		return super().make_accrual_jv_entry(submitted_salary_slips)

	def on_cancel(self):
		return super().on_cancel()
