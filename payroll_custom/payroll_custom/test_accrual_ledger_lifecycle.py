import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from payroll_custom.payroll_custom.utils import accrual


class TestEmployeeAccrualLedgerLifecycle(unittest.TestCase):
	def make_salary_slip(self):
		return SimpleNamespace(
			employee="EMP-TEST",
			company="Test Company",
			name="SAL-SLIP-TEST",
			payroll_entry="PAYROLL-TEST",
			posting_date="2026-01-31",
		)

	def test_new_ledger_is_submitted_before_accounting_and_success_log(self):
		events = []
		ledger = SimpleNamespace(
			name="ACC-TEST",
			journal_entry="JE-TEST",
			insert=MagicMock(side_effect=lambda **kwargs: events.append("insert")),
			submit=MagicMock(side_effect=lambda: events.append("submit")),
			reload=MagicMock(side_effect=lambda: events.append("reload")),
		)
		mock_frappe = MagicMock()
		mock_frappe.db.exists.return_value = None
		mock_frappe.new_doc.return_value = ledger

		with (
			patch.object(accrual, "frappe", mock_frappe),
			patch.object(accrual, "calculate_accruals", return_value=125.0),
			patch.object(
				accrual,
				"create_accrual_journal_entry",
				side_effect=lambda value: events.append("journal_entry"),
			),
			patch.object(
				accrual,
				"create_accrual_process_log",
				side_effect=lambda **kwargs: events.append("success_log") or "LOG-TEST",
			),
		):
			result = accrual.create_employee_accrual_ledger(
				self.make_salary_slip(), "PLAN-TEST"
			)

		self.assertEqual(result, "ACC-TEST")
		self.assertEqual(
			events,
			["insert", "submit", "journal_entry", "reload", "success_log"],
		)
		ledger.insert.assert_called_once_with(ignore_permissions=True)
		ledger.submit.assert_called_once_with()

	def test_submit_failure_stops_accounting_and_success_log(self):
		ledger = SimpleNamespace(
			name="ACC-TEST",
			insert=MagicMock(),
			submit=MagicMock(side_effect=RuntimeError("submit failed")),
		)
		mock_frappe = MagicMock()
		mock_frappe.db.exists.return_value = None
		mock_frappe.new_doc.return_value = ledger

		with (
			patch.object(accrual, "frappe", mock_frappe),
			patch.object(accrual, "calculate_accruals", return_value=125.0),
			patch.object(accrual, "create_accrual_journal_entry") as create_je,
			patch.object(accrual, "create_accrual_process_log") as create_log,
		):
			with self.assertRaisesRegex(RuntimeError, "submit failed"):
				accrual.create_employee_accrual_ledger(
					self.make_salary_slip(), "PLAN-TEST"
				)

		create_je.assert_not_called()
		create_log.assert_not_called()

	def test_existing_active_ledger_remains_idempotent(self):
		mock_frappe = MagicMock()
		mock_frappe.db.exists.return_value = "ACC-EXISTING"

		with (
			patch.object(accrual, "frappe", mock_frappe),
			patch.object(accrual, "calculate_accruals") as calculate,
			patch.object(accrual, "create_accrual_journal_entry") as create_je,
		):
			result = accrual.create_employee_accrual_ledger(
				self.make_salary_slip(), "PLAN-TEST"
			)

		self.assertEqual(result, "ACC-EXISTING")
		calculate.assert_not_called()
		create_je.assert_not_called()


if __name__ == "__main__":
	unittest.main()
