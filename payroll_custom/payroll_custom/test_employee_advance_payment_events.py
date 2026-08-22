import unittest
from inspect import getsource
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe

from payroll_custom import hooks as payroll_hooks
from payroll_custom.payroll_custom.overrides import payment_entry


def reference(name, doctype="Employee Advance"):
	return SimpleNamespace(reference_doctype=doctype, reference_name=name)


def payment(references=None, company="Company A", party="EMP-1", party_type="Employee"):
	return SimpleNamespace(
		company=company,
		party=party,
		party_type=party_type,
		get=lambda fieldname: list(references or []) if fieldname == "references" else None,
	)


def advance(name="ADV-1", company="Company A", employee="EMP-1", docstatus=1):
	return SimpleNamespace(
		name=name,
		company=company,
		employee=employee,
		docstatus=docstatus,
		set_total_advance_paid=MagicMock(),
	)


class TestEmployeeAdvancePaymentEvents(unittest.TestCase):
	def run_handler(self, doc, advances):
		by_name = {item.name: item for item in advances}
		fake_db = SimpleNamespace(exists=MagicMock(side_effect=lambda dt, name: name in by_name))
		with patch.object(payment_entry.frappe, "db", fake_db), patch.object(
			payment_entry.frappe, "get_doc", side_effect=lambda dt, name: by_name[name]
		):
			payment_entry.reconcile_employee_advances(doc)

	def test_submit_reference_triggers_reconciliation(self):
		item = advance()
		self.run_handler(payment([reference(item.name)]), [item])
		item.set_total_advance_paid.assert_called_once_with()

	def test_no_employee_advance_reference_does_nothing(self):
		exists = MagicMock()
		with patch.object(payment_entry.frappe, "db", SimpleNamespace(exists=exists)):
			payment_entry.reconcile_employee_advances(payment([reference("INV-1", "Sales Invoice")]))
		exists.assert_not_called()

	def test_duplicate_reference_reconciles_once(self):
		item = advance()
		self.run_handler(payment([reference(item.name), reference(item.name)]), [item])
		item.set_total_advance_paid.assert_called_once_with()

	def test_multiple_advances_each_reconcile_once(self):
		first = advance("ADV-1")
		second = advance("ADV-2")
		self.run_handler(payment([reference(second.name), reference(first.name)]), [first, second])
		first.set_total_advance_paid.assert_called_once_with()
		second.set_total_advance_paid.assert_called_once_with()

	def test_wrong_company_or_employee_fails_closed(self):
		with patch.object(payment_entry.frappe, "throw", side_effect=frappe.ValidationError):
			with self.assertRaises(frappe.ValidationError):
				self.run_handler(payment([reference("ADV-1")]), [advance(company="Company B")])
			with self.assertRaises(frappe.ValidationError):
				self.run_handler(payment([reference("ADV-1")]), [advance(employee="EMP-2")])

	def test_draft_or_cancelled_advance_is_ignored(self):
		for docstatus in (0, 2):
			item = advance(docstatus=docstatus)
			self.run_handler(payment([reference(item.name)]), [item])
			item.set_total_advance_paid.assert_not_called()

	def test_submit_and_cancel_hooks_resolve_once(self):
		hooks = payroll_hooks.doc_events["Payment Entry"]
		path = "payroll_custom.payroll_custom.overrides.payment_entry.reconcile_employee_advances"
		self.assertEqual(hooks["on_submit"], path)
		self.assertEqual(hooks["on_cancel"], path)

	def test_repeat_invocation_is_ledger_idempotent(self):
		item = advance()
		doc = payment([reference(item.name)])
		self.run_handler(doc, [item])
		self.run_handler(doc, [item])
		self.assertEqual(item.set_total_advance_paid.call_count, 2)

	def test_handler_never_assigns_business_state(self):
		source = getsource(payment_entry.reconcile_employee_advances)
		for fieldname in ("paid_amount", "claimed_amount", "return_amount", "status", "pending_amount"):
			self.assertNotIn(f"advance.{fieldname} =", source)
		self.assertNotIn(".db_set(", source)
		self.assertNotIn("frappe.db.sql", source)
		self.assertNotIn("frappe.db.set_value", source)

	def test_blank_account_type_is_not_consulted(self):
		item = advance()
		get_value = MagicMock()
		fake_db = SimpleNamespace(
			exists=MagicMock(return_value=True),
			get_value=get_value,
		)
		with patch.object(payment_entry.frappe, "db", fake_db), patch.object(
			payment_entry.frappe, "get_doc", return_value=item
		):
			payment_entry.reconcile_employee_advances(payment([reference(item.name)]))
		get_value.assert_not_called()


if __name__ == "__main__":
	unittest.main()
