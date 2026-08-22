import inspect
import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from payroll_custom import hooks
from payroll_custom.payroll_custom.utils import accrual, accrual_reporting
from hrms.payroll.doctype.payroll_entry import payroll_entry as hrms_payroll_entry


class TestSalarySlipAccrualCancellation(unittest.TestCase):
	def make_doc(self):
		return SimpleNamespace(name="SAL-SLIP-TEST", employee="EMP-TEST")

	def run_handler(self, *, ledger=None, process_log=None):
		doc = self.make_doc()
		ledgers = [ledger.name] if ledger else []
		process_logs = process_log if isinstance(process_log, list) else ([process_log] if process_log else [])
		logs = [item.name for item in process_logs]

		def get_all(doctype, **kwargs):
			return ledgers if doctype == "Employee Accrual Ledger" else logs

		def exists(doctype, name):
			return bool(
				(ledger and doctype == "Employee Accrual Ledger" and name == ledger.name)
				or (doctype == "Accrual Process Log" and name in logs)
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
				return next(item for item in process_logs if item.name == name)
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
		log = SimpleNamespace(
			name="LOG-1", docstatus=0, salary_slip="SAL-SLIP-TEST",
			salary_slip_reference="", status="Success", message="", save=MagicMock(),
		)
		doc = self.run_handler(process_log=log)
		self.assertEqual(log.status, "Cancelled")
		self.assertIn("Accrual reversed", log.message)
		self.assertIsNone(log.salary_slip)
		self.assertEqual(log.salary_slip_reference, "SAL-SLIP-TEST")
		log.save.assert_called_once_with(ignore_permissions=True)
		self.assertFalse(hasattr(doc, "ignore_linked_doctypes"))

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
			name="LEDGER-1", docstatus=1, salary_slip="SAL-SLIP-TEST",
			salary_slip_reference="", payroll_entry="PAYROLL-TEST",
			payroll_entry_reference="", journal_entry="JE-1", _journal_entry=je,
			save=MagicMock(side_effect=lambda **kwargs: calls.append("ledger_save")),
			cancel=MagicMock(side_effect=lambda: calls.append("ledger")), delete=MagicMock(),
		)
		self.run_handler(ledger=ledger)
		self.assertEqual(calls, ["je", "ledger_save", "ledger"])
		self.assertIsNone(ledger.salary_slip)
		self.assertEqual(ledger.salary_slip_reference, "SAL-SLIP-TEST")
		self.assertIsNone(ledger.payroll_entry)
		self.assertEqual(ledger.payroll_entry_reference, "PAYROLL-TEST")
		ledger.save.assert_called_once_with(ignore_permissions=True)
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

	def test_multiple_process_logs_are_retained_and_unlinked(self):
		logs = [
			SimpleNamespace(
				name=f"LOG-{index}", salary_slip="SAL-SLIP-TEST", salary_slip_reference="",
				status="Success", message="", save=MagicMock(),
			)
			for index in (1, 2)
		]
		self.run_handler(process_log=logs)
		for log in logs:
			self.assertEqual(log.status, "Cancelled")
			self.assertEqual(log.salary_slip_reference, "SAL-SLIP-TEST")
			self.assertIsNone(log.salary_slip)
			log.save.assert_called_once_with(ignore_permissions=True)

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
		self.assertNotIn("ignore_linked_doctypes", source)

	def test_process_log_metadata_preserves_source_without_blocking_link(self):
		metadata_path = Path(__file__).parent / "doctype/accrual_process_log/accrual_process_log.json"
		metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
		fields = {field["fieldname"]: field for field in metadata["fields"]}
		self.assertEqual(fields["salary_slip"]["fieldtype"], "Link")
		self.assertFalse(fields["salary_slip"].get("reqd", 0))
		self.assertEqual(fields["salary_slip_reference"]["fieldtype"], "Data")
		self.assertTrue(fields["salary_slip_reference"]["read_only"])
		ledger_path = Path(__file__).parent / "doctype/employee_accrual_ledger/employee_accrual_ledger.json"
		ledger_metadata = json.loads(ledger_path.read_text(encoding="utf-8"))
		ledger_fields = {field["fieldname"]: field for field in ledger_metadata["fields"]}
		for fieldname in ("salary_slip", "salary_slip_reference", "payroll_entry", "payroll_entry_reference"):
			self.assertTrue(ledger_fields[fieldname]["allow_on_submit"])

	def test_new_process_log_records_link_and_immutable_reference(self):
		log = SimpleNamespace(insert=MagicMock(), name="LOG-NEW")
		mock_frappe = MagicMock()
		mock_frappe.new_doc.return_value = log
		mock_frappe.utils.now.return_value = "2026-01-31 12:00:00"
		with patch.object(accrual, "frappe", mock_frappe):
			name = accrual.create_accrual_process_log(
				salary_slip="SAL-SLIP-TEST", employee="EMP-TEST"
			)

		self.assertEqual(name, "LOG-NEW")
		self.assertEqual(log.salary_slip, "SAL-SLIP-TEST")
		self.assertEqual(log.salary_slip_reference, "SAL-SLIP-TEST")
		log.insert.assert_called_once_with(ignore_permissions=True)

	def test_reporting_resolves_preserved_source_and_excludes_cancelled_ledgers(self):
		failed_source = inspect.getsource(accrual_reporting._failed_process_logs)
		self.assertIn("COALESCE(NULLIF(salary_slip, ''), salary_slip_reference)", failed_source)
		with patch.object(accrual_reporting, "get_reporting_permission_conditions", return_value=[]):
			conditions, _ = accrual_reporting.build_detail_conditions({})
		self.assertIn("ledger.docstatus < 2", conditions)

	def test_standard_payroll_entry_cancel_then_delete_has_no_custom_backlinks(self):
		je = SimpleNamespace(docstatus=1, cancel=MagicMock())
		ledger = SimpleNamespace(
			name="LEDGER-1", docstatus=1, salary_slip="SAL-SLIP-TEST",
			salary_slip_reference="", payroll_entry="PAYROLL-TEST",
			payroll_entry_reference="", journal_entry="JE-1", _journal_entry=je,
			save=MagicMock(), cancel=MagicMock(), delete=MagicMock(),
		)
		log = SimpleNamespace(
			name="LOG-1", salary_slip="SAL-SLIP-TEST", salary_slip_reference="",
			status="Success", message="", save=MagicMock(),
		)
		salary_slip = SimpleNamespace(
			name="SAL-SLIP-TEST",
			cancel=lambda: self.run_handler(ledger=ledger, process_log=log),
		)
		payroll_entry = SimpleNamespace(
			get_linked_salary_slips=lambda: [SimpleNamespace(name="SAL-SLIP-TEST", docstatus=1)]
		)

		def delete_doc(doctype, name):
			self.assertEqual((doctype, name), ("Salary Slip", "SAL-SLIP-TEST"))
			self.assertIsNone(ledger.salary_slip)
			self.assertIsNone(ledger.payroll_entry)
			self.assertIsNone(log.salary_slip)

		with patch.object(hrms_payroll_entry.frappe, "get_doc", return_value=salary_slip), patch.object(
			hrms_payroll_entry.frappe, "delete_doc", side_effect=delete_doc
		) as delete_mock:
			hrms_payroll_entry.PayrollEntry.delete_linked_salary_slips(payroll_entry)

		delete_mock.assert_called_once_with("Salary Slip", "SAL-SLIP-TEST")
		self.assertEqual(log.salary_slip_reference, "SAL-SLIP-TEST")
		self.assertEqual(ledger.salary_slip_reference, "SAL-SLIP-TEST")
		self.assertEqual(ledger.payroll_entry_reference, "PAYROLL-TEST")

	def test_salary_slip_cancel_hook_runs_accrual_cleanup(self):
		cancel_hooks = hooks.doc_events["Salary Slip"]["on_cancel"]
		self.assertIn(
			"payroll_custom.payroll_custom.utils.accrual.cancel_salary_slip_accrual",
			cancel_hooks,
		)


if __name__ == "__main__":
	unittest.main()
