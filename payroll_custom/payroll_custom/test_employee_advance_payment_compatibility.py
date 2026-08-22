import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from erpnext.accounts import utils as accounts_utils
from erpnext.accounts.doctype.advance_payment_ledger_entry import advance_payment_ledger_entry

from payroll_custom import hooks as payroll_hooks


class TestEmployeeAdvancePaymentCompatibility(unittest.TestCase):
	def test_employee_advance_is_registered_for_unified_erpnext_hook(self):
		self.assertEqual(payroll_hooks.advance_payment_doctypes, ["Employee Advance"])

	def test_standard_outstanding_callback_is_invoked_once(self):
		advance = MagicMock()
		with patch.object(
			accounts_utils, "get_advance_payment_doctypes", return_value=["Sales Order", "Purchase Order", "Employee Advance"]
		), patch.object(accounts_utils.frappe, "get_lazy_doc", return_value=advance) as get_doc:
			accounts_utils.update_voucher_outstanding(
				"Employee Advance", "HR-EAD-TEST-0001", None, "Employee", "EMP-TEST-0001"
			)

		get_doc.assert_called_once_with("Employee Advance", "HR-EAD-TEST-0001")
		advance.set_total_advance_paid.assert_called_once_with()

	def test_standard_advance_ledger_event_dispatches_reconciliation_once(self):
		ledger_entry = SimpleNamespace(
			against_voucher_type="Employee Advance",
			against_voucher_no="HR-EAD-TEST-0001",
			flags=SimpleNamespace(update_outstanding="Yes"),
		)
		with patch.object(
			advance_payment_ledger_entry,
			"get_advance_payment_doctypes",
			return_value=["Sales Order", "Purchase Order", "Employee Advance"],
		), patch.object(
			advance_payment_ledger_entry.frappe, "flags", SimpleNamespace(is_reverse_depr_entry=False)
		), patch.object(advance_payment_ledger_entry, "update_voucher_outstanding") as reconcile:
			advance_payment_ledger_entry.AdvancePaymentLedgerEntry.on_update(ledger_entry)

		reconcile.assert_called_once_with("Employee Advance", "HR-EAD-TEST-0001", None, None, None)

	def test_standard_callback_drives_unpaid_to_paid_lifecycle(self):
		advance = SimpleNamespace(paid_amount=0, status="Unpaid")

		def reconcile_from_standard_ledgers():
			advance.paid_amount = 1000
			advance.status = "Paid"

		advance.set_total_advance_paid = MagicMock(side_effect=reconcile_from_standard_ledgers)
		with patch.object(
			accounts_utils, "get_advance_payment_doctypes", return_value=["Sales Order", "Purchase Order", "Employee Advance"]
		), patch.object(accounts_utils.frappe, "get_lazy_doc", return_value=advance):
			accounts_utils.update_voucher_outstanding(
				"Employee Advance", "HR-EAD-TEST-0001", None, "Employee", "EMP-TEST-0001"
			)

		self.assertEqual(advance.paid_amount, 1000)
		self.assertEqual(advance.status, "Paid")
		advance.set_total_advance_paid.assert_called_once_with()

	def test_existing_erpnext_advance_doctypes_are_unchanged(self):
		existing = ["Sales Order", "Purchase Order"]
		resolved = existing + payroll_hooks.advance_payment_doctypes
		self.assertEqual(resolved[:2], existing)
		self.assertEqual(resolved.count("Employee Advance"), 1)

	def test_payment_entry_controller_is_not_overridden(self):
		overrides = getattr(payroll_hooks, "override_doctype_class", {})
		self.assertNotIn("Payment Entry", overrides)

	def test_legacy_hrms_hook_does_not_need_runtime_state_patch(self):
		self.assertFalse(hasattr(payroll_hooks, "doc_events") and "Employee Advance" in payroll_hooks.doc_events)


if __name__ == "__main__":
	unittest.main()
