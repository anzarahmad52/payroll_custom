import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe

from payroll_custom.payroll import override_payroll_entry


class TestPayrollEntryAccrualGate(unittest.TestCase):
	def setUp(self):
		self.salary_slip = SimpleNamespace(name="SAL-SLIP-1")

	def test_disabled_setting_skips_lookup_and_processing(self):
		exists = MagicMock()
		with patch.object(override_payroll_entry.frappe, "db", SimpleNamespace(exists=exists)), patch.object(
			override_payroll_entry, "process_salary_slip_accrual"
		) as process:
			override_payroll_entry._ensure_salary_slip_accrual(self.salary_slip, False)
		exists.assert_not_called()
		process.assert_not_called()

	def test_enabled_existing_ledger_does_not_reprocess(self):
		with patch.object(
			override_payroll_entry.frappe, "db", SimpleNamespace(exists=MagicMock(return_value=True))
		), patch.object(
			override_payroll_entry, "process_salary_slip_accrual"
		) as process:
			override_payroll_entry._ensure_salary_slip_accrual(self.salary_slip, True)
		process.assert_not_called()

	def test_enabled_missing_ledger_processes_once(self):
		with patch.object(
			override_payroll_entry.frappe,
			"db",
			SimpleNamespace(exists=MagicMock(side_effect=[False, True])),
		), patch.object(override_payroll_entry, "process_salary_slip_accrual") as process:
			override_payroll_entry._ensure_salary_slip_accrual(self.salary_slip, True)
		process.assert_called_once_with(self.salary_slip)

	def test_enabled_processing_without_ledger_fails_closed(self):
		with patch.object(
			override_payroll_entry.frappe,
			"db",
			SimpleNamespace(exists=MagicMock(side_effect=[False, False])),
		), patch.object(override_payroll_entry, "process_salary_slip_accrual"), self.assertRaises(
			frappe.ValidationError
		):
			override_payroll_entry._ensure_salary_slip_accrual(self.salary_slip, True)

	def test_setting_reader_uses_accrual_settings_flag(self):
		get_value = MagicMock(return_value="0")
		with patch.object(
			override_payroll_entry.frappe, "db", SimpleNamespace(get_single_value=get_value)
		):
			self.assertFalse(override_payroll_entry._is_salary_slip_accrual_enabled())
		get_value.assert_called_once_with("Accrual Settings", "create_on_salary_slip_submit")


if __name__ == "__main__":
	unittest.main()
