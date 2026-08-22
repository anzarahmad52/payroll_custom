import unittest
from inspect import getsource
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe
from erpnext.accounts import utils as accounts_utils
from erpnext.accounts.doctype.advance_payment_ledger_entry import advance_payment_ledger_entry
from hrms.hr.doctype.employee_advance.employee_advance import EmployeeAdvance

from payroll_custom import hooks as payroll_hooks
from payroll_custom.payroll_custom.overrides.employee_advance import (
	CompatibleEmployeeAdvance,
	_ledger_totals,
)


def ledger(name="GLE-1", **values):
	data = {
		"name": name,
		"company": "Company A",
		"party_type": "Employee",
		"party": "EMP-1",
		"docstatus": 1,
		"is_cancelled": 0,
		"voucher_type": "Payment Entry",
		"against_voucher_type": None,
		"against_voucher": None,
		"advance_voucher_type": None,
		"advance_voucher_no": None,
		"debit": 0,
		"credit": 0,
	}
	data.update(values)
	return frappe._dict(data)


class TestEmployeeAdvancePaymentCompatibility(unittest.TestCase):
	def make_advance(self, claimed=0, returned=0):
		advance = SimpleNamespace(
			name="ADV-1", employee="EMP-1", company="Company A", exchange_rate=1,
			docstatus=1, advance_amount=1000, paid_amount=0, claimed_amount=claimed, return_amount=returned,
			precision=lambda field: 2, publish_update=lambda: None, notify_update=lambda: None,
		)
		advance.db_set = lambda field, value: setattr(advance, field, value)
		advance.set_status = lambda update=False: EmployeeAdvance.set_status(advance, update=update)
		return advance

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

	def test_unified_and_legacy_ledgers_are_supported(self):
		unified = ledger(debit=600, advance_voucher_type="Employee Advance", advance_voucher_no="ADV-1")
		legacy = ledger("GLE-2", debit=400, against_voucher_type="Employee Advance", against_voucher="ADV-1")
		self.assertEqual(_ledger_totals([unified, legacy], "ADV-1", "EMP-1", "Company A"), (1000, 0))

	def test_same_ledger_matching_both_representations_is_not_double_counted(self):
		row = ledger(
			debit=1000,
			against_voucher_type="Employee Advance",
			against_voucher="ADV-1",
			advance_voucher_type="Employee Advance",
			advance_voucher_no="ADV-1",
		)
		self.assertEqual(_ledger_totals([row, row], "ADV-1", "EMP-1", "Company A"), (1000, 0))

	def test_cancelled_wrong_advance_employee_and_company_are_ignored(self):
		rows = [
			ledger("CANCELLED", debit=100, is_cancelled=1, advance_voucher_type="Employee Advance", advance_voucher_no="ADV-1"),
			ledger("WRONG-ADV", debit=100, advance_voucher_type="Employee Advance", advance_voucher_no="ADV-2"),
			ledger("WRONG-EMP", debit=100, party="EMP-2", advance_voucher_type="Employee Advance", advance_voucher_no="ADV-1"),
			ledger("WRONG-CO", debit=100, company="Company B", advance_voucher_type="Employee Advance", advance_voucher_no="ADV-1"),
		]
		self.assertEqual(_ledger_totals(rows, "ADV-1", "EMP-1", "Company A"), (0, 0))

	def test_partial_and_full_payment_totals(self):
		partial = ledger(debit=400, advance_voucher_type="Employee Advance", advance_voucher_no="ADV-1")
		full = ledger("GLE-2", debit=600, advance_voucher_type="Employee Advance", advance_voucher_no="ADV-1")
		self.assertEqual(_ledger_totals([partial], "ADV-1", "EMP-1", "Company A")[0], 400)
		self.assertEqual(_ledger_totals([partial, full], "ADV-1", "EMP-1", "Company A")[0], 1000)

	def test_controller_derives_partial_and_full_status_from_ledgers(self):
		advance = self.make_advance()
		controller_frappe = CompatibleEmployeeAdvance.set_total_advance_paid.__globals__["frappe"]
		controller_globals = CompatibleEmployeeAdvance.set_total_advance_paid.__globals__
		status_globals = EmployeeAdvance.set_status.__globals__
		test_flt = lambda value, precision=None: round(float(value or 0), precision) if precision is not None else float(value or 0)
		partial = ledger(debit=400, advance_voucher_type="Employee Advance", advance_voucher_no="ADV-1")
		with patch.object(controller_frappe, "get_all", return_value=[partial]), patch.dict(
			controller_globals, {"flt": test_flt}
		), patch.dict(status_globals, {"flt": test_flt}):
			CompatibleEmployeeAdvance.set_total_advance_paid(advance)
		self.assertEqual((advance.paid_amount, advance.status), (400, "Unpaid"))

		full = ledger("GLE-2", debit=600, against_voucher_type="Employee Advance", against_voucher="ADV-1")
		with patch.object(controller_frappe, "get_all", return_value=[partial, full]), patch.dict(
			controller_globals, {"flt": test_flt}
		), patch.dict(status_globals, {"flt": test_flt}):
			CompatibleEmployeeAdvance.set_total_advance_paid(advance)
		self.assertEqual((advance.paid_amount, advance.status), (1000, "Paid"))

	def test_controller_preserves_return_amount_from_ledgers(self):
		advance = self.make_advance()
		advance.paid_amount = 1000
		controller_frappe = CompatibleEmployeeAdvance.set_total_advance_paid.__globals__["frappe"]
		controller_globals = CompatibleEmployeeAdvance.set_total_advance_paid.__globals__
		status_globals = EmployeeAdvance.set_status.__globals__
		test_flt = lambda value, precision=None: round(float(value or 0), precision) if precision is not None else float(value or 0)
		payment = ledger(debit=1000, advance_voucher_type="Employee Advance", advance_voucher_no="ADV-1")
		returned = ledger(
			"GLE-2", credit=250, against_voucher_type="Employee Advance", against_voucher="ADV-1"
		)
		with patch.object(controller_frappe, "get_all", return_value=[payment, returned]), patch.dict(
			controller_globals, {"flt": test_flt}
		), patch.dict(status_globals, {"flt": test_flt}):
			CompatibleEmployeeAdvance.set_total_advance_paid(advance)
		self.assertEqual((advance.paid_amount, advance.return_amount, advance.status), (1000, 250, "Paid"))

	def test_return_and_claimed_status_behavior_remains_standard(self):
		advance = SimpleNamespace(
			docstatus=1, advance_amount=1000, paid_amount=1000, claimed_amount=1000, return_amount=0,
			precision=lambda field: 2, db_set=lambda field, value: setattr(advance, field, value),
			publish_update=lambda: None, notify_update=lambda: None,
		)
		EmployeeAdvance.set_status(advance, update=True)
		self.assertEqual(advance.status, "Claimed")
		advance.claimed_amount = 0
		advance.return_amount = 1000
		EmployeeAdvance.set_status(advance, update=True)
		self.assertEqual(advance.status, "Returned")

	def test_compatibility_controller_inherits_hrms_and_overrides_only_reconciliation(self):
		self.assertTrue(issubclass(CompatibleEmployeeAdvance, EmployeeAdvance))
		self.assertEqual(
			set(CompatibleEmployeeAdvance.__dict__) - {"__module__", "__doc__"}, {"set_total_advance_paid"}
		)
		source = getsource(CompatibleEmployeeAdvance.set_total_advance_paid)
		self.assertNotIn("frappe.db.sql", source)
		self.assertNotIn("frappe.db.set_value", source)


if __name__ == "__main__":
	unittest.main()
