import unittest
from unittest.mock import patch

import frappe

from payroll_custom.payroll_custom.report.accrual_management_report import accrual_management_report
from payroll_custom.payroll_custom.utils import accrual_reporting


class TestAccrualReporting(unittest.TestCase):
	def test_build_detail_conditions_applies_filters_in_sql(self):
		with patch.object(accrual_reporting, "get_match_cond", return_value=""):
			conditions, values = accrual_reporting.build_detail_conditions(
				frappe._dict(
					company="Test Company",
					employee="EMP-001",
					department="Accounts",
					cost_center="Main - TC",
					gosi_category="Saudi New System",
					accrual_type="Employer GOSI",
					from_date="2026-07-01",
					to_date="2026-07-31",
				)
			)

		self.assertIn("ledger.company = %(company)s", conditions)
		self.assertIn("employee.department = %(department)s", conditions)
		self.assertIn("detail.accrual_type = %(accrual_type)s", conditions)
		self.assertIn("ledger.posting_date >= %(from_date)s", conditions)
		self.assertEqual(values["gosi_category"], "Saudi New System")

	def test_reconciliation_type_filter_selects_ledgers_but_sums_all_details(self):
		with patch.object(accrual_reporting, "frappe") as mock_frappe, patch.object(
			accrual_reporting, "get_match_cond", return_value=""
		):
			mock_frappe._dict.side_effect = frappe._dict
			mock_frappe.db.sql.return_value = []
			accrual_reporting.get_reconciliation(
				frappe._dict(company="Test Company", accrual_type="EOS"),
				limit=25,
			)

		query, values = mock_frappe.db.sql.call_args.args[:2]
		self.assertIn("EXISTS (SELECT 1 FROM `tabEmployee Accrual Ledger Detail` detail_filter", query)
		self.assertNotIn("detail.accrual_type = %(accrual_type)s", query)
		self.assertIn("SUM(detail.amount) AS ledger_amount", query)
		self.assertEqual(values["reconciliation_accrual_type"], "EOS")

	def test_permission_conditions_wrap_ledger_and_employee_match_rules(self):
		with patch.object(accrual_reporting, "get_match_cond", return_value=" and (`tabEmployee`.company = 'ACME')"):
			conditions = accrual_reporting.get_reporting_permission_conditions()

		self.assertIn("ledger.name IN (SELECT `tabEmployee Accrual Ledger`.name", conditions[0])
		self.assertIn("ledger.employee IN (SELECT `tabEmployee`.name", conditions[1])
		self.assertIn("`tabEmployee`.company = 'ACME'", conditions[1])

	def test_account_summary_uses_actual_journal_entry_rows(self):
		with patch.object(accrual_reporting, "frappe") as mock_frappe, patch.object(
			accrual_reporting, "_", side_effect=lambda value: value
		):
			mock_frappe.db.sql.return_value = [frappe._dict(expense=125, liability=125)]
			result = accrual_reporting._get_account_summary("ledger.docstatus < 2", {})

		query = mock_frappe.db.sql.call_args.args[0]
		self.assertIn("FROM `tabJournal Entry Account` account", query)
		self.assertIn("SUM(account.debit_in_account_currency)", query)
		self.assertIn("SUM(account.credit_in_account_currency)", query)
		self.assertNotIn("detail.expense_account", query)
		self.assertEqual(result[0]["value"], 125)

	def test_kpis_calculate_period_totals_from_persisted_detail_amount(self):
		row = frappe._dict(
			total_accrual=125, current_month_accrual=25, current_year_accrual=125,
			eos=100, vacation=0, ticket=0, iqama=0, employer_gosi=25,
			current_month_gosi=25, current_year_gosi=25, employees=1, salary_slips=1,
			ledgers=1, journal_entries=1, submitted_journal_entries=1,
			draft_journal_entries=0, unposted=0,
		)
		with patch.object(accrual_reporting, "frappe") as mock_frappe, patch.object(
			accrual_reporting, "get_match_cond", return_value=""
		), patch.object(
			accrual_reporting, "nowdate", return_value="2026-07-15"
		):
			mock_frappe.db.sql.side_effect = [[row], [(0,)], [(0,)], []]
			result = accrual_reporting.get_kpis("ledger.docstatus < 2", {}, frappe._dict())

		query, values = mock_frappe.db.sql.call_args_list[0].args[:2]
		self.assertIn("THEN detail.amount ELSE 0 END), 0) AS current_month_accrual", query)
		self.assertIn("THEN detail.amount ELSE 0 END), 0) AS current_year_gosi", query)
		self.assertIn("current_month_start", values)
		self.assertEqual(result["current_month_accrual"], 25)
		self.assertEqual(result["submitted_journal_entries"], 1)

	def test_report_summary_uses_global_distinct_counts(self):
		type_rows = [
			frappe._dict(accrual_type="EOS", amount=100),
			frappe._dict(accrual_type="Employer GOSI", amount=25),
		]
		overall = frappe._dict(employee_count=2, salary_slip_count=3, journal_entry_count=3, ledger_count=3)
		with patch.object(accrual_management_report, "frappe") as mock_frappe:
			mock_frappe.db.sql.side_effect = [type_rows, [overall]]
			summary = accrual_management_report._get_summary("ledger.docstatus < 2", {})

		self.assertEqual(summary["total"], 125)
		self.assertEqual(summary["employee_count"], 2)
		self.assertEqual(summary["salary_slip_count"], 3)
		self.assertEqual(summary["journal_entry_count"], 3)

	def test_report_applies_payroll_entry_and_accrual_plan_filters(self):
		with patch.object(accrual_management_report, "get_reporting_permission_conditions", return_value=[]):
			conditions, values = accrual_management_report._build_conditions(
				frappe._dict(payroll_entry="PAYROLL-TEST", accrual_advance="PLAN-TEST")
			)

		self.assertIn("ledger.payroll_entry = %(payroll_entry)s", conditions)
		self.assertIn("ledger.accrual_advance = %(accrual_advance)s", conditions)
		self.assertEqual(values["payroll_entry"], "PAYROLL-TEST")
		self.assertEqual(values["accrual_advance"], "PLAN-TEST")


if __name__ == "__main__":
	unittest.main()
