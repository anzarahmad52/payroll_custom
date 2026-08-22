import inspect
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from payroll_custom import hooks
from payroll_custom.payroll_custom.utils import accrual


class TestSalarySlipAccrualCancellation(unittest.TestCase):
	def make_doc(self):
		return SimpleNamespace(name="SAL-SLIP-TEST", employee="EMP-TEST")

	def run_handler(self, *, ledger=None, process_log=None):
		doc = self.make_doc()
		ledgers = [ledger.name] if ledger else []
		logs = [process_log.name] if process_log else []

		def get_all(doctype, **kwargs):
			return ledgers if doctype == "Employee Accrual Ledger" else logs

		def exists(doctype, name):
			return bool(
				(ledger and doctype == "Employee Accrual Ledger" and name == ledger.name)
				or (process_log and doctype == "Accrual Process Log" and name == process_log.name)
				or (
					ledger
					and getattr(ledger, "journal_entry", None)
					and doctype == "Journal Entry"
					and name == ledger.journal_entry
				)
			)

		def get_doc(doctype, name):
			if doctype == "Employee Accrual Ledger":
				return ledger
			if doctype == "Accrual Process Log":
				return process_log
			return ledger._journal_entry

		mock_frappe = MagicMock()
		mock_frappe.get_all.side_effect = get_all
		mock_frappe.db.exists.side_effect = exists
		mock_frappe.get_doc.side_effect = get_doc
		with patch.object(accrual, "frappe", mock_frappe):
			accrual.cancel_salary_slip_accrual(doc)
		return doc

	def test_salary_slip_without_accrual_records_needs_no_link_exception(self):
		doc = self.run_handler()
		self.assertFalse(hasattr(doc, "ignore_linked_doctypes"))

	def test_draft_process_log_becomes_terminal_and_is_preserved(self):
		log = SimpleNamespace(name="LOG-1", docstatus=0, status="Success", message="", save=MagicMock())
		doc = self.run_handler(process_log=log)
		self.assertEqual(log.status, "Cancelled")
		self.assertIn("Accrual reversed", log.message)
		log.save.assert_called_once_with(ignore_permissions=True)
		self.assertEqual(doc.ignore_linked_doctypes, ["Accrual Process Log"])

	def test_process_log_is_non_submittable_so_submitted_state_is_impossible(self):
		metadata_path = Path(__file__).parent / "doctype/accrual_process_log/accrual_process_log.json"
		metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
		self.assertFalse(metadata.get("is_submittable", 0))

	def test_draft_je_and_draft_ledger_are_deleted_in_link_safe_order(self):
		calls = []
		je = SimpleNamespace(docstatus=0, delete=MagicMock(side_effect=lambda: calls.append("je")))
		ledger = SimpleNamespace(
			name="LEDGER-1", docstatus=0, journal_entry="JE-1", _journal_entry=je,
			delete=MagicMock(side_effect=lambda: calls.append("ledger")), cancel=MagicMock(),
		)
		self.run_handler(ledger=ledger)
		self.assertEqual(calls, ["ledger", "je"])
		ledger.cancel.assert_not_called()

	def test_submitted_je_is_cancelled_before_submitted_ledger(self):
		calls = []
		je = SimpleNamespace(docstatus=1, cancel=MagicMock(side_effect=lambda: calls.append("je")))
		ledger = SimpleNamespace(
			name="LEDGER-1", docstatus=1, journal_entry="JE-1", _journal_entry=je,
			cancel=MagicMock(side_effect=lambda: calls.append("ledger")), delete=MagicMock(),
		)
		self.run_handler(ledger=ledger)
		self.assertEqual(calls, ["je", "ledger"])
		ledger.delete.assert_not_called()

	def test_cancelled_je_and_ledger_make_repeat_invocation_safe(self):
		je = SimpleNamespace(docstatus=2, cancel=MagicMock(), delete=MagicMock())
		ledger = SimpleNamespace(
			name="LEDGER-1", docstatus=2, journal_entry="JE-1", _journal_entry=je,
			cancel=MagicMock(), delete=MagicMock(),
		)
		self.run_handler(ledger=ledger)
		je.cancel.assert_not_called()
		je.delete.assert_not_called()
		ledger.cancel.assert_not_called()
		ledger.delete.assert_not_called()

	def test_existing_ignore_list_is_preserved_without_duplicates(self):
		log = SimpleNamespace(name="LOG-1", status="Success", message="", save=MagicMock())
		doc = self.make_doc()
		doc.ignore_linked_doctypes = ["Unrelated DocType", "Accrual Process Log"]
		mock_frappe = MagicMock()
		mock_frappe.get_all.side_effect = [[], [log.name]]
		mock_frappe.db.exists.return_value = True
		mock_frappe.get_doc.return_value = log
		with patch.object(accrual, "frappe", mock_frappe):
			accrual.cancel_salary_slip_accrual(doc)
		self.assertEqual(doc.ignore_linked_doctypes, ["Unrelated DocType", "Accrual Process Log"])

	def test_downstream_cancellation_failure_propagates_before_link_exception(self):
		je = SimpleNamespace(docstatus=1, cancel=MagicMock(side_effect=RuntimeError("cancel failed")))
		ledger = SimpleNamespace(name="LEDGER-1", docstatus=1, journal_entry="JE-1", _journal_entry=je)
		with self.assertRaisesRegex(RuntimeError, "cancel failed"):
			self.run_handler(ledger=ledger)

	def test_handler_updates_existing_log_instead_of_creating_or_orphaning_one(self):
		source = inspect.getsource(accrual.cancel_salary_slip_accrual)
		self.assertNotIn("create_accrual_process_log(", source)
		self.assertIn('process_log.status = "Cancelled"', source)

	def test_handler_uses_no_direct_sql_or_global_ignore_links(self):
		source = inspect.getsource(accrual.cancel_salary_slip_accrual)
		self.assertNotIn("frappe.db.sql", source)
		self.assertNotIn("flags.ignore_links", source)
		self.assertIn("ignore_linked_doctypes", source)

	def test_salary_slip_cancel_hook_runs_accrual_cleanup(self):
		cancel_hooks = hooks.doc_events["Salary Slip"]["on_cancel"]
		self.assertIn(
			"payroll_custom.payroll_custom.utils.accrual.cancel_salary_slip_accrual",
			cancel_hooks,
		)


if __name__ == "__main__":
	unittest.main()
