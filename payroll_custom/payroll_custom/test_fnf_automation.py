import unittest
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from payroll_custom.payroll_custom import fnf_automation


class FakeStatement:
	def __init__(self, payables=None, receivables=None, assets=None, docstatus=0):
		self.name = "FNF-1"
		self.employee = "EMP-1"
		self.company = "Company A"
		self.docstatus = docstatus
		self.payables = list(payables or [])
		self.receivables = list(receivables or [])
		self.assets_allocated = list(assets or [])
		self.save = MagicMock()
		self.get_assets_statements = MagicMock()

	def get(self, fieldname):
		return getattr(self, fieldname)

	def append(self, fieldname, values):
		row = SimpleNamespace(**values)
		getattr(self, fieldname).append(row)
		return row

	def remove(self, row):
		for fieldname in ("payables", "receivables"):
			if row in getattr(self, fieldname):
				getattr(self, fieldname).remove(row)
				return


def source(doctype, name, amount, component=None, remark=None):
	return {
		"component": component or doctype,
		"reference_document_type": doctype,
		"reference_document": name,
		"account": "Account A",
		"amount": amount,
		"status": "Settled",
		"paid_via_salary_slip": 0,
		"remark": remark or f"{fnf_automation.AUTO_REMARK} {name}",
	}


class TestFnFAutomation(unittest.TestCase):
	def setUp(self):
		self.translation = patch.object(fnf_automation, "_", side_effect=lambda message: message)
		self.translation.start()

	def tearDown(self):
		self.translation.stop()

	def reconcile(self, existing, desired, fieldname="payables"):
		statement = FakeStatement(**{fieldname: existing})
		fnf_automation._reconcile_table(statement, fieldname, desired)
		return statement

	def test_eosb_payable_created_once(self):
		statement = self.reconcile([], [source("EOSB Calculation", "EOSB-1", 20000)])
		self.assertEqual(len(statement.payables), 1)

	def test_refresh_does_not_duplicate_eosb(self):
		row = SimpleNamespace(**source("EOSB Calculation", "EOSB-1", 20000))
		statement = self.reconcile([row], [source("EOSB Calculation", "EOSB-1", 20000)])
		self.assertEqual(statement.payables, [row])

	def test_eosb_uses_final_amount_not_adjustment(self):
		rows = [SimpleNamespace(name="EOSB-1", final_eos_amount=20000, adjustment_amount=3000)]
		settings = SimpleNamespace(eos_liability_account="EOS Liability")
		with patch.object(fnf_automation.frappe, "get_list", return_value=rows), patch.object(
			fnf_automation.frappe, "get_single", return_value=settings
		):
			result = fnf_automation._get_eosb_source(FakeStatement())
		self.assertEqual(result["amount"], 20000)

	def test_adjustment_never_becomes_payable(self):
		self.test_eosb_uses_final_amount_not_adjustment()

	def advance_result(self, paid, claimed=0, returned=0):
		row = SimpleNamespace(
			name="ADV-1", advance_account="Advance Account", paid_amount=paid,
			claimed_amount=claimed, return_amount=returned,
		)
		with patch.object(fnf_automation.frappe, "get_list", return_value=[row]):
			return fnf_automation._get_advance_sources(FakeStatement())

	def test_unpaid_advance_not_recovered(self):
		self.assertEqual(self.advance_result(0), [])

	def test_paid_advance_recovered(self):
		self.assertEqual(self.advance_result(4500)[0]["amount"], 4500)

	def test_claimed_advance_decreases_recovery(self):
		self.assertEqual(self.advance_result(4500, claimed=1000)[0]["amount"], 3500)

	def test_returned_advance_decreases_recovery(self):
		self.assertEqual(self.advance_result(4500, returned=500)[0]["amount"], 4000)

	def test_fully_settled_advance_disappears(self):
		self.assertEqual(self.advance_result(4500, claimed=3000, returned=1500), [])

	def test_partially_paid_advance_recovers_only_paid_outstanding(self):
		self.assertEqual(self.advance_result(1750)[0]["amount"], 1750)

	def test_fully_claimed_advance_disappears(self):
		self.assertEqual(self.advance_result(4500, claimed=4500), [])

	def test_fully_returned_advance_disappears(self):
		self.assertEqual(self.advance_result(4500, returned=4500), [])

	def test_draft_and_cancelled_advances_are_excluded_by_query(self):
		with patch.object(fnf_automation.frappe, "get_list", return_value=[]) as get_all:
			fnf_automation._get_advance_sources(FakeStatement())
		self.assertEqual(get_all.call_args.kwargs["filters"]["docstatus"], 1)

	def test_multiple_advances_aggregate(self):
		rows = [
			SimpleNamespace(name="A1", advance_account="A", paid_amount=100, claimed_amount=0, return_amount=0),
			SimpleNamespace(name="A2", advance_account="A", paid_amount=200, claimed_amount=50, return_amount=0),
		]
		with patch.object(fnf_automation.frappe, "get_list", return_value=rows):
			result = fnf_automation._get_advance_sources(FakeStatement())
		self.assertEqual(sum(row["amount"] for row in result), 250)

	def test_employee_and_company_isolation_filters(self):
		with patch.object(fnf_automation.frappe, "get_list", return_value=[]) as get_all:
			fnf_automation._get_advance_sources(FakeStatement())
		filters = get_all.call_args.kwargs["filters"]
		self.assertEqual((filters["employee"], filters["company"]), ("EMP-1", "Company A"))

	def test_fnf_employee_filtering_is_server_side(self):
		self.test_employee_and_company_isolation_filters()

	def test_salary_source_is_withheld_only(self):
		with patch.object(fnf_automation.frappe, "get_list", return_value=[]) as get_all:
			fnf_automation._get_salary_sources(FakeStatement())
		self.assertEqual(get_all.call_args.kwargs["filters"]["status"], "Withheld")

	def test_eosb_salary_is_never_used_as_final_salary(self):
		self.assertNotIn("eos_salary", fnf_automation._get_salary_sources.__code__.co_names)

	def test_leave_source_uses_submitted_leave_encashment(self):
		statement = FakeStatement()
		with patch.object(fnf_automation.frappe, "get_list", return_value=[]) as get_all:
			fnf_automation._get_leave_sources(statement)
		filters = get_all.call_args.kwargs["filters"]
		self.assertEqual(filters["docstatus"], 1)
		self.assertEqual((filters["employee"], filters["company"]), ("EMP-1", "Company A"))

	def leave_rows(self, amount=500):
		leave = SimpleNamespace(name="LEAVE-1", encashment_amount=amount, additional_salary=None)
		additional = SimpleNamespace(name="ADD-1", salary_component="Leave Encashment", amount=amount)
		return leave, additional

	def get_leave_sources(self, leaves, additional_salaries, account="Leave Payable"):
		with patch.object(
			fnf_automation.frappe, "get_list", side_effect=[leaves, additional_salaries]
		), patch.object(fnf_automation.frappe, "db", SimpleNamespace(get_value=MagicMock(return_value=account))):
			return fnf_automation._get_leave_sources(FakeStatement())

	def test_no_leave_encashment_creates_no_payable(self):
		with patch.object(fnf_automation.frappe, "get_list", return_value=[]):
			self.assertEqual(fnf_automation._get_leave_sources(FakeStatement()), [])

	def test_one_submitted_leave_uses_exact_encashment_amount(self):
		leave, additional = self.leave_rows()
		result = self.get_leave_sources([leave], [additional])
		self.assertEqual(result[0]["amount"], 500)

	def test_leave_source_reference_is_preserved(self):
		leave, additional = self.leave_rows()
		result = self.get_leave_sources([leave], [additional])
		self.assertEqual(
			(result[0]["reference_document_type"], result[0]["reference_document"]),
			("Leave Encashment", "LEAVE-1"),
		)

	def test_leave_additional_salary_is_employee_company_and_submission_scoped(self):
		leave, additional = self.leave_rows()
		with patch.object(
			fnf_automation.frappe, "get_list", side_effect=[[leave], [additional]]
		) as get_all, patch.object(
			fnf_automation.frappe, "db", SimpleNamespace(get_value=MagicMock(return_value="Account"))
		):
			fnf_automation._get_leave_sources(FakeStatement())
		filters = get_all.call_args_list[1].kwargs["filters"]
		self.assertEqual((filters["employee"], filters["company"], filters["docstatus"]), ("EMP-1", "Company A", 1))
		self.assertEqual((filters["ref_doctype"], filters["ref_docname"]), ("Leave Encashment", "LEAVE-1"))

	def test_draft_and_cancelled_leave_are_excluded_by_query(self):
		with patch.object(fnf_automation.frappe, "get_list", return_value=[]) as get_all:
			fnf_automation._get_leave_sources(FakeStatement())
		self.assertEqual(get_all.call_args.kwargs["filters"]["docstatus"], 1)

	def test_wrong_employee_or_company_leave_is_excluded_by_query(self):
		with patch.object(fnf_automation.frappe, "get_list", return_value=[]) as get_all:
			fnf_automation._get_leave_sources(FakeStatement())
		filters = get_all.call_args.kwargs["filters"]
		self.assertEqual(filters["employee"], "EMP-1")
		self.assertEqual(filters["company"], "Company A")

	def test_leave_amount_mismatch_fails_closed(self):
		leave, additional = self.leave_rows()
		additional.amount = 499
		with patch.object(fnf_automation.frappe, "get_list", side_effect=[[leave], [additional]]), patch.object(
			fnf_automation.frappe, "throw", side_effect=RuntimeError
		):
			with self.assertRaises(RuntimeError):
				fnf_automation._get_leave_sources(FakeStatement())

	def test_leave_requires_exactly_one_submitted_additional_salary(self):
		leave, additional = self.leave_rows()
		with patch.object(fnf_automation.frappe, "get_list", side_effect=[[leave], [additional, additional]]), patch.object(
			fnf_automation.frappe, "throw", side_effect=RuntimeError
		):
			with self.assertRaises(RuntimeError):
				fnf_automation._get_leave_sources(FakeStatement())

	def test_leave_missing_component_account_fails_actionably(self):
		leave, additional = self.leave_rows()
		with patch.object(fnf_automation.frappe, "get_list", side_effect=[[leave], [additional]]), patch.object(
			fnf_automation.frappe, "db", SimpleNamespace(get_value=MagicMock(return_value=None))
		), patch.object(fnf_automation.frappe, "throw", side_effect=RuntimeError):
			with self.assertRaises(RuntimeError):
				fnf_automation._get_leave_sources(FakeStatement())

	def test_repeated_leave_reconciliation_is_idempotent(self):
		row = source("Leave Encashment", "LEAVE-1", 500, component="Leave Encashment")
		statement = self.reconcile([], [row])
		fnf_automation._reconcile_table(statement, "payables", [row])
		self.assertEqual(len(statement.payables), 1)

	def test_stale_automatic_leave_row_is_removed(self):
		row = SimpleNamespace(**source("Leave Encashment", "LEAVE-1", 500))
		statement = self.reconcile([row], [])
		self.assertEqual(statement.payables, [])

	def test_asset_detection_uses_standard_statement_method(self):
		statement = FakeStatement()
		with patch.object(fnf_automation, "collect_sources", return_value=([], [], [])), patch.object(
			fnf_automation, "_validate_scope", return_value=SimpleNamespace()
		), patch.object(fnf_automation, "make_review", return_value={"status": "READY"}):
			fnf_automation.build_or_refresh(statement)
		statement.get_assets_statements.assert_called_once_with()

	def test_no_automatic_asset_valuation(self):
		self.assertNotIn("Asset", fnf_automation.build_or_refresh.__code__.co_names)

	def test_draft_fnf_refresh_saves(self):
		statement = FakeStatement()
		with patch.object(fnf_automation, "collect_sources", return_value=([], [], [])), patch.object(
			fnf_automation, "_validate_scope", return_value=SimpleNamespace()
		), patch.object(fnf_automation, "make_review", return_value={}):
			fnf_automation.build_or_refresh(statement)
		statement.save.assert_called_once_with()

	def test_submitted_fnf_is_protected(self):
		statement = FakeStatement(docstatus=1)
		statement.check_permission = MagicMock()
		with patch.object(fnf_automation, "_require_user"), patch.object(
			fnf_automation.frappe, "get_doc", return_value=statement
		), patch.object(fnf_automation.frappe, "throw", side_effect=RuntimeError):
			with self.assertRaises(RuntimeError):
				fnf_automation._get_statement("FNF-1", write=True)

	def test_duplicate_source_rows_prevented(self):
		row1 = SimpleNamespace(**source("Employee Advance", "ADV-1", 100))
		row2 = SimpleNamespace(**source("Employee Advance", "ADV-1", 100))
		with patch.object(fnf_automation.frappe, "throw", side_effect=RuntimeError):
			with self.assertRaises(RuntimeError):
				self.reconcile([row1, row2], [source("Employee Advance", "ADV-1", 100)], "receivables")

	def test_source_references_preserved(self):
		statement = self.reconcile([], [source("EOSB Calculation", "EOSB-1", 100)])
		self.assertEqual(
			(statement.payables[0].reference_document_type, statement.payables[0].reference_document),
			("EOSB Calculation", "EOSB-1"),
		)

	def test_missing_eosb_account_fails_clearly(self):
		rows = [SimpleNamespace(name="EOSB-1", final_eos_amount=100, adjustment_amount=0)]
		with patch.object(fnf_automation.frappe, "get_list", return_value=rows), patch.object(
			fnf_automation.frappe, "get_single", return_value=SimpleNamespace(eos_liability_account=None)
		), patch.object(fnf_automation.frappe, "throw", side_effect=RuntimeError):
			with self.assertRaises(RuntimeError):
				fnf_automation._get_eosb_source(FakeStatement())

	def test_repeated_reconciliation_is_idempotent(self):
		statement = self.reconcile([], [source("Loan", "LOAN-1", 100)], "receivables")
		fnf_automation._reconcile_table(statement, "receivables", [source("Loan", "LOAN-1", 100)])
		self.assertEqual(len(statement.receivables), 1)

	def test_standard_component_placeholder_is_reused(self):
		placeholder = SimpleNamespace(component="Gratuity", reference_document_type=None, reference_document=None)
		statement = self.reconcile([placeholder], [source("EOSB Calculation", "EOSB-1", 100, component="Gratuity")])
		self.assertEqual(len(statement.payables), 1)
		self.assertEqual(statement.payables[0].reference_document, "EOSB-1")

	def test_read_requires_document_permission(self):
		statement = FakeStatement()
		statement.check_permission = MagicMock()
		with patch.object(fnf_automation, "_require_user"), patch.object(
			fnf_automation.frappe, "get_doc", return_value=statement
		):
			fnf_automation._get_statement("FNF-1", write=False)
		statement.check_permission.assert_called_once_with("read")

	def test_write_requires_document_permission(self):
		statement = FakeStatement()
		statement.check_permission = MagicMock()
		with patch.object(fnf_automation, "_require_user"), patch.object(
			fnf_automation.frappe, "get_doc", return_value=statement
		):
			fnf_automation._get_statement("FNF-1", write=True)
		statement.check_permission.assert_called_once_with("write")

	def test_guest_cannot_review_or_build_settlement(self):
		with patch.object(fnf_automation.frappe, "session", SimpleNamespace(user="Guest")), patch.object(
			fnf_automation.frappe, "throw", side_effect=RuntimeError
		):
			with self.assertRaises(RuntimeError):
				fnf_automation._require_user()

	def test_stale_automatic_advance_row_is_removed(self):
		stale = SimpleNamespace(**source("Employee Advance", "ADV-STALE", 100))
		statement = self.reconcile([stale], [], "receivables")
		self.assertEqual(statement.receivables, [])

	def test_manual_rows_are_preserved(self):
		manual = SimpleNamespace(**source("Expense Claim", "EXP-1", 100, remark="Manual"))
		statement = self.reconcile([manual], [])
		self.assertIn(manual, statement.payables)

	def test_stale_auto_rows_are_removed(self):
		stale = SimpleNamespace(**source("Loan", "LOAN-1", 100))
		statement = self.reconcile([], [])
		statement.receivables = [stale]
		fnf_automation._reconcile_table(statement, "receivables", [])
		self.assertEqual(statement.receivables, [])

	def test_net_settlement_is_reproducible(self):
		statement = FakeStatement(
			payables=[SimpleNamespace(**source("EOSB Calculation", "EOSB-1", 200))],
			receivables=[SimpleNamespace(**source("Employee Advance", "ADV-1", 50))],
		)
		employee = SimpleNamespace(payroll_cost_center="CC-1")
		with patch.object(fnf_automation, "_validate_scope", return_value=employee), patch.object(
			fnf_automation, "collect_sources", return_value=([], [], [])
		), patch.object(fnf_automation.frappe, "get_list", side_effect=[["SEP-1"], []]):
			review = fnf_automation.make_review(statement, employee=employee, leave_sources=[])
		self.assertEqual(review["net_settlement"], 150)


if __name__ == "__main__":
	unittest.main()
