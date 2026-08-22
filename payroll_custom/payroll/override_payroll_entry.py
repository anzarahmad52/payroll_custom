import hashlib

import frappe
from frappe import _
from frappe.utils import cint
from payroll_custom.payroll_custom.utils.accrual import process_salary_slip_accrual

try:
    from hrms.payroll.doctype.payroll_entry.payroll_entry import (
        PayrollEntry,
		get_filtered_employees,
        get_salary_structure,
        remove_payrolled_employees,
        set_fields_to_select,
        set_filter_conditions,
        show_payroll_submission_status,
    )
except Exception:
    from erpnext.hr.doctype.payroll_entry.payroll_entry import (
        PayrollEntry,
		get_filtered_employees,
        get_salary_structure,
        remove_payrolled_employees,
        set_fields_to_select,
        set_filter_conditions,
		show_payroll_submission_status,
    )

# try:
# 	from hrms.payroll.doctype.payroll_entry.payroll_entry import PayrollEntry
# except Exception:
# 	from erpnext.hr.doctype.payroll_entry.payroll_entry import PayrollEntry  # type: ignore


SETTINGS_DOTYPE = "Salary Slip JE Settings"


def _is_salary_slip_accrual_enabled():
	return bool(cint(frappe.db.get_single_value("Accrual Settings", "create_on_salary_slip_submit")))


def _ensure_salary_slip_accrual(salary_slip, enabled):
	if not enabled:
		return

	ledger_exists = frappe.db.exists(
		"Employee Accrual Ledger",
		{"salary_slip": salary_slip.name},
	)
	if not ledger_exists:
		process_salary_slip_accrual(salary_slip)
		ledger_exists = frappe.db.exists(
			"Employee Accrual Ledger",
			{"salary_slip": salary_slip.name},
		)
	if not ledger_exists:
		raise frappe.ValidationError(_("Accrual processing did not create Employee Accrual Ledger"))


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


def _extract_submission_error_message(error):
	message_log = frappe.message_log.pop() if frappe.message_log else str(error)

	try:
		if isinstance(message_log, str):
			return frappe.parse_json(message_log).get("message") or str(error)
		return message_log.get("message") or str(error)
	except Exception:
		return str(message_log) if message_log else str(error)


def _get_employees_including_submitted(filters):
	sal_struct = get_salary_structure(
		filters.company,
		filters.currency,
		filters.salary_slip_based_on_timesheet,
		filters.payroll_frequency,
	)

	if not sal_struct:
		return []

	return get_filtered_employees(
		sal_struct,
		filters,
		as_dict=True,
		ignore_match_conditions=True,
	)


def submit_salary_slips_for_employees_custom(payroll_entry_name, salary_slips, publish_progress=True):
	payroll_entry = frappe.get_cached_doc("Payroll Entry", payroll_entry_name)
	require_accrual_ledger = _is_salary_slip_accrual_enabled()

	try:
		submitted = []
		unsubmitted = []
		failure_details = []
		frappe.flags.via_payroll_entry = True
		count = 0
		target_slip_names = []

		for entry in salary_slips or []:
			salary_slip_name = entry[0] if isinstance(entry, (list, tuple)) else entry.get("name")
			if not salary_slip_name:
				continue

			target_slip_names.append(salary_slip_name)
			savepoint_name = "ss_" + hashlib.md5(salary_slip_name.encode("utf-8")).hexdigest()
			frappe.db.savepoint(savepoint_name)

			salary_slip = frappe.get_doc("Salary Slip", salary_slip_name)
			if salary_slip.net_pay < 0:
				frappe.db.rollback(save_point=savepoint_name)
				unsubmitted.append(salary_slip_name)
				failure_details.append(f"{salary_slip_name}: Net Pay is negative")
			else:
				try:
					salary_slip.submit()
					_ensure_salary_slip_accrual(salary_slip, require_accrual_ledger)

					submitted.append(salary_slip)
				except Exception as err:
					frappe.db.rollback(save_point=savepoint_name)

					try:
						if frappe.db.get_value("Salary Slip", salary_slip_name, "docstatus") == 1:
							frappe.db.set_value(
								"Salary Slip",
								salary_slip_name,
								"docstatus",
								0,
								update_modified=False,
							)
					except Exception:
						frappe.log_error(
							frappe.get_traceback(),
							f"Salary Slip rollback reconciliation failed for {salary_slip_name}",
						)

					unsubmitted.append(salary_slip_name)
					failure_details.append(
						f"{salary_slip_name}: {_extract_submission_error_message(err)}"
					)
					frappe.log_error(
						frappe.get_traceback(),
						f"Salary Slip submission/accrual failed for {salary_slip_name}",
					)

			count += 1
			if publish_progress:
				frappe.publish_progress(
					count * 100 / len(salary_slips), title=_("Submitting Salary Slips...")
				)

		all_submitted = bool(target_slip_names) and not unsubmitted

		if all_submitted:
			for slip_name in target_slip_names:
				slip_docstatus = frappe.db.get_value("Salary Slip", slip_name, "docstatus")
				ledger_exists = (
					frappe.db.exists("Employee Accrual Ledger", {"salary_slip": slip_name})
					if require_accrual_ledger
					else True
				)
				if slip_docstatus != 1 or not ledger_exists:
					all_submitted = False
					if slip_name not in unsubmitted:
						unsubmitted.append(slip_name)
						failure_details.append(
							f"{slip_name}: Salary Slip not fully posted with accrual ledger"
						)

		if submitted and all_submitted:
			payroll_entry.make_accrual_jv_entry(submitted)
			payroll_entry.email_salary_slip(submitted)
			error_message = ""
			if failure_details:
				error_message = _("Some salary slips failed to submit.") + "\n" + "\n".join(
					failure_details[:10]
				)
			payroll_entry.db_set(
				{"salary_slips_submitted": 1, "status": "Submitted", "error_message": error_message}
			)
		elif submitted or unsubmitted:
			error_message = _("Some salary slips failed to submit.")
			if failure_details:
				error_message += "\n" + "\n".join(failure_details[:10])
			payroll_entry.db_set(
				{"salary_slips_submitted": 0, "status": "Failed", "error_message": error_message}
			)
		elif salary_slips:
			error_message = _("No salary slips were submitted.")
			if failure_details:
				error_message += "\n" + "\n".join(failure_details[:10])
			payroll_entry.db_set(
				{"salary_slips_submitted": 0, "status": "Failed", "error_message": error_message}
			)
		else:
			payroll_entry.db_set(
				{"salary_slips_submitted": 0, "status": "Submitted", "error_message": ""}
			)

		show_payroll_submission_status(submitted, unsubmitted, payroll_entry)

	except Exception as e:
		frappe.db.rollback()
		frappe.log_error(frappe.get_traceback(), f"Payroll Entry submission failed for {payroll_entry.name}")
		payroll_entry.db_set({"error_message": str(e), "status": "Failed"})

	finally:
		frappe.db.commit()
		frappe.publish_realtime("completed_salary_slip_submission", user=frappe.session.user)

	frappe.flags.via_payroll_entry = False


class CustomPayrollEntry(PayrollEntry):
	"""
	Skip standard Payroll Entry bulk accrual JE creation
	when slip-wise JE is enabled for this company.

	Also exclude Supplier Sponsorship employees
	from Payroll Entry employee fetching.
	"""

	@frappe.whitelist()
	def fill_employee_details(self):
		# Keep HRMS standard logic for Payroll Entry employee fetch,
		# then apply only the sponsorship-specific exclusion.
		try:
			super().fill_employee_details()
		except frappe.ValidationError as err:
			# If all employees are already payrolled for the same period,
			# load them anyway so users can view/select without the blocking error.
			if "No employees found for the mentioned criteria" not in frappe.as_unicode(err):
				raise

			employees = _get_employees_including_submitted(self.make_filters())
			if not employees:
				raise

			self.set("employees", employees)
			self.number_of_employees = len(self.employees)
			self.update_employees_with_withheld_salaries()

		try:
			settings = frappe.get_single("Sponsorship Settings")
		except Exception:
			return self.get_employees_with_unmarked_attendance()

		if not (
			getattr(settings, "enable_sponsorship_payroll_control", 0)
			and getattr(settings, "exclude_supplier_sponsorship", 0)
		):
			return self.get_employees_with_unmarked_attendance()

		employee_ids = [row.employee for row in (self.employees or []) if row.employee]
		if not employee_ids:
			return self.get_employees_with_unmarked_attendance()

		supplier_sponsored = set(
			frappe.get_all(
				"Employee",
				filters={
					"name": ["in", employee_ids],
					"custom_sponsorship_type": "Supplier Sponsorship",
				},
				pluck="name",
			)
		)

		if not supplier_sponsored:
			return self.get_employees_with_unmarked_attendance()

		self.set(
			"employees",
			[row for row in (self.employees or []) if row.employee not in supplier_sponsored],
		)
		self.number_of_employees = len(self.employees)
		self.update_employees_with_withheld_salaries()

		if not self.employees:
			frappe.throw(
				_("No employees found after applying sponsorship exclusion settings.")
			)

		return self.get_employees_with_unmarked_attendance()

	@frappe.whitelist()
	def submit_salary_slips(self):
		self.check_permission("write")
		salary_slips = self.get_sal_slip_list(ss_status=0)

		if len(salary_slips) > 30 or getattr(frappe.flags, "enqueue_payroll_entry", False):
			self.db_set("status", "Queued")
			frappe.enqueue(
				"payroll_custom.payroll.override_payroll_entry.submit_salary_slips_for_employees_custom",
				timeout=3000,
				payroll_entry_name=self.name,
				salary_slips=salary_slips,
				publish_progress=False,
			)
			frappe.msgprint(
				_("Salary Slip submission is queued. It may take a few minutes"),
				alert=True,
				indicator="blue",
			)
		else:
			submit_salary_slips_for_employees_custom(self.name, salary_slips, publish_progress=False)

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
