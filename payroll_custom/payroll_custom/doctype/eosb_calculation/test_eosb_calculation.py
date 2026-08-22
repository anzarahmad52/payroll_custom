# Copyright (c) 2026, Payroll Custom and Contributors
# See license.txt

import json
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import hrms

from payroll_custom.payroll_custom.doctype.eosb_calculation import eosb_calculation
from payroll_custom.payroll_custom.doctype.eosb_salary_component import eosb_salary_component
from payroll_custom.payroll_custom.doctype.eosb_settings import eosb_settings


class FakeFullAndFinal:
	def __init__(self, payables=None, receivables=None, docstatus=0, employee="EMP-1", company="Company A"):
		self.name = "FNF-1"
		self.employee = employee
		self.company = company
		self.docstatus = docstatus
		self.payables = list(payables or [])
		self.receivables = list(receivables or [])
		self.save = MagicMock()

	def append(self, fieldname, values):
		if fieldname not in {"payables", "receivables"}:
			raise AssertionError(f"Unexpected child table: {fieldname}")
		row = SimpleNamespace(**values)
		getattr(self, fieldname).append(row)
		return row

	def remove(self, row):
		if row in self.payables:
			self.payables.remove(row)
		else:
			self.receivables.remove(row)


class FakeJournalEntry:
	def __init__(self, name="JV-TRUE-UP-1"):
		self.name = name
		self.accounts = []
		self.insert = MagicMock()
		self.submit = MagicMock()

	def append(self, fieldname, values):
		if fieldname != "accounts":
			raise AssertionError(f"Unexpected child table: {fieldname}")
		self.accounts.append(SimpleNamespace(**values))


class TestEOSBCalculation(unittest.TestCase):
	def call_unwrapped(self, function, *args, **kwargs):
		while hasattr(function, "__wrapped__"):
			function = function.__wrapped__
		return function(*args, **kwargs)

	def make_sync_doc(self, statement, state="Approved", final_eos_amount=12000):
		doc = SimpleNamespace(
			name="EOSB-1",
			doctype="EOSB Calculation",
			employee="EMP-1",
			company="Company A",
			workflow_status=state,
			final_eos_amount=final_eos_amount,
			flags=SimpleNamespace(),
			is_new=lambda: False,
			save=MagicMock(),
		)
		doc.get_linked_full_and_final = lambda **_kwargs: statement
		doc.validate_eosb_account = MagicMock()
		doc.synchronize_employee_advance_receivables = MagicMock()
		doc.get_eosb_payable_rows = lambda source: eosb_calculation.EOSBCalculation.get_eosb_payable_rows(
			doc, source
		)
		return doc

	def resolve_accrued_with_sources(self, ledgers, salary_slips=None, details=None):
		salary_slips = salary_slips or {}
		details = details or []

		def get_all(doctype, **kwargs):
			if doctype == "Employee Accrual Ledger":
				return ledgers
			if doctype == "Employee Accrual Ledger Detail":
				filters = kwargs["filters"]
				return [
					row
					for row in details
					if row.get("parent") == filters["parent"] and row.get("accrual_type") == "EOS"
				]
			raise AssertionError(f"Unexpected DocType: {doctype}")

		def get_doc(doctype, name):
			self.assertEqual(doctype, "Salary Slip")
			if name not in salary_slips:
				raise eosb_calculation.frappe.DoesNotExistError
			return salary_slips[name]

		doc = SimpleNamespace(
			employee="EMP-1",
			company="Company A",
			date_of_joining="2024-01-01",
			relieving_date="2024-12-31",
		)
		with patch.object(eosb_calculation.frappe, "get_all", side_effect=get_all), patch.object(
			eosb_calculation.frappe, "get_doc", side_effect=get_doc
		):
			return eosb_calculation.EOSBCalculation.resolve_accrued_eos_balance(doc)

	def test_validate_runs_hardening_checks_and_calculation_in_order(self):
		calls = []
		doc = SimpleNamespace(
			validate_lifecycle=lambda: None,
			validate_required_inputs=lambda: calls.append("required_inputs"),
			validate_termination_consistency=lambda: calls.append("termination_consistency"),
			validate_employee_reference=lambda: calls.append("employee_reference"),
			validate_date_order=lambda: calls.append("date_order"),
			calculate_service_period=lambda: calls.append("service"),
			fetch_last_salary_slip=lambda: calls.append("salary_slip"),
			validate_salary_slip=lambda: calls.append("salary_slip_readiness"),
			validate_eosb_configuration=lambda: calls.append("configuration_readiness"),
			validate_employee_separation=lambda: calls.append("employee_separation"),
			validate_unique_active_calculation=lambda: calls.append("unique_calculation"),
			calculate_eosb=lambda: calls.append("eosb"),
		)
		eosb_calculation.EOSBCalculation.validate(doc)
		self.assertEqual(
			calls,
			[
				"required_inputs",
				"termination_consistency",
				"employee_reference",
				"date_order",
				"service",
				"salary_slip",
				"salary_slip_readiness",
				"configuration_readiness",
				"employee_separation",
				"unique_calculation",
				"eosb",
			],
		)

	def test_gross_eos_service_boundaries(self):
		cases = (
			(1.999, 999.5),
			(2, 1000.0),
			(3, 1500.0),
			(5, 2500.0),
			(7, 4500.0),
			(10, 7500.0),
			(12, 9500.0),
		)
		for years, expected in cases:
			with self.subTest(years=years):
				self.assertEqual(
					eosb_calculation.EOSBCalculation.calculate_gross_eos(None, 1000, years),
					expected,
				)

	def test_gross_eos_rounds_current_float_result_to_two_decimals(self):
		self.assertEqual(
			eosb_calculation.EOSBCalculation.calculate_gross_eos(None, 1250.01, 3.333),
			2083.14,
		)

	def test_resignation_entitlement_boundaries(self):
		cases = ((1.999, 0), (2, 33.33), (3, 33.33), (5, 66.67), (7, 66.67), (10, 100), (12, 100))
		for years, expected in cases:
			doc = SimpleNamespace(service_years=years, reason_for_termination="Resignation")
			with self.subTest(years=years):
				self.assertEqual(eosb_calculation.EOSBCalculation.get_entitlement_percentage(doc), expected)
				self.assertEqual(doc.labor_law_article, "Article 85")

	def test_all_configured_termination_reasons(self):
		cases = {
			"Article 80 Termination": (0, "Article 80"),
			"Article 81 Resignation": (100, "Article 81"),
			"End of Fixed Term Contract": (100, "Full EOS Entitlement"),
			"Employer Termination": (100, "Full EOS Entitlement"),
			"Retirement": (100, "Full EOS Entitlement"),
			"Death": (100, "Full EOS Entitlement"),
			"Force Majeure": (100, "Full EOS Entitlement"),
			"Business Closure": (100, "Full EOS Entitlement"),
			"Mutual Agreement": (100, "Full EOS Entitlement"),
		}
		for reason, (expected, article) in cases.items():
			doc = SimpleNamespace(service_years=1, reason_for_termination=reason)
			with self.subTest(reason=reason):
				self.assertEqual(eosb_calculation.EOSBCalculation.get_entitlement_percentage(doc), expected)
				self.assertEqual(doc.labor_law_article, article)

	def test_unknown_malformed_or_unsupported_reasons_fail_closed(self):
		for reason in ("Unexpected Reason", " Unsupported ", "   ", None, 80, object(), "Probation"):
			doc = SimpleNamespace(service_years=1, reason_for_termination=reason)
			with self.subTest(reason=reason), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.get_entitlement_percentage(doc)

			self.assertIn("unsupported or invalid", throw.call_args.args[0])
			self.assertFalse(hasattr(doc, "labor_law_article"))

	def test_termination_type_rejects_only_unambiguous_contradictions(self):
		compatible = (
			("Resignation", "Resignation"),
			("Resignation", "Article 81 Resignation"),
			("Termination", "Article 80 Termination"),
			("Termination", "Employer Termination"),
			("End Contract", "End of Fixed Term Contract"),
		)
		for termination_type, reason in compatible:
			doc = SimpleNamespace(termination_type=termination_type, reason_for_termination=reason)
			with self.subTest(termination_type=termination_type, reason=reason):
				self.assertIsNone(eosb_calculation.EOSBCalculation.validate_termination_consistency(doc))

		for termination_type, reason in (
			("Resignation", "Employer Termination"),
			("Termination", "Resignation"),
			("End Contract", "Article 80 Termination"),
		):
			doc = SimpleNamespace(termination_type=termination_type, reason_for_termination=reason)
			with self.subTest(termination_type=termination_type, reason=reason), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.validate_termination_consistency(doc)

			self.assertIn("incompatible", throw.call_args.args[0])

	def test_ambiguous_reason_categories_do_not_invent_termination_type_mapping(self):
		for reason in ("Retirement", "Death", "Force Majeure", "Business Closure", "Mutual Agreement"):
			doc = SimpleNamespace(termination_type="Termination", reason_for_termination=reason)
			with self.subTest(reason=reason):
				self.assertIsNone(eosb_calculation.EOSBCalculation.validate_termination_consistency(doc))

	def test_unsupported_reason_stops_calculation_before_result_mutation(self):
		doc = SimpleNamespace(
			employee="EMP-1",
			last_salary_slip="SAL-SLIP-1",
			reason_for_termination="Probation",
			eos_salary="unchanged",
			gross_eos_amount="unchanged",
			final_eos_amount="unchanged",
			get_eos_salary=MagicMock(),
		)
		with patch.object(
			eosb_calculation, "_", side_effect=lambda message: message
		), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError):
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.calculate_eosb(doc)

		self.assertEqual(doc.eos_salary, "unchanged")
		self.assertEqual(doc.gross_eos_amount, "unchanged")
		self.assertEqual(doc.final_eos_amount, "unchanged")
		doc.get_eos_salary.assert_not_called()

	def test_contractual_wage_uses_effective_assignment_and_records_traceability(self):
		assignment = SimpleNamespace(name="SSA-1")
		structure = SimpleNamespace(name="STRUCT-1")
		doc = SimpleNamespace(
			employee="EMP-1",
			company="Company A",
			relieving_date="2026-08-21",
			_configured_eosb_salary_components=["Basic", "Housing"],
		)
		with patch.object(
			eosb_calculation, "_get_effective_salary_structure_assignment", return_value=assignment
		) as resolve, patch.object(
			eosb_calculation,
			"_evaluate_contractual_salary_components",
			return_value=(structure, {"Basic": 4000, "Housing": 2000}, 6000),
		) as evaluate:
			self.assertEqual(eosb_calculation.EOSBCalculation.get_eos_salary(doc), 6000)

		resolve.assert_called_once_with("EMP-1", "Company A", eosb_calculation.getdate("2026-08-21"))
		evaluate.assert_called_once()
		self.assertEqual(doc.salary_structure_assignment, "SSA-1")
		self.assertEqual(doc.salary_structure, "STRUCT-1")
		details = json.loads(doc.salary_basis_details)
		self.assertEqual(details["total"], 6000)
		self.assertEqual([row["salary_component"] for row in details["components"]], ["Basic", "Housing"])

	def test_partial_final_salary_slip_is_not_read_for_contractual_wage(self):
		doc = SimpleNamespace(
			employee="EMP-1",
			company="Company A",
			relieving_date="2026-08-21",
			last_salary_slip="PARTIAL-SLIP",
			_configured_eosb_salary_components=["Basic"],
		)
		assignment = SimpleNamespace(name="SSA-1")
		structure = SimpleNamespace(name="STRUCT-1")
		with patch.object(
			eosb_calculation, "_get_effective_salary_structure_assignment", return_value=assignment
		), patch.object(
			eosb_calculation,
			"_evaluate_contractual_salary_components",
			return_value=(structure, {"Basic": 6000}, 6000),
		), patch.object(eosb_calculation.frappe, "get_doc") as get_doc:
			self.assertEqual(eosb_calculation.EOSBCalculation.get_eos_salary(doc), 6000)
		get_doc.assert_not_called()

	def test_missing_effective_assignment_fails_closed(self):
		with patch.object(eosb_calculation.frappe, "get_all", return_value=[]), patch.object(
			eosb_calculation, "_", side_effect=lambda message: message
		), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError) as throw:
			with self.assertRaises(RuntimeError):
				eosb_calculation._get_effective_salary_structure_assignment(
					"EMP-1", "Company A", "2026-08-21"
				)
		self.assertIn("No submitted Salary Structure Assignment", throw.call_args.args[0])

	def test_effective_assignment_selection_uses_latest_applicable_date(self):
		rows = [
			SimpleNamespace(name="SSA-NEW", from_date="2026-01-01"),
			SimpleNamespace(name="SSA-OLD", from_date="2024-01-01"),
		]
		assignment = SimpleNamespace(name="SSA-NEW", employee="EMP-1", company="Company A")
		with patch.object(eosb_calculation.frappe, "get_all", return_value=rows) as get_all, patch.object(
			eosb_calculation.frappe, "get_doc", return_value=assignment
		):
			self.assertIs(
				eosb_calculation._get_effective_salary_structure_assignment(
					"EMP-1", "Company A", "2026-08-21"
				),
				assignment,
			)
		self.assertEqual(get_all.call_args.kwargs["filters"]["from_date"], ("<=", "2026-08-21"))

	def test_same_date_assignments_fail_as_ambiguous(self):
		rows = [
			SimpleNamespace(name="SSA-1", from_date="2026-01-01"),
			SimpleNamespace(name="SSA-2", from_date="2026-01-01"),
		]
		with patch.object(eosb_calculation.frappe, "get_all", return_value=rows), patch.object(
			eosb_calculation, "_", side_effect=lambda message: message
		), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError):
			with self.assertRaises(RuntimeError):
				eosb_calculation._get_effective_salary_structure_assignment(
					"EMP-1", "Company A", "2026-08-21"
				)

	def test_structure_component_drift_fails_closed(self):
		structure = SimpleNamespace(
			name="STRUCT-1",
			docstatus=1,
			is_active="Yes",
			company="Company A",
			payroll_frequency="Monthly",
			earnings=[SimpleNamespace(salary_component="Different")],
		)
		assignment = SimpleNamespace(salary_structure="STRUCT-1")
		with patch.object(eosb_calculation.frappe, "get_doc", return_value=structure), patch.object(
			eosb_calculation, "_", side_effect=lambda message: message
		), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError) as throw:
			with self.assertRaises(RuntimeError):
				eosb_calculation._evaluate_contractual_salary_components(
					"EMP-1", "Company A", "2026-08-21", assignment, ["Basic"]
				)
		self.assertIn("cannot resolve configured EOSB Salary Components", throw.call_args.args[0])

	def test_standard_formula_evaluation_uses_unprorated_default_amount(self):
		structure = SimpleNamespace(
			name="STRUCT-1",
			docstatus=1,
			is_active="Yes",
			company="Company A",
			payroll_frequency="Monthly",
			earnings=[SimpleNamespace(salary_component="Basic")],
		)
		assignment = SimpleNamespace(
			name="SSA-1", currency="SAR", salary_structure="STRUCT-1", as_dict=lambda: {"name": "SSA-1", "base": 6000}
		)
		preview = SimpleNamespace(earnings=[])
		def evaluate(_component_type):
			preview.earnings = [SimpleNamespace(salary_component="Basic", amount=4064.52, default_amount=6000)]
		preview.add_structure_components = evaluate
		with patch.object(eosb_calculation.frappe, "get_doc", return_value=structure), patch.object(
			eosb_calculation.frappe, "new_doc", return_value=preview
		), patch.object(eosb_calculation.frappe, "_dict", side_effect=lambda value: value), patch.object(
			eosb_calculation.frappe, "get_cached_value", return_value="SAR"
		):
			resolved_structure, amounts, total = eosb_calculation._evaluate_contractual_salary_components(
				"EMP-1", "Company A", "2026-08-21", assignment, ["Basic"]
			)
		self.assertIs(resolved_structure, structure)
		self.assertEqual(amounts, {"Basic": 6000})
		self.assertEqual(total, 6000)
		self.assertEqual(preview.payment_days, preview.total_working_days)

	def test_non_applicable_configured_component_fails_closed(self):
		structure = SimpleNamespace(
			name="STRUCT-1", docstatus=1, is_active="Yes", company="Company A",
			currency="SAR", payroll_frequency="Monthly",
			earnings=[SimpleNamespace(salary_component="Basic")],
		)
		assignment = SimpleNamespace(
			name="SSA-1", currency="SAR", salary_structure="STRUCT-1", as_dict=lambda: {"name": "SSA-1"}
		)
		preview = SimpleNamespace(earnings=[], add_structure_components=lambda _component_type: None)
		with patch.object(eosb_calculation.frappe, "get_doc", return_value=structure), patch.object(
			eosb_calculation.frappe, "new_doc", return_value=preview
		), patch.object(eosb_calculation.frappe, "_dict", side_effect=lambda value: value), patch.object(
			eosb_calculation.frappe, "get_cached_value", return_value="SAR"
		), patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw:
			with self.assertRaises(RuntimeError):
				eosb_calculation._evaluate_contractual_salary_components(
					"EMP-1", "Company A", "2026-08-21", assignment, ["Basic"]
				)
		self.assertIn("did not produce applicable amounts", throw.call_args.args[0])

	def test_non_monthly_salary_structure_fails_closed(self):
		structure = SimpleNamespace(
			name="STRUCT-1", docstatus=1, is_active="Yes", company="Company A",
			payroll_frequency="Annual",
		)
		assignment = SimpleNamespace(salary_structure="STRUCT-1")
		with patch.object(eosb_calculation.frappe, "get_doc", return_value=structure), patch.object(
			eosb_calculation, "_", side_effect=lambda message: message
		), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError) as throw:
			with self.assertRaises(RuntimeError):
				eosb_calculation._evaluate_contractual_salary_components(
					"EMP-1", "Company A", "2026-08-21", assignment, ["Basic"]
				)
		self.assertIn("Monthly payroll frequency", throw.call_args.args[0])

	def test_contractual_wage_uses_standard_currency_conversion(self):
		structure = SimpleNamespace(
			name="STRUCT-1", docstatus=1, is_active="Yes", company="Company A",
			currency="EUR", payroll_frequency="Monthly",
			earnings=[SimpleNamespace(salary_component="Basic")],
		)
		assignment = SimpleNamespace(
			name="SSA-1", currency="EUR", salary_structure="STRUCT-1", as_dict=lambda: {"name": "SSA-1"}
		)
		preview = SimpleNamespace(earnings=[])
		preview.add_structure_components = lambda _component_type: preview.earnings.append(
			SimpleNamespace(salary_component="Basic", amount=1000, default_amount=1000)
		)
		with patch.object(eosb_calculation.frappe, "get_doc", return_value=structure), patch.object(
			eosb_calculation.frappe, "new_doc", return_value=preview
		), patch.object(eosb_calculation.frappe, "_dict", side_effect=lambda value: value), patch.object(
			eosb_calculation.frappe, "get_cached_value", return_value="SAR"
		), patch.object(eosb_calculation, "get_exchange_rate", return_value=4.1) as exchange:
			_structure, amounts, total = eosb_calculation._evaluate_contractual_salary_components(
				"EMP-1", "Company A", "2026-08-21", assignment, ["Basic"]
			)
		self.assertEqual(amounts, {"Basic": 4100})
		self.assertEqual(total, 4100)
		exchange.assert_called_once_with("EUR", "SAR", "2026-08-21")

	def test_salary_basis_traceability_is_approval_protected(self):
		self.assertTrue(
			{"salary_basis_effective_date", "salary_structure_assignment", "salary_structure", "salary_basis_details"}
			.issubset(eosb_calculation.EOSB_FINANCIAL_FIELDS)
		)

	def test_missing_configuration_blocks_controller_before_zero_salary(self):
		doc = SimpleNamespace(last_salary_slip="SAL-SLIP-1")
		settings = SimpleNamespace(eosb_salary_components=[])
		with patch.object(
			eosb_calculation.frappe, "get_single", return_value=settings
		), patch.object(eosb_calculation.frappe, "get_doc") as get_doc, patch.object(
			eosb_settings, "_", side_effect=lambda message: message
		), patch.object(eosb_settings.frappe, "throw", side_effect=RuntimeError) as throw:
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.get_eos_salary(doc)

		self.assertIn("not configured", throw.call_args.args[0])
		get_doc.assert_not_called()
		self.assertFalse(hasattr(doc, "eos_salary"))

	def test_accrued_balance_scenarios(self):
		cases = ((None, 1000.0), (0, 1000.0), (100.005, 900.0), (1000.005, 0.0))
		for accrued, expected_adjustment in cases:
			doc = SimpleNamespace(accrued_eos_balance=accrued, final_eos_amount=1000.005)
			with self.subTest(accrued=accrued):
				eosb_calculation.EOSBCalculation.calculate_adjustment(doc)
				self.assertEqual(doc.adjustment_amount, expected_adjustment)
				self.assertEqual(doc.settlement_amount, 1000.0)

	def test_malformed_accrued_balance_is_rejected_without_overwriting_results(self):
		for accrued in ("not-a-number", float("nan"), float("inf"), True):
			doc = SimpleNamespace(
				accrued_eos_balance=accrued,
				final_eos_amount=1000,
				adjustment_amount="unchanged",
				settlement_amount="unchanged",
			)
			with self.subTest(accrued=accrued), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.calculate_adjustment(doc)

			self.assertIn("Accrued EOS Balance", throw.call_args.args[0])
			self.assertIn("finite numeric value", throw.call_args.args[0])
			self.assertEqual(doc.adjustment_amount, "unchanged")
			self.assertEqual(doc.settlement_amount, "unchanged")

	def test_non_finite_adjustment_result_is_rejected_before_result_mutation(self):
		doc = SimpleNamespace(
			accrued_eos_balance=-1e308,
			final_eos_amount=1e308,
			adjustment_amount="unchanged",
			settlement_amount="unchanged",
		)
		with patch.object(
			eosb_calculation, "_", side_effect=lambda message: message
		), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw:
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.calculate_adjustment(doc)

		self.assertIn("EOSB Adjustment Amount", throw.call_args.args[0])
		self.assertIn("finite numeric value", throw.call_args.args[0])
		self.assertEqual(doc.adjustment_amount, "unchanged")
		self.assertEqual(doc.settlement_amount, "unchanged")

	def test_adjustment_and_fnf_payable_preserve_current_rounding_order(self):
		doc = SimpleNamespace(accrued_eos_balance=100.005, final_eos_amount=500.0)
		eosb_calculation.EOSBCalculation.calculate_adjustment(doc)
		self.assertEqual(doc.adjustment_amount, 400.0)
		self.assertEqual(doc.settlement_amount, 500.0)

	def test_negative_adjustment_remains_visible_and_fnf_payable_is_final_eosb(self):
		doc = SimpleNamespace(accrued_eos_balance=1200, final_eos_amount=1000.005)
		eosb_calculation.EOSBCalculation.calculate_adjustment(doc)
		self.assertEqual(doc.adjustment_amount, -200.0)
		self.assertEqual(doc.settlement_amount, 1000.0)

	def test_fnf_payable_is_final_eosb_independent_of_accrual(self):
		for final_eos, accrued, adjustment in (
			(1000, 250, 750),
			(1000, 1000, 0),
			(1000, 1250, -250),
		):
			doc = SimpleNamespace(final_eos_amount=final_eos, accrued_eos_balance=accrued)
			with self.subTest(final_eos=final_eos, accrued=accrued):
				eosb_calculation.EOSBCalculation.calculate_adjustment(doc)
				self.assertEqual(doc.adjustment_amount, adjustment)
				self.assertEqual(doc.settlement_amount, final_eos)

	def test_accrued_eos_balance_is_zero_without_eligible_ledgers(self):
		self.assertEqual(self.resolve_accrued_with_sources([]), 0)

	def test_accrued_eos_parent_query_timeout_fails_closed_and_preserves_cause(self):
		doc = SimpleNamespace(
			employee="EMP-1", company="Company A",
			date_of_joining="2024-01-01", relieving_date="2024-12-31",
		)
		query_timeout = eosb_calculation.frappe.QueryTimeoutError("query timed out")
		with patch.object(
			eosb_calculation.frappe, "get_all", side_effect=query_timeout
		), patch.object(eosb_calculation, "_", side_effect=lambda message: message):
			with self.assertRaises(eosb_calculation.frappe.ValidationError) as raised:
				eosb_calculation.EOSBCalculation.resolve_accrued_eos_balance(doc)

		self.assertIn("Employee Accrual Ledger query timed out", str(raised.exception))
		self.assertIs(raised.exception.__cause__, query_timeout)

	def test_accrued_eos_rejects_malformed_parent_and_detail_results(self):
		doc = SimpleNamespace(
			employee="EMP-1", company="Company A",
			date_of_joining="2024-01-01", relieving_date="2024-12-31",
		)
		for result in (None, {}, (), "invalid"):
			with self.subTest(parent_result=result), patch.object(
				eosb_calculation.frappe, "get_all", return_value=result
			), patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.resolve_accrued_eos_balance(doc)
			self.assertIn("invalid result structure", throw.call_args.args[0])

		ledger = {
			"name": "ACC-1", "employee": "EMP-1", "company": "Company A",
			"salary_slip": "SS-1", "docstatus": 0, "amended_from": None, "journal_entry": None,
		}
		slip = SimpleNamespace(
			employee="EMP-1", company="Company A", docstatus=1,
			start_date="2024-01-01", end_date="2024-01-31",
		)
		for result in (None, {}, (), "invalid"):
			with self.subTest(detail_result=result), patch.object(
				eosb_calculation.frappe, "get_all", side_effect=[[ledger], result]
			), patch.object(
				eosb_calculation.frappe, "get_doc", return_value=slip
			), patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.resolve_accrued_eos_balance(doc)
			self.assertIn("invalid EOS detail result structure", throw.call_args.args[0])

	def test_accrued_eos_rejects_invalid_salary_slip_period(self):
		def throw_validation(message, *args, **kwargs):
			if "not a valid date string" in str(message):
				raise eosb_calculation.frappe.ValidationError(message)
			raise RuntimeError(message)

		ledger = {
			"name": "ACC-1", "employee": "EMP-1", "company": "Company A",
			"salary_slip": "SS-1", "docstatus": 0, "amended_from": None, "journal_entry": None,
		}
		for start_date, end_date in ((None, "2024-01-31"), ("invalid", "2024-01-31"), ("2024-02-01", "2024-01-31")):
			slip = SimpleNamespace(
				employee="EMP-1", company="Company A", docstatus=1,
				start_date=start_date, end_date=end_date,
			)
			with self.subTest(start_date=start_date, end_date=end_date), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(
				eosb_calculation.frappe, "_", side_effect=lambda message: message
			), patch.object(
				eosb_calculation.frappe, "throw", side_effect=throw_validation
			):
				with self.assertRaises(RuntimeError) as raised:
					self.resolve_accrued_with_sources([ledger], {"SS-1": slip})
			self.assertIn("invalid payroll period", str(raised.exception))

	def test_accrued_eos_balance_sums_only_eos_details_across_eligible_ledgers(self):
		ledgers = [
			{
				"name": "ACC-1",
				"employee": "EMP-1",
				"company": "Company A",
				"salary_slip": "SS-1",
				"docstatus": 0,
				"amended_from": None,
				"journal_entry": "JV-DRAFT",
			},
			{
				"name": "ACC-2",
				"employee": "EMP-1",
				"company": "Company A",
				"salary_slip": "SS-2",
				"docstatus": 1,
				"amended_from": None,
				"journal_entry": "JV-SUBMITTED",
			},
		]
		slips = {
			name: SimpleNamespace(
				employee="EMP-1",
				company="Company A",
				docstatus=1,
				start_date=start,
				end_date=end,
			)
			for name, start, end in (
				("SS-1", "2024-01-01", "2024-01-31"),
				("SS-2", "2024-12-01", "2024-12-31"),
			)
		}
		details = [
			{"name": "D-1", "parent": "ACC-1", "accrual_type": "EOS", "amount": 100},
			{"name": "D-2", "parent": "ACC-1", "accrual_type": "Vacation", "amount": 999},
			{"name": "D-3", "parent": "ACC-2", "accrual_type": "EOS", "amount": 50},
			{"name": "D-4", "parent": "ACC-2", "accrual_type": "Ticket", "amount": 999},
		]
		self.assertEqual(self.resolve_accrued_with_sources(ledgers, slips, details), 150)

	def test_accrued_eos_amount_accepts_zero_negative_correction_and_none(self):
		ledger = {
			"name": "ACC-1",
			"employee": "EMP-1",
			"company": "Company A",
			"salary_slip": "SS-1",
			"docstatus": 0,
			"amended_from": None,
			"journal_entry": None,
		}
		slip = SimpleNamespace(
			employee="EMP-1",
			company="Company A",
			docstatus=1,
			start_date="2024-01-01",
			end_date="2024-01-31",
		)
		for amount, expected in ((0, 0), (-25, -25), (None, 0), (125.5, 125.5)):
			detail = {"name": "D-1", "parent": "ACC-1", "accrual_type": "EOS", "amount": amount}
			with self.subTest(amount=amount):
				self.assertEqual(
					self.resolve_accrued_with_sources([ledger], {"SS-1": slip}, [detail]), expected
				)

	def test_accrued_eos_rejects_malformed_or_non_finite_amounts(self):
		ledger = {
			"name": "ACC-1",
			"employee": "EMP-1",
			"company": "Company A",
			"salary_slip": "SS-1",
			"docstatus": 0,
			"amended_from": None,
			"journal_entry": None,
		}
		slip = SimpleNamespace(
			employee="EMP-1", company="Company A", docstatus=1,
			start_date="2024-01-01", end_date="2024-01-31",
		)
		for amount in ("100", float("nan"), float("inf"), True):
			detail = {"name": "D-1", "parent": "ACC-1", "accrual_type": "EOS", "amount": amount}
			with self.subTest(amount=amount), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError) as throw:
				with self.assertRaises(RuntimeError):
					self.resolve_accrued_with_sources([ledger], {"SS-1": slip}, [detail])
			self.assertIn("invalid EOS accrual amount", throw.call_args.args[0])

	def test_accrued_eos_excludes_cancelled_ledger_and_non_submitted_salary_slips(self):
		for ledger_status, slip_status in ((2, 1), (0, 0), (0, 2)):
			ledger = {
				"name": "ACC-1", "employee": "EMP-1", "company": "Company A",
				"salary_slip": "SS-1", "docstatus": ledger_status,
				"amended_from": None, "journal_entry": None,
			}
			slip = SimpleNamespace(
				employee="EMP-1", company="Company A", docstatus=slip_status,
				start_date="2024-01-01", end_date="2024-01-31",
			)
			detail = {"name": "D-1", "parent": "ACC-1", "accrual_type": "EOS", "amount": 100}
			with self.subTest(ledger_status=ledger_status, slip_status=slip_status):
				self.assertEqual(self.resolve_accrued_with_sources([ledger], {"SS-1": slip}, [detail]), 0)

	def test_accrued_eos_excludes_missing_salary_slip(self):
		ledger = {
			"name": "ACC-1", "employee": "EMP-1", "company": "Company A",
			"salary_slip": "SS-1", "docstatus": 0, "amended_from": None, "journal_entry": None,
		}
		self.assertEqual(self.resolve_accrued_with_sources([ledger]), 0)

	def test_accrued_eos_rejects_cross_scope_salary_slip(self):
		ledger = {
			"name": "ACC-1", "employee": "EMP-1", "company": "Company A",
			"salary_slip": "SS-1", "docstatus": 0, "amended_from": None, "journal_entry": None,
		}
		for label, slips in (
			("not EOSB employee", {"SS-1": SimpleNamespace(employee="EMP-2", company="Company A", docstatus=1)}),
			("not EOSB company", {"SS-1": SimpleNamespace(employee="EMP-1", company="Company B", docstatus=1)}),
		):
			with self.subTest(label=label), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError) as throw:
				with self.assertRaises(RuntimeError):
					self.resolve_accrued_with_sources([ledger], slips)
			self.assertIn(label, throw.call_args.args[0])

	def test_accrued_eos_rejects_cross_scope_ledger_results(self):
		for employee, company in (("EMP-2", "Company A"), ("EMP-1", "Company B")):
			ledger = {
				"name": "ACC-1", "employee": employee, "company": company,
				"salary_slip": "SS-1", "docstatus": 0, "amended_from": None, "journal_entry": None,
			}
			with self.subTest(employee=employee, company=company), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError) as throw:
				with self.assertRaises(RuntimeError):
					self.resolve_accrued_with_sources([ledger])
			self.assertIn("does not belong", throw.call_args.args[0])

	def test_accrued_eos_period_inclusion_exclusion_and_overlap(self):
		ledger = {
			"name": "ACC-1", "employee": "EMP-1", "company": "Company A",
			"salary_slip": "SS-1", "docstatus": 0, "amended_from": None, "journal_entry": None,
		}
		detail = {"name": "D-1", "parent": "ACC-1", "accrual_type": "EOS", "amount": 100}
		for label, start, end, expected in (
			("inside", "2024-02-01", "2024-02-29", 100),
			("joining boundary", "2024-01-01", "2024-01-31", 100),
			("relieving boundary", "2024-12-01", "2024-12-31", 100),
			("before", "2023-12-01", "2023-12-31", 0),
			("after", "2025-01-01", "2025-01-31", 0),
		):
			slip = SimpleNamespace(
				employee="EMP-1", company="Company A", docstatus=1,
				start_date=start, end_date=end,
			)
			with self.subTest(label=label):
				self.assertEqual(
					self.resolve_accrued_with_sources([ledger], {"SS-1": slip}, [detail]), expected
				)

		for start, end in (("2023-12-15", "2024-01-15"), ("2024-12-15", "2025-01-15")):
			slip = SimpleNamespace(
				employee="EMP-1", company="Company A", docstatus=1,
				start_date=start, end_date=end,
			)
			with self.subTest(start=start, end=end), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError) as throw:
				with self.assertRaises(RuntimeError):
					self.resolve_accrued_with_sources([ledger], {"SS-1": slip}, [detail])
			self.assertIn("cannot be prorated", throw.call_args.args[0])

	def test_accrued_eos_rejects_duplicate_ledger_detail_and_ambiguous_amendment(self):
		base = {
			"employee": "EMP-1", "company": "Company A", "salary_slip": "SS-1",
			"docstatus": 0, "amended_from": None, "journal_entry": None,
		}
		for ledgers, expected in (
			([{**base, "name": "ACC-1"}, {**base, "name": "ACC-1"}], "returned more than once"),
			([
				{**base, "name": "ACC-1"},
				{**base, "name": "ACC-2", "amended_from": "ACC-1"},
			], "ambiguous amendment precedence"),
		):
			with self.subTest(expected=expected), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError) as throw:
				with self.assertRaises(RuntimeError):
					self.resolve_accrued_with_sources(ledgers)
			self.assertIn(expected, throw.call_args.args[0])

		slip = SimpleNamespace(
			employee="EMP-1", company="Company A", docstatus=1,
			start_date="2024-01-01", end_date="2024-01-31",
		)
		details = [
			{"name": "D-1", "parent": "ACC-1", "accrual_type": "EOS", "amount": 10},
			{"name": "D-1", "parent": "ACC-1", "accrual_type": "EOS", "amount": 10},
		]
		with patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw:
			with self.assertRaises(RuntimeError):
				self.resolve_accrued_with_sources([{**base, "name": "ACC-1"}], {"SS-1": slip}, details)
		self.assertIn("Detail D-1 was returned more than once", throw.call_args.args[0])

	def test_accrued_eos_counts_only_effective_amendment_and_rejects_multiple_successors(self):
		base = {
			"employee": "EMP-1", "company": "Company A", "salary_slip": "SS-1",
			"journal_entry": None,
		}
		slip = SimpleNamespace(
			employee="EMP-1", company="Company A", docstatus=1,
			start_date="2024-01-01", end_date="2024-01-31",
		)
		ledgers = [
			{**base, "name": "ACC-1", "docstatus": 2, "amended_from": None},
			{**base, "name": "ACC-2", "docstatus": 0, "amended_from": "ACC-1"},
		]
		details = [
			{"name": "D-OLD", "parent": "ACC-1", "accrual_type": "EOS", "amount": 100},
			{"name": "D-NEW", "parent": "ACC-2", "accrual_type": "EOS", "amount": 125},
		]
		self.assertEqual(self.resolve_accrued_with_sources(ledgers, {"SS-1": slip}, details), 125)

		ledgers.append({**base, "name": "ACC-3", "docstatus": 0, "amended_from": "ACC-1"})
		with patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw:
			with self.assertRaises(RuntimeError):
				self.resolve_accrued_with_sources(ledgers, {"SS-1": slip}, details)
		self.assertIn("multiple active amendments", throw.call_args.args[0])

	def test_calculate_eosb_overwrites_stale_accrued_balance_before_adjustment(self):
		doc = SimpleNamespace(
			employee="EMP-1",
			reason_for_termination="Employer Termination",
			last_salary_slip="SS-1",
			service_years=2,
			accrued_eos_balance=9999,
			validate_termination_reason=lambda: None,
			validate_salary_slip=lambda: None,
			get_eos_salary=lambda: 1200,
			calculate_gross_eos=lambda eos_salary, service_years: 1200,
			get_entitlement_percentage=lambda: 100,
			resolve_accrued_eos_balance=lambda: 250,
			calculate_adjustment=lambda: eosb_calculation.EOSBCalculation.calculate_adjustment(doc),
		)
		eosb_calculation.EOSBCalculation.calculate_eosb(doc)
		self.assertEqual(doc.accrued_eos_balance, 250)
		self.assertEqual(doc.adjustment_amount, 950)
		self.assertEqual(doc.settlement_amount, 1200)

	def test_accrued_resolution_failure_does_not_mutate_dependent_fields(self):
		doc = SimpleNamespace(
			employee="EMP-1",
			reason_for_termination="Employer Termination",
			last_salary_slip="SS-1",
			service_years=2,
			accrued_eos_balance=9999,
			adjustment_amount=8888,
			settlement_amount=7777,
			validate_termination_reason=lambda: None,
			validate_salary_slip=lambda: None,
			get_eos_salary=lambda: 1200,
			calculate_gross_eos=lambda eos_salary, service_years: 1200,
			get_entitlement_percentage=lambda: 100,
			resolve_accrued_eos_balance=lambda: (_ for _ in ()).throw(RuntimeError("ledger read failed")),
			calculate_adjustment=lambda: eosb_calculation.EOSBCalculation.calculate_adjustment(doc),
		)
		with self.assertRaisesRegex(RuntimeError, "ledger read failed"):
			eosb_calculation.EOSBCalculation.calculate_eosb(doc)
		self.assertEqual(doc.accrued_eos_balance, 9999)
		self.assertEqual(doc.adjustment_amount, 8888)
		self.assertEqual(doc.settlement_amount, 7777)

	def test_service_period_uses_inclusive_calendar_duration(self):
		cases = (
			("same day", "2025-01-01", "2025-01-01", 0.003, 0, 1, "0 Years 0 Months 1 Days"),
			("consecutive dates", "2025-01-01", "2025-01-02", 0.005, 0, 2, "0 Years 0 Months 2 Days"),
			("exact year", "2024-01-01", "2025-01-01", 1.0, 0, 0, "1 Years 0 Months 0 Days"),
			("exact month", "2025-01-01", "2025-02-01", 0.083, 1, 0, "0 Years 1 Months 0 Days"),
			("calendar year inclusive", "2024-01-01", "2024-12-31", 1.0, 0, 0, "1 Years 0 Months 0 Days"),
			("leap year", "2023-03-01", "2024-02-29", 1.0, 0, 0, "1 Years 0 Months 0 Days"),
			("Feb 29 anniversary", "2024-02-29", "2025-02-28", 1.0, 0, 0, "1 Years 0 Months 0 Days"),
			("partial month", "2025-01-10", "2025-01-20", 0.03, 0, 11, "0 Years 0 Months 11 Days"),
			("partial year", "2025-01-01", "2025-06-30", 0.5, 6, 0, "0 Years 6 Months 0 Days"),
			("multiple years", "2020-03-15", "2025-08-14", 5.417, 5, 0, "5 Years 5 Months 0 Days"),
			("multiple years with days", "2020-03-15", "2025-08-20", 5.433, 5, 6, "5 Years 5 Months 6 Days"),
		)
		for label, joining, relieving, years, months, days, text in cases:
			doc = SimpleNamespace(date_of_joining=joining, relieving_date=relieving)
			with self.subTest(label=label):
				eosb_calculation.EOSBCalculation.calculate_service_period(doc)
				self.assertEqual(doc.service_years, years)
				self.assertEqual(doc.service_months, months)
				self.assertEqual(doc.service_days, days)
				self.assertEqual(doc.service_period_text, text)

	def test_service_period_drives_entitlement_deterministically(self):
		doc = SimpleNamespace(
			date_of_joining="2022-01-01",
			relieving_date="2025-01-01",
			reason_for_termination="Resignation",
		)
		results = []
		for _repeat in range(2):
			eosb_calculation.EOSBCalculation.calculate_service_period(doc)
			results.append(
				(
					doc.service_years,
					eosb_calculation.EOSBCalculation.get_entitlement_percentage(doc),
				)
			)

		self.assertEqual(results, [(3.0, 33.33), (3.0, 33.33)])

	def test_missing_required_inputs_raise_actionable_validation_errors(self):
		cases = (
			("Employee", None, "2024-01-01", "2025-01-01", "Resignation"),
			("Date of Joining", "EMP-1", None, "2025-01-01", "Resignation"),
			("Relieving Date", "EMP-1", "2024-01-01", None, "Resignation"),
			("Reason for Termination", "EMP-1", "2024-01-01", "2025-01-01", None),
			("Reason for Termination", "EMP-1", "2024-01-01", "2025-01-01", ""),
			("Reason for Termination", "EMP-1", "2024-01-01", "2025-01-01", "   "),
		)
		for expected, employee, joining, relieving, reason in cases:
			doc = SimpleNamespace(
				employee=employee,
				date_of_joining=joining,
				relieving_date=relieving,
				reason_for_termination=reason,
			)
			with self.subTest(expected=expected), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.validate_required_inputs(doc)
				self.assertIn(expected, throw.call_args.args[0])
				self.assertIn("before calculating EOSB", throw.call_args.args[0])

	def test_invalid_employee_references_stop_before_linked_reads(self):
		cases = (None, "", "   ", 123, "EMP-MISSING")
		for employee in cases:
			fake_db = MagicMock()
			fake_db.exists.return_value = False
			downstream = MagicMock()
			doc = SimpleNamespace(
				employee=employee,
				date_of_joining="2024-01-01",
				relieving_date="2025-01-01",
				reason_for_termination="Resignation",
				validate_required_inputs=lambda: eosb_calculation.EOSBCalculation.validate_required_inputs(doc),
				validate_termination_consistency=lambda: None,
				validate_employee_reference=lambda: eosb_calculation.EOSBCalculation.validate_employee_reference(doc),
				validate_date_order=downstream,
				calculate_service_period=downstream,
				fetch_last_salary_slip=downstream,
				validate_salary_slip=downstream,
				validate_eosb_configuration=downstream,
				validate_employee_separation=downstream,
				validate_unique_active_calculation=downstream,
				calculate_eosb=downstream,
			)
			with self.subTest(employee=employee), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw, patch.object(
				eosb_calculation.frappe, "db", fake_db
			), patch.object(eosb_calculation.frappe, "get_all") as get_all:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.validate(doc)

			self.assertIn("Employee", throw.call_args.args[0])
			downstream.assert_not_called()
			fake_db.get_value.assert_not_called()
			get_all.assert_not_called()
			if isinstance(employee, str) and employee.strip():
				fake_db.exists.assert_called_once_with("Employee", employee)
			else:
				fake_db.exists.assert_not_called()

	def test_existing_employee_reference_is_accepted(self):
		fake_db = MagicMock()
		fake_db.exists.return_value = "EMP-1"
		with patch.object(eosb_calculation.frappe, "db", fake_db):
			self.assertIsNone(
				eosb_calculation.EOSBCalculation.validate_employee_reference(
					SimpleNamespace(employee="EMP-1")
				)
			)

		fake_db.exists.assert_called_once_with("Employee", "EMP-1")

	def test_disabled_eosb_processing_stops_configuration_validation(self):
		doc = SimpleNamespace()
		settings = SimpleNamespace(enable_eosb_processing=0)
		with patch.object(
			eosb_calculation.frappe, "get_single", return_value=settings
		), patch.object(
			eosb_calculation, "_", side_effect=lambda message: message
		), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw, patch.object(
			eosb_calculation, "validate_eosb_settings"
		) as validate_settings:
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.validate_eosb_configuration(doc)

		self.assertIn("EOSB Processing is disabled", throw.call_args.args[0])
		validate_settings.assert_not_called()

	def test_relieving_before_joining_raises_before_salary_slip_lookup(self):
		fake_db = MagicMock()
		doc = SimpleNamespace(
			employee="EMP-1",
			date_of_joining="2025-01-02",
			relieving_date="2025-01-01",
			validate_required_inputs=lambda: None,
			validate_termination_consistency=lambda: None,
			validate_employee_reference=lambda: None,
			validate_date_order=lambda: eosb_calculation.EOSBCalculation.validate_date_order(doc),
			calculate_service_period=lambda: eosb_calculation.EOSBCalculation.calculate_service_period(doc),
			fetch_last_salary_slip=lambda: eosb_calculation.EOSBCalculation.fetch_last_salary_slip(doc),
			validate_salary_slip=lambda: None,
			validate_eosb_configuration=lambda: None,
			validate_employee_separation=lambda: None,
			validate_unique_active_calculation=lambda: None,
			calculate_eosb=lambda: None,
		)
		with patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw, patch.object(eosb_calculation.frappe, "db", fake_db):
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.validate(doc)
		self.assertIn("cannot be before", throw.call_args.args[0])
		fake_db.get_value.assert_not_called()

	def test_invalid_service_dates_raise_before_salary_slip_lookup(self):
		cases = (
			("Date of Joining", "0000-00-00", "2025-01-01"),
			("Relieving Date", "2024-01-01", "0000-00-00"),
		)
		for expected, joining, relieving in cases:
			fake_db = MagicMock()
			doc = SimpleNamespace(
				employee="EMP-1",
				date_of_joining=joining,
				relieving_date=relieving,
				validate_required_inputs=lambda: None,
				validate_termination_consistency=lambda: None,
				validate_employee_reference=lambda: None,
				validate_date_order=lambda: eosb_calculation.EOSBCalculation.validate_date_order(doc),
				calculate_service_period=lambda: eosb_calculation.EOSBCalculation.calculate_service_period(doc),
				fetch_last_salary_slip=lambda: eosb_calculation.EOSBCalculation.fetch_last_salary_slip(doc),
				validate_salary_slip=lambda: None,
				validate_eosb_configuration=lambda: None,
				validate_employee_separation=lambda: None,
				validate_unique_active_calculation=lambda: None,
				calculate_eosb=lambda: None,
			)
			with self.subTest(expected=expected), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw, patch.object(eosb_calculation.frappe, "db", fake_db):
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.validate(doc)

			self.assertIn("valid date", throw.call_args.args[0])
			self.assertIn(expected, throw.call_args.args[0])
			fake_db.get_value.assert_not_called()

	def test_eosb_without_employee_separation_remains_supported(self):
		fake_db = MagicMock()
		doc = SimpleNamespace(employee="EMP-1", employee_separation=None, relieving_date="2025-01-01")
		with patch.object(eosb_calculation.frappe, "db", fake_db):
			self.assertIsNone(eosb_calculation.EOSBCalculation.validate_employee_separation(doc))
		fake_db.get_value.assert_not_called()

	def test_duplicate_eosb_for_employee_separation_fails_closed(self):
		doc = SimpleNamespace(name="EOSB-NEW", employee_separation="SEP-1")
		fake_db = MagicMock()
		fake_db.exists.return_value = "EOSB-EXISTING"
		with patch.object(
			eosb_calculation, "_", side_effect=lambda message: message
		), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw, patch.object(eosb_calculation.frappe, "db", fake_db):
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.validate_unique_active_calculation(doc)

		fake_db.exists.assert_called_once_with(
			"EOSB Calculation",
			{"employee_separation": "SEP-1", "name": ("!=", "EOSB-NEW")},
		)
		self.assertIn("EOSB-EXISTING", throw.call_args.args[0])

	def test_valid_employee_separation_with_matching_employee_and_date_is_accepted(self):
		fake_db = MagicMock()
		fake_db.get_value.side_effect = ("EMP-1", "2025-01-01")
		doc = SimpleNamespace(
			employee="EMP-1",
			employee_separation="HR-EMP-SEP-1",
			relieving_date="2025-01-01",
		)
		with patch.object(eosb_calculation.frappe, "db", fake_db):
			self.assertIsNone(eosb_calculation.EOSBCalculation.validate_employee_separation(doc))

		self.assertEqual(doc.employee, "EMP-1")
		self.assertEqual(doc.relieving_date, "2025-01-01")
		self.assertEqual(fake_db.get_value.call_count, 2)

	def test_employee_without_relieving_date_remains_accepted(self):
		fake_db = MagicMock()
		fake_db.get_value.side_effect = ("EMP-1", None)
		doc = SimpleNamespace(
			employee="EMP-1",
			employee_separation="HR-EMP-SEP-1",
			relieving_date="2025-01-01",
		)
		with patch.object(eosb_calculation.frappe, "db", fake_db):
			self.assertIsNone(eosb_calculation.EOSBCalculation.validate_employee_separation(doc))

		self.assertEqual(doc.relieving_date, "2025-01-01")

	def test_malformed_employee_relieving_date_is_rejected_before_comparison(self):
		fake_db = MagicMock()
		fake_db.get_value.side_effect = ("EMP-1", "0000-00-00")
		doc = SimpleNamespace(
			employee="EMP-1",
			employee_separation="HR-EMP-SEP-1",
			relieving_date="2025-01-01",
		)
		with patch.object(
			eosb_calculation, "_", side_effect=lambda message: message
		), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw, patch.object(eosb_calculation.frappe, "db", fake_db):
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.validate_employee_separation(doc)

		self.assertIn("Employee EMP-1", throw.call_args.args[0])
		self.assertIn("invalid Relieving Date 0000-00-00", throw.call_args.args[0])
		self.assertEqual(doc.relieving_date, "2025-01-01")

	def test_missing_employee_separation_reference_is_rejected(self):
		fake_db = MagicMock()
		fake_db.get_value.return_value = None
		doc = SimpleNamespace(
			employee="EMP-1",
			employee_separation="HR-EMP-SEP-MISSING",
			relieving_date="2025-01-01",
		)
		with patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw, patch.object(eosb_calculation.frappe, "db", fake_db):
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.validate_employee_separation(doc)
		self.assertIn("does not exist", throw.call_args.args[0])
		self.assertIn("HR-EMP-SEP-MISSING", throw.call_args.args[0])

	def test_employee_separation_for_another_employee_is_rejected(self):
		fake_db = MagicMock()
		fake_db.get_value.return_value = "EMP-2"
		doc = SimpleNamespace(
			employee="EMP-1",
			employee_separation="HR-EMP-SEP-2",
			relieving_date="2025-01-01",
		)
		with patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw, patch.object(eosb_calculation.frappe, "db", fake_db):
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.validate_employee_separation(doc)
		self.assertIn("belongs to employee EMP-2", throw.call_args.args[0])
		self.assertIn("EOSB employee EMP-1", throw.call_args.args[0])
		fake_db.get_value.assert_called_once()

	def test_employee_separation_with_missing_employee_reference_is_rejected(self):
		fake_db = MagicMock()
		fake_db.get_value.return_value = "EMP-MISSING"
		fake_db.exists.return_value = False
		doc = SimpleNamespace(
			employee="EMP-MISSING",
			employee_separation="HR-EMP-SEP-1",
			relieving_date="2025-01-01",
		)
		with patch.object(
			eosb_calculation, "_", side_effect=lambda message: message
		), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw, patch.object(eosb_calculation.frappe, "db", fake_db):
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.validate_employee_separation(doc)

		self.assertIn("Employee EMP-MISSING", throw.call_args.args[0])
		self.assertIn("Employee Separation HR-EMP-SEP-1", throw.call_args.args[0])
		self.assertIn("does not exist", throw.call_args.args[0])
		fake_db.get_value.assert_called_once_with(
			"Employee Separation", "HR-EMP-SEP-1", "employee"
		)

	def test_employee_relieving_date_conflict_is_rejected_without_overwrite(self):
		fake_db = MagicMock()
		fake_db.get_value.side_effect = ("EMP-1", "2025-02-01")
		doc = SimpleNamespace(
			employee="EMP-1",
			employee_separation="HR-EMP-SEP-1",
			relieving_date="2025-01-01",
		)
		with patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw, patch.object(eosb_calculation.frappe, "db", fake_db):
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.validate_employee_separation(doc)
		self.assertIn("conflicts", throw.call_args.args[0])
		self.assertIn("2025-02-01", throw.call_args.args[0])
		self.assertEqual(doc.relieving_date, "2025-01-01")

	def test_employee_separation_does_not_map_or_clear_termination_reason(self):
		for reason in ("Resignation", ""):
			fake_db = MagicMock()
			fake_db.get_value.side_effect = ("EMP-1", "2025-01-01")
			doc = SimpleNamespace(
				employee="EMP-1",
				employee_separation="HR-EMP-SEP-1",
				relieving_date="2025-01-01",
				reason_for_termination=reason,
			)
			with self.subTest(reason=reason), patch.object(eosb_calculation.frappe, "db", fake_db):
				eosb_calculation.EOSBCalculation.validate_employee_separation(doc)
				self.assertEqual(doc.reason_for_termination, reason)

	def test_repeated_employee_separation_validation_is_deterministic(self):
		fake_db = MagicMock()
		fake_db.get_value.side_effect = ("EMP-1", "2025-01-01", "EMP-1", "2025-01-01")
		doc = SimpleNamespace(
			employee="EMP-1",
			employee_separation="HR-EMP-SEP-1",
			relieving_date="2025-01-01",
			reason_for_termination="Resignation",
		)
		with patch.object(eosb_calculation.frappe, "db", fake_db):
			for _repeat in range(2):
				self.assertIsNone(eosb_calculation.EOSBCalculation.validate_employee_separation(doc))

		self.assertEqual(doc.employee, "EMP-1")
		self.assertEqual(doc.relieving_date, "2025-01-01")
		self.assertEqual(doc.reason_for_termination, "Resignation")

	def test_full_and_final_absent_returns_empty_without_mutating_eosb(self):
		doc = SimpleNamespace(
			employee="EMP-1",
			final_eos_amount=1200,
			settlement_amount=900,
			accrued_eos_balance=300,
		)
		original_inputs = vars(doc).copy()
		with patch.object(eosb_calculation.frappe, "get_all", return_value=[]) as get_all:
			self.assertEqual(eosb_calculation.EOSBCalculation.get_full_and_final_sources(doc), [])

		self.assertEqual(vars(doc), original_inputs)
		get_all.assert_called_once_with(
			"Full and Final Statement",
			filters={"employee": "EMP-1", "docstatus": ("!=", 2)},
			fields=eosb_calculation.FULL_AND_FINAL_FIELDS,
			order_by="transaction_date desc, creation desc",
		)

	def test_full_and_final_parent_query_timeout_has_context_and_preserves_cause(self):
		query_timeout = eosb_calculation.frappe.QueryTimeoutError("query timed out")
		doc = SimpleNamespace(employee="EMP-1")
		with patch.object(
			eosb_calculation.frappe, "get_all", side_effect=query_timeout
		) as get_all, patch.object(eosb_calculation, "_", side_effect=lambda message: message):
			with self.assertRaises(eosb_calculation.frappe.ValidationError) as raised:
				eosb_calculation.EOSBCalculation.get_full_and_final_sources(doc)

		self.assertIn("Full and Final Statement sources", str(raised.exception))
		self.assertIn("employee EMP-1", str(raised.exception))
		self.assertIn("query timed out", str(raised.exception))
		self.assertIs(raised.exception.__cause__, query_timeout)
		get_all.assert_called_once()

	def test_malformed_full_and_final_parent_result_container_is_rejected(self):
		for statements in (None, {}, (), "invalid"):
			with self.subTest(statements=statements), patch.object(
				eosb_calculation.frappe, "get_all", return_value=statements
			) as get_all, patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.get_full_and_final_sources(
						SimpleNamespace(employee="EMP-1")
					)

			self.assertIn("Full and Final Statement query", throw.call_args.args[0])
			self.assertIn("employee EMP-1", throw.call_args.args[0])
			self.assertIn("invalid result structure", throw.call_args.args[0])
			get_all.assert_called_once()

	def test_malformed_full_and_final_parent_source_is_rejected_before_child_queries(self):
		cases = (
			(None, "invalid structure"),
			({}, "missing a valid document name"),
			({"name": None}, "missing a valid document name"),
			({"name": "   "}, "missing a valid document name"),
		)
		for statement, expected in cases:
			doc = SimpleNamespace(employee="EMP-1")
			with self.subTest(statement=statement), patch.object(
				eosb_calculation.frappe, "get_all", return_value=[statement]
			) as get_all, patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.get_full_and_final_sources(doc)

			self.assertIn("Full and Final Statement source", throw.call_args.args[0])
			self.assertIn("employee EMP-1", throw.call_args.args[0])
			self.assertIn(expected, throw.call_args.args[0])
			self.assertEqual(get_all.call_count, 1)

	def test_full_and_final_source_for_another_employee_is_rejected_before_child_queries(self):
		statement = {"name": "HR-FNF-1", "employee": "EMP-2"}
		with patch.object(
			eosb_calculation.frappe, "get_all", return_value=[statement]
		) as get_all, patch.object(
			eosb_calculation, "_", side_effect=lambda message: message
		), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw:
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.get_full_and_final_sources(
					SimpleNamespace(employee="EMP-1")
				)

		self.assertIn("Full and Final Statement HR-FNF-1", throw.call_args.args[0])
		self.assertIn("belongs to employee EMP-2", throw.call_args.args[0])
		self.assertIn("EOSB employee EMP-1", throw.call_args.args[0])
		get_all.assert_called_once()

	def test_full_and_final_present_returns_existing_sources_without_recalculation(self):
		statements = [
			{
				"name": "HR-FNF-1",
				"employee": "EMP-1",
				"date_of_joining": "2020-01-01",
				"relieving_date": "2025-01-01",
				"transaction_date": "2025-01-02",
				"company": "Company 1",
				"status": "Unpaid",
				"docstatus": 0,
				"total_payable_amount": 2500,
				"total_receivable_amount": 400,
				"total_asset_recovery_cost": 100,
			}
		]
		payables = [
			{
				"component": "Salary Slip",
				"reference_document_type": "Salary Slip",
				"reference_document": "SAL-SLIP-1",
				"account": "Payroll Payable",
				"amount": 2000,
				"status": "Settled",
				"remark": None,
				"paid_via_salary_slip": 1,
			}
		]
		receivables = [
			{
				"component": "Employee Advance",
				"reference_document_type": "Employee Advance",
				"reference_document": "HR-ADV-1",
				"account": "Employee Advances",
				"amount": 300,
				"status": "Unsettled",
				"remark": "Existing HRMS amount",
				"paid_via_salary_slip": 0,
			}
		]
		assets = [
			{
				"reference": "MAT-MOVE-1",
				"asset_name": "Laptop",
				"date": "2025-01-01 00:00:00",
				"actual_cost": 100,
				"cost": 100,
				"account": "Asset Recovery",
				"action": "Recover Cost",
				"status": "Owned",
				"description": "Existing recovery",
			}
		]
		doc = SimpleNamespace(
			employee="EMP-1",
			final_eos_amount=1200,
			settlement_amount=900,
			accrued_eos_balance=300,
		)
		original_inputs = vars(doc).copy()
		with patch.object(
			eosb_calculation.frappe,
			"get_all",
			side_effect=[statements, payables, receivables, assets],
		) as get_all:
			result = eosb_calculation.EOSBCalculation.get_full_and_final_sources(doc)

		self.assertEqual(result[0]["payables"], payables)
		self.assertEqual(result[0]["receivables"], receivables)
		self.assertEqual(result[0]["assets_allocated"], assets)
		self.assertEqual(result[0]["total_payable_amount"], 2500)
		self.assertEqual(result[0]["total_receivable_amount"], 400)
		self.assertEqual(vars(doc), original_inputs)
		self.assertEqual(get_all.call_count, 4)

	def test_malformed_full_and_final_child_result_is_rejected_before_attachment(self):
		cases = (
			("payables", [[{"name": "HR-FNF-1"}], None], "result structure", 2),
			("receivables", [[{"name": "HR-FNF-1"}], [], [None]], "row at position 1", 3),
			("assets_allocated", [[{"name": "HR-FNF-1"}], [], [], "invalid"], "result structure", 4),
		)
		for child_label, query_results, expected, expected_calls in cases:
			statement = query_results[0][0]
			with self.subTest(child_label=child_label), patch.object(
				eosb_calculation.frappe, "get_all", side_effect=query_results
			) as get_all, patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.get_full_and_final_sources(
						SimpleNamespace(employee="EMP-1")
					)

			self.assertIn("Full and Final Statement HR-FNF-1", throw.call_args.args[0])
			self.assertIn(child_label, throw.call_args.args[0])
			self.assertIn(expected, throw.call_args.args[0])
			self.assertEqual(get_all.call_count, expected_calls)
			self.assertEqual(statement, {"name": "HR-FNF-1"})

	def test_full_and_final_child_query_timeouts_have_context_and_preserve_cause(self):
		cases = (
			("payables", 2),
			("receivables", 3),
			("assets_allocated", 4),
		)
		for child_label, expected_calls in cases:
			query_timeout = eosb_calculation.frappe.QueryTimeoutError(
				f"{child_label} query timed out"
			)
			query_results = [[{"name": "HR-FNF-1"}], *([[]] * (expected_calls - 2)), query_timeout]
			with self.subTest(child_label=child_label), patch.object(
				eosb_calculation.frappe, "get_all", side_effect=query_results
			) as get_all, patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			):
				with self.assertRaises(eosb_calculation.frappe.ValidationError) as raised:
					eosb_calculation.EOSBCalculation.get_full_and_final_sources(
						SimpleNamespace(employee="EMP-1")
					)

			self.assertIn("Full and Final Statement HR-FNF-1", str(raised.exception))
			self.assertIn(child_label, str(raised.exception))
			self.assertIn(f"{child_label} query timed out", str(raised.exception))
			self.assertIs(raised.exception.__cause__, query_timeout)
			self.assertEqual(get_all.call_count, expected_calls)

	def test_full_and_final_query_returns_every_non_cancelled_statement_without_precedence(self):
		statements = [
			{"name": "HR-FNF-2", "total_payable_amount": 200},
			{"name": "HR-FNF-1", "total_payable_amount": 100},
		]
		with patch.object(
			eosb_calculation.frappe,
			"get_all",
			side_effect=[statements, [], [], [], [], [], []],
		):
			result = eosb_calculation.EOSBCalculation.get_full_and_final_sources(
				SimpleNamespace(employee="EMP-1")
			)

		self.assertEqual([statement["name"] for statement in result], ["HR-FNF-2", "HR-FNF-1"])

	def test_installed_full_and_final_metadata_fields_and_writability(self):
		hrms_root = Path(hrms.__file__).parent
		parent_metadata = json.loads(
			(hrms_root / "hr/doctype/full_and_final_statement/full_and_final_statement.json").read_text()
		)
		row_metadata = json.loads(
			(
				hrms_root
				/ "hr/doctype/full_and_final_outstanding_statement/full_and_final_outstanding_statement.json"
			).read_text()
		)
		asset_metadata = json.loads(
			(hrms_root / "hr/doctype/full_and_final_asset/full_and_final_asset.json").read_text()
		)

		parent_fields = {field["fieldname"]: field for field in parent_metadata["fields"]}
		row_fields = {field["fieldname"]: field for field in row_metadata["fields"]}
		asset_fields = {field["fieldname"]: field for field in asset_metadata["fields"]}

		self.assertTrue(parent_metadata["is_submittable"])
		for fieldname in (
			"date_of_joining",
			"relieving_date",
			"status",
			"total_payable_amount",
			"total_receivable_amount",
			"total_asset_recovery_cost",
		):
			self.assertEqual(parent_fields[fieldname].get("read_only"), 1)
		for fieldname in (
			"component",
			"reference_document_type",
			"reference_document",
			"account",
			"amount",
			"status",
			"remark",
			"paid_via_salary_slip",
		):
			self.assertNotEqual(row_fields[fieldname].get("read_only"), 1)
		for fieldname in ("reference", "asset_name", "date", "actual_cost"):
			self.assertEqual(asset_fields[fieldname].get("read_only"), 1)

	def test_full_and_final_source_contract_uses_only_installed_fields(self):
		hrms_root = Path(hrms.__file__).parent
		metadata_paths = (
			hrms_root / "hr/doctype/full_and_final_statement/full_and_final_statement.json",
			hrms_root
			/ "hr/doctype/full_and_final_outstanding_statement/full_and_final_outstanding_statement.json",
			hrms_root / "hr/doctype/full_and_final_asset/full_and_final_asset.json",
		)
		installed_fields = []
		for metadata_path in metadata_paths:
			metadata = json.loads(metadata_path.read_text())
			installed_fields.append({field["fieldname"] for field in metadata["fields"]})

		self.assertLessEqual(set(eosb_calculation.FULL_AND_FINAL_FIELDS) - {"name", "docstatus"}, installed_fields[0])
		self.assertLessEqual(set(eosb_calculation.FULL_AND_FINAL_ROW_FIELDS), installed_fields[1])
		self.assertLessEqual(set(eosb_calculation.FULL_AND_FINAL_ASSET_FIELDS), installed_fields[2])

	def test_eosb_and_full_and_final_amount_sources_remain_independent(self):
		statements = [
			{
				"name": "HR-FNF-1",
				"total_payable_amount": 2500,
				"total_receivable_amount": 400,
			}
		]
		doc = SimpleNamespace(
			employee="EMP-1",
			gross_eos_amount=1500,
			final_eos_amount=1200,
			accrued_eos_balance=300,
			settlement_amount=900,
		)
		original_inputs = vars(doc).copy()
		with patch.object(
			eosb_calculation.frappe,
			"get_all",
			side_effect=[statements, [], [], []],
		):
			result = eosb_calculation.EOSBCalculation.get_full_and_final_sources(doc)

		self.assertEqual(result[0]["total_payable_amount"], 2500)
		self.assertEqual(result[0]["total_receivable_amount"], 400)
		self.assertEqual(vars(doc), original_inputs)
		self.assertNotEqual(doc.final_eos_amount, result[0]["total_payable_amount"])
		self.assertFalse(hasattr(doc, "full_and_final_settlement"))

	def test_full_and_final_cancelled_records_are_excluded_by_read_contract(self):
		with patch.object(eosb_calculation.frappe, "get_all", return_value=[]) as get_all:
			eosb_calculation.EOSBCalculation.get_full_and_final_sources(
				SimpleNamespace(employee="EMP-1")
			)

		self.assertEqual(get_all.call_args.kwargs["filters"]["docstatus"], ("!=", 2))

	def test_full_and_final_repeated_reads_preserve_deterministic_order(self):
		statements = [
			{"name": "HR-FNF-2", "transaction_date": "2025-02-01"},
			{"name": "HR-FNF-1", "transaction_date": "2025-01-01"},
		]
		read_results = []
		with patch.object(
			eosb_calculation.frappe,
			"get_all",
			side_effect=[
				statements,
				[],
				[],
				[],
				[],
				[],
				[],
				statements,
				[],
				[],
				[],
				[],
				[],
				[],
			],
		):
			for _repeat in range(2):
				read_results.append(
					eosb_calculation.EOSBCalculation.get_full_and_final_sources(
						SimpleNamespace(employee="EMP-1")
					)
				)

		self.assertEqual(read_results[0], read_results[1])
		self.assertEqual([row["name"] for row in read_results[0]], ["HR-FNF-2", "HR-FNF-1"])

	def test_gratuity_absence_and_eosb_gratuity_coexistence_are_preserved(self):
		gratuity_row = {
			"component": "Gratuity",
			"reference_document_type": "Gratuity",
			"reference_document": "HR-GRA-PAY-1",
			"account": "Gratuity Payable",
			"amount": 1200,
			"status": "Unsettled",
			"remark": None,
			"paid_via_salary_slip": 0,
		}
		for payables in ([], [gratuity_row]):
			doc = SimpleNamespace(employee="EMP-1", final_eos_amount=1200, settlement_amount=1200)
			original_inputs = vars(doc).copy()
			with self.subTest(gratuity_present=bool(payables)), patch.object(
				eosb_calculation.frappe,
				"get_all",
				side_effect=[[{"name": "HR-FNF-1"}], payables, [], []],
			):
				result = eosb_calculation.EOSBCalculation.get_full_and_final_sources(doc)

				self.assertEqual(result[0]["payables"], payables)
				self.assertEqual(vars(doc), original_inputs)

	def test_accrued_eosb_input_states_and_source_are_preserved(self):
		metadata = json.loads(Path(__file__).with_name("eosb_calculation.json").read_text())
		fields = {field["fieldname"]: field for field in metadata["fields"]}
		self.assertEqual(fields["accrued_eos_balance"].get("read_only"), 1)

		for accrued in (None, 0, 300):
			doc = SimpleNamespace(
				employee="EMP-1",
				final_eos_amount=1200,
				accrued_eos_balance=accrued,
				settlement_amount=1200 if not accrued else 1200 - accrued,
			)
			original_inputs = vars(doc).copy()
			with self.subTest(accrued=accrued), patch.object(
				eosb_calculation.frappe, "get_all", return_value=[]
			):
				eosb_calculation.EOSBCalculation.get_full_and_final_sources(doc)
				self.assertEqual(vars(doc), original_inputs)

	def test_installed_settlement_components_are_returned_without_duplicate_calculation(self):
		payables = [
			{
				"component": "Leave Encashment",
				"reference_document_type": "Leave Encashment",
				"reference_document": "HR-ENC-1",
				"amount": 700,
			},
			{
				"component": "Salary Slip",
				"reference_document_type": "Salary Slip",
				"reference_document": "SAL-SLIP-1",
				"amount": 2000,
			},
		]
		receivables = [
			{
				"component": "Employee Advance",
				"reference_document_type": "Employee Advance",
				"reference_document": "HR-ADV-1",
				"amount": 300,
			},
			{
				"component": "Loan",
				"reference_document_type": "Loan",
				"reference_document": "LOAN-1",
				"amount": 400,
			},
			{
				"component": "Other Deduction",
				"reference_document_type": None,
				"reference_document": None,
				"amount": 50,
			},
		]
		assets = [
			{
				"reference": "MAT-MOVE-1",
				"action": "Recover Cost",
				"cost": 100,
			}
		]
		with patch.object(
			eosb_calculation.frappe,
			"get_all",
			side_effect=[[{"name": "HR-FNF-1"}], payables, receivables, assets],
		):
			result = eosb_calculation.EOSBCalculation.get_full_and_final_sources(
				SimpleNamespace(employee="EMP-1")
			)

		self.assertEqual(result[0]["payables"], payables)
		self.assertEqual(result[0]["receivables"], receivables)
		self.assertEqual(result[0]["assets_allocated"], assets)
		self.assertNotIn("net_settlement", result[0])

	def test_settlement_overview_reuses_standard_asset_detection_and_paid_advances(self):
		standard_statement = SimpleNamespace(
			get_assets_movement=MagicMock(
				return_value=[{"reference": "MOV-1", "asset_name": "Laptop"}]
			)
		)
		fnf_sources = [{"name": "HR-FNF-1"}]
		advances = [{"name": "ADV-1", "recoverable_amount": 450}]
		doc = SimpleNamespace(
			employee="EMP-1",
			company="Company A",
			date_of_joining="2020-01-01",
			relieving_date="2026-01-01",
			get_full_and_final_sources=MagicMock(return_value=fnf_sources),
			get_outstanding_employee_advances=MagicMock(return_value=advances),
		)
		with patch.object(
			eosb_calculation.frappe, "get_doc", return_value=standard_statement
		) as get_doc:
			result = self.call_unwrapped(
				eosb_calculation.EOSBCalculation.get_settlement_overview, doc
			)

		self.assertEqual(result["full_and_final_statements"], ["HR-FNF-1"])
		self.assertEqual(
			result["outstanding_employee_advances"],
			[{"name": "ADV-1", "recoverable_amount": 450}],
		)
		self.assertEqual(result["assigned_assets"][0]["asset_name"], "Laptop")
		standard_statement.get_assets_movement.assert_called_once_with()
		get_doc.assert_called_once_with(
			{
				"doctype": "Full and Final Statement",
				"employee": "EMP-1",
				"company": "Company A",
				"date_of_joining": "2020-01-01",
				"relieving_date": "2026-01-01",
			}
		)
	def test_full_and_final_read_contract_has_no_write_or_lifecycle_calls(self):
		doc = SimpleNamespace(employee="EMP-1", final_eos_amount=1200, settlement_amount=900)
		original_inputs = vars(doc).copy()
		with patch.object(
			eosb_calculation.frappe, "get_all", return_value=[]
		), patch.object(eosb_calculation.frappe, "new_doc") as new_doc, patch.object(
			eosb_calculation.frappe, "get_doc"
		) as get_doc:
			self.assertEqual(eosb_calculation.EOSBCalculation.get_full_and_final_sources(doc), [])

		new_doc.assert_not_called()
		get_doc.assert_not_called()
		self.assertEqual(vars(doc), original_inputs)

	def test_no_submitted_salary_slip_does_not_block_contractual_wage(self):
		fake_db = MagicMock()
		fake_db.get_value.return_value = None
		doc = SimpleNamespace(
			employee="EMP-1",
			last_salary_slip="old",
			service_years=3,
			reason_for_termination="Resignation",
			get_eos_salary=lambda: 1000,
			calculate_gross_eos=lambda salary, years: eosb_calculation.EOSBCalculation.calculate_gross_eos(
				None, salary, years
			),
			get_entitlement_percentage=lambda: eosb_calculation.EOSBCalculation.get_entitlement_percentage(doc),
			resolve_accrued_eos_balance=lambda: 0,
			calculate_adjustment=lambda: eosb_calculation.EOSBCalculation.calculate_adjustment(doc),
		)
		with patch.object(eosb_calculation.frappe, "db", fake_db):
			eosb_calculation.EOSBCalculation.fetch_last_salary_slip(doc)
		self.assertIsNone(doc.last_salary_slip)
		eosb_calculation.EOSBCalculation.calculate_eosb(doc)
		self.assertEqual(doc.eos_salary, 1000)
		fake_db.get_value.assert_called_once_with(
			"Salary Slip",
			{"employee": "EMP-1", "docstatus": 1},
			"name",
			order_by="end_date desc",
		)

	def test_submitted_salary_slip_is_selected_and_existing_calculation_continues(self):
		fake_db = MagicMock()
		fake_db.get_value.return_value = "SAL-SLIP-1"
		doc = SimpleNamespace(
			employee="EMP-1",
			last_salary_slip=None,
			service_years=3,
			reason_for_termination="Resignation",
			accrued_eos_balance=100,
			get_eos_salary=lambda: 1000,
			calculate_gross_eos=lambda salary, years: eosb_calculation.EOSBCalculation.calculate_gross_eos(
				None, salary, years
			),
			get_entitlement_percentage=lambda: eosb_calculation.EOSBCalculation.get_entitlement_percentage(
				doc
			),
			resolve_accrued_eos_balance=lambda: 100,
			calculate_adjustment=lambda: eosb_calculation.EOSBCalculation.calculate_adjustment(doc),
		)
		with patch.object(eosb_calculation.frappe, "db", fake_db):
			eosb_calculation.EOSBCalculation.fetch_last_salary_slip(doc)
		eosb_calculation.EOSBCalculation.calculate_eosb(doc)

		self.assertEqual(doc.last_salary_slip, "SAL-SLIP-1")
		self.assertEqual(doc.final_eos_amount, 499.95)
		self.assertEqual(doc.adjustment_amount, 399.95)

	def test_malformed_eos_salary_result_is_rejected_before_result_mutation(self):
		for eos_salary in (None, "not-a-number", float("nan"), float("inf"), True):
			calculate_gross_eos = MagicMock()
			doc = SimpleNamespace(
				employee="EMP-1",
				last_salary_slip="SAL-SLIP-1",
				service_years=3,
				reason_for_termination="Resignation",
				eos_salary="unchanged",
				gross_eos_amount="unchanged",
				get_eos_salary=lambda: eos_salary,
				calculate_gross_eos=calculate_gross_eos,
			)
			with self.subTest(eos_salary=eos_salary), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.calculate_eosb(doc)

			self.assertIn("Contractual EOSB wage", throw.call_args.args[0])
			self.assertIn("finite numeric value", throw.call_args.args[0])
			self.assertEqual(doc.eos_salary, "unchanged")
			self.assertEqual(doc.gross_eos_amount, "unchanged")
			calculate_gross_eos.assert_not_called()

	def test_malformed_service_years_is_rejected_before_result_mutation(self):
		for service_years in ("not-a-number", float("nan"), float("inf"), True):
			calculate_gross_eos = MagicMock()
			doc = SimpleNamespace(
				employee="EMP-1",
				last_salary_slip="SAL-SLIP-1",
				service_years=service_years,
				reason_for_termination="Resignation",
				eos_salary="unchanged",
				gross_eos_amount="unchanged",
				get_eos_salary=lambda: 1000,
				calculate_gross_eos=calculate_gross_eos,
			)
			with self.subTest(service_years=service_years), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.calculate_eosb(doc)

			self.assertIn("Service Years", throw.call_args.args[0])
			self.assertIn("finite numeric value", throw.call_args.args[0])
			self.assertEqual(doc.eos_salary, "unchanged")
			self.assertEqual(doc.gross_eos_amount, "unchanged")
			calculate_gross_eos.assert_not_called()

	def test_none_service_years_preserves_zero_service_calculation(self):
		calculate_gross_eos = MagicMock(return_value=0)
		doc = SimpleNamespace(
			employee="EMP-1",
			last_salary_slip="SAL-SLIP-1",
			service_years=None,
			reason_for_termination="Resignation",
			get_eos_salary=lambda: 1000,
			calculate_gross_eos=calculate_gross_eos,
			get_entitlement_percentage=lambda: 100,
			resolve_accrued_eos_balance=lambda: 0,
			calculate_adjustment=lambda: None,
		)

		eosb_calculation.EOSBCalculation.calculate_eosb(doc)

		calculate_gross_eos.assert_called_once_with(1000, 0)
		self.assertEqual(doc.final_eos_amount, 0)

	def test_malformed_gross_eos_result_is_rejected_before_dependent_mutation(self):
		for gross_amount in (None, "not-a-number", float("nan"), float("inf"), True):
			get_entitlement_percentage = MagicMock()
			doc = SimpleNamespace(
				employee="EMP-1",
				last_salary_slip="SAL-SLIP-1",
				service_years=3,
				reason_for_termination="Resignation",
				eos_salary="unchanged",
				gross_eos_amount="unchanged",
				eosb_entitlement_percentage="unchanged",
				get_eos_salary=lambda: 1000,
				calculate_gross_eos=lambda _salary, _years: gross_amount,
				get_entitlement_percentage=get_entitlement_percentage,
			)
			with self.subTest(gross_amount=gross_amount), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.calculate_eosb(doc)

			self.assertIn("Gross EOS Amount", throw.call_args.args[0])
			self.assertIn("finite numeric value", throw.call_args.args[0])
			self.assertEqual(doc.eos_salary, 1000)
			self.assertEqual(doc.gross_eos_amount, "unchanged")
			self.assertEqual(doc.eosb_entitlement_percentage, "unchanged")
			get_entitlement_percentage.assert_not_called()

	def test_malformed_entitlement_result_is_rejected_before_dependent_mutation(self):
		for entitlement in (None, "not-a-number", float("nan"), float("inf"), True):
			calculate_adjustment = MagicMock()
			doc = SimpleNamespace(
				employee="EMP-1",
				last_salary_slip="SAL-SLIP-1",
				service_years=3,
				reason_for_termination="Resignation",
				eosb_entitlement_percentage="unchanged",
				final_eos_amount="unchanged",
				calculated_eos_amount="unchanged",
				get_eos_salary=lambda: 1000,
				calculate_gross_eos=lambda _salary, _years: 1500,
				get_entitlement_percentage=lambda: entitlement,
				calculate_adjustment=calculate_adjustment,
			)
			with self.subTest(entitlement=entitlement), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.calculate_eosb(doc)

			self.assertIn("EOSB Entitlement Percentage", throw.call_args.args[0])
			self.assertIn("finite numeric value", throw.call_args.args[0])
			self.assertEqual(doc.eosb_entitlement_percentage, "unchanged")
			self.assertEqual(doc.final_eos_amount, "unchanged")
			self.assertEqual(doc.calculated_eos_amount, "unchanged")
			calculate_adjustment.assert_not_called()

	def test_out_of_range_entitlement_is_rejected_before_dependent_mutation(self):
		for entitlement in (-0.01, 100.01):
			calculate_adjustment = MagicMock()
			doc = SimpleNamespace(
				employee="EMP-1",
				last_salary_slip="SAL-SLIP-1",
				service_years=3,
				reason_for_termination="Resignation",
				final_eos_amount="unchanged",
				calculated_eos_amount="unchanged",
				get_eos_salary=lambda: 1000,
				calculate_gross_eos=lambda _salary, _years: 1500,
				get_entitlement_percentage=lambda: entitlement,
				calculate_adjustment=calculate_adjustment,
			)
			with self.subTest(entitlement=entitlement), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.calculate_eosb(doc)

			self.assertIn("EOSB Entitlement Percentage", throw.call_args.args[0])
			self.assertIn("between 0 and 100", throw.call_args.args[0])
			self.assertEqual(doc.final_eos_amount, "unchanged")
			self.assertEqual(doc.calculated_eos_amount, "unchanged")
			calculate_adjustment.assert_not_called()

	def test_full_rounding_pipeline_preserves_current_operation_order(self):
		doc = SimpleNamespace(
			employee="EMP-1",
			last_salary_slip="SAL-SLIP-1",
			service_years=3.333,
			reason_for_termination="Resignation",
			accrued_eos_balance=100.005,
			get_eos_salary=lambda: 1250.01,
			calculate_gross_eos=lambda salary, years: eosb_calculation.EOSBCalculation.calculate_gross_eos(
				None, salary, years
			),
			get_entitlement_percentage=lambda: eosb_calculation.EOSBCalculation.get_entitlement_percentage(
				doc
			),
			resolve_accrued_eos_balance=lambda: 100.005,
			calculate_adjustment=lambda: eosb_calculation.EOSBCalculation.calculate_adjustment(doc),
		)
		eosb_calculation.EOSBCalculation.calculate_eosb(doc)
		self.assertEqual(doc.eos_salary, 1250.01)
		self.assertEqual(doc.gross_eos_amount, 2083.14)
		self.assertEqual(doc.eosb_entitlement_percentage, 33.33)
		self.assertEqual(doc.final_eos_amount, 694.31)
		self.assertEqual(doc.adjustment_amount, 594.3)
		self.assertEqual(doc.settlement_amount, 694.31)

	def test_repeated_calculation_with_same_inputs_is_deterministic(self):
		doc = SimpleNamespace(
			employee="EMP-1",
			last_salary_slip="SAL-SLIP-1",
			date_of_joining="2022-01-01",
			relieving_date="2025-05-01",
			reason_for_termination="Resignation",
			accrued_eos_balance=100.005,
			get_eos_salary=lambda: 1250.01,
			calculate_gross_eos=lambda salary, years: eosb_calculation.EOSBCalculation.calculate_gross_eos(
				None, salary, years
			),
			get_entitlement_percentage=lambda: eosb_calculation.EOSBCalculation.get_entitlement_percentage(
				doc
			),
			resolve_accrued_eos_balance=lambda: 100.005,
			calculate_adjustment=lambda: eosb_calculation.EOSBCalculation.calculate_adjustment(doc),
		)
		results = []
		for _repeat in range(2):
			eosb_calculation.EOSBCalculation.calculate_service_period(doc)
			eosb_calculation.EOSBCalculation.calculate_eosb(doc)
			results.append(
				(
					doc.service_years,
					doc.eos_salary,
					doc.gross_eos_amount,
					doc.final_eos_amount,
					doc.adjustment_amount,
					doc.settlement_amount,
				)
			)

		self.assertEqual(results[0], results[1])

	def test_calculate_eosb_assigns_non_persisted_calculated_amount(self):
		doc = SimpleNamespace(
			employee="EMP-1",
			last_salary_slip="SAL-SLIP-1",
			service_years=3,
			reason_for_termination="Resignation",
			accrued_eos_balance=100,
			get_eos_salary=lambda: 1000,
			calculate_gross_eos=lambda salary, years: eosb_calculation.EOSBCalculation.calculate_gross_eos(None, salary, years),
			get_entitlement_percentage=lambda: eosb_calculation.EOSBCalculation.get_entitlement_percentage(doc),
			resolve_accrued_eos_balance=lambda: 100,
			calculate_adjustment=lambda: eosb_calculation.EOSBCalculation.calculate_adjustment(doc),
		)
		eosb_calculation.EOSBCalculation.calculate_eosb(doc)
		self.assertEqual(doc.final_eos_amount, 499.95)
		self.assertEqual(doc.calculated_eos_amount, 499.95)
		self.assertEqual(doc.adjustment_amount, 399.95)
		self.assertIn("Final EOS: 499.95", doc.eos_formula_details)

		metadata = json.loads(Path(__file__).with_name("eosb_calculation.json").read_text())
		self.assertNotIn("calculated_eos_amount", {field["fieldname"] for field in metadata["fields"]})

	def test_eosb_metadata_exposes_explicit_fnf_link_and_corrected_payable_semantics(self):
		metadata = json.loads(Path(__file__).with_name("eosb_calculation.json").read_text())
		fields = {field["fieldname"]: field for field in metadata["fields"]}
		self.assertEqual(fields["full_and_final_statement"]["options"], "Full and Final Statement")
		self.assertEqual(fields["settlement_amount"]["label"], "FnF EOSB Payable")
		self.assertEqual(
			fields["workflow_status"]["options"],
			"Draft\nCalculated\nApproved\nSynced to FnF",
		)

	def test_sync_approved_eosb_to_draft_fnf_uses_final_amount_not_accrual_or_adjustment(self):
		statement = FakeFullAndFinal()
		doc = self.make_sync_doc(statement, final_eos_amount=12000)
		doc.accrued_eos_balance = 3000
		doc.adjustment_amount = 9000
		settings = SimpleNamespace(eos_liability_account="EOS Liability - A")
		with patch.object(eosb_calculation.frappe, "get_single", return_value=settings):
			result = self.call_unwrapped(
				eosb_calculation.EOSBCalculation.sync_eosb_to_full_and_final, doc
			)

		self.assertEqual(result, "FNF-1")
		self.assertEqual(len(statement.payables), 1)
		payable = statement.payables[0]
		self.assertEqual(payable.component, "Gratuity")
		self.assertEqual(payable.reference_document_type, "EOSB Calculation")
		self.assertEqual(payable.reference_document, "EOSB-1")
		self.assertEqual(payable.account, "EOS Liability - A")
		self.assertEqual(payable.amount, 12000)
		self.assertEqual(payable.status, "Settled")
		self.assertEqual(payable.paid_via_salary_slip, 0)
		statement.save.assert_called_once_with()
		self.assertEqual(doc.workflow_status, "Synced to FnF")

	def test_sync_reuses_placeholder_and_is_idempotent(self):
		placeholder = SimpleNamespace(
			component="Gratuity", reference_document_type="Gratuity",
			reference_document=None, account=None, amount=None, status="Unsettled",
			paid_via_salary_slip=0, remark=None,
		)
		statement = FakeFullAndFinal([placeholder])
		doc = self.make_sync_doc(statement)
		settings = SimpleNamespace(eos_liability_account="EOS Liability - A")
		with patch.object(eosb_calculation.frappe, "get_single", return_value=settings):
			for _repeat in range(3):
				self.call_unwrapped(
					eosb_calculation.EOSBCalculation.sync_eosb_to_full_and_final, doc
				)

		self.assertEqual(len(statement.payables), 1)
		self.assertIs(statement.payables[0], placeholder)
		self.assertEqual(placeholder.amount, 12000)
		self.assertEqual(statement.save.call_count, 3)

	def test_sync_updates_existing_eosb_payable_when_amount_changes_before_fnf_submission(self):
		payable = SimpleNamespace(
			component="Gratuity", reference_document_type="EOSB Calculation",
			reference_document="EOSB-1", account="Old", amount=10000,
			status="Settled", paid_via_salary_slip=0, remark="Old",
		)
		statement = FakeFullAndFinal([payable])
		doc = self.make_sync_doc(statement, state="Synced to FnF", final_eos_amount=12500)
		settings = SimpleNamespace(eos_liability_account="EOS Liability - A")
		with patch.object(eosb_calculation.frappe, "get_single", return_value=settings):
			self.call_unwrapped(
				eosb_calculation.EOSBCalculation.sync_eosb_to_full_and_final, doc
			)

		self.assertEqual(len(statement.payables), 1)
		self.assertEqual(payable.amount, 12500)
		self.assertEqual(payable.account, "EOS Liability - A")

	def test_outstanding_employee_advances_use_standard_recoverable_formula_and_scope(self):
		rows = [
			{
				"name": "ADV-PAID", "employee": "EMP-1", "company": "Company A",
				"docstatus": 1, "advance_account": "Advance - A", "paid_amount": Decimal("1000"),
				"claimed_amount": Decimal("250"), "return_amount": Decimal("100"),
			},
			{
				"name": "ADV-ZERO", "employee": "EMP-1", "company": "Company A",
				"docstatus": 1, "advance_account": "Advance - A", "paid_amount": 500,
				"claimed_amount": 400, "return_amount": 100,
			},
		]
		doc = SimpleNamespace(
			employee="EMP-1", company="Company A", validate_eosb_account=MagicMock()
		)
		with patch.object(
			eosb_calculation.frappe, "get_all", return_value=rows
		) as get_all, patch.object(eosb_calculation, "_", side_effect=lambda message: message):
			result = eosb_calculation.EOSBCalculation.get_outstanding_employee_advances(doc)

		self.assertEqual(
			[(row["name"], row["recoverable_amount"]) for row in result],
			[("ADV-PAID", Decimal("650"))],
		)
		get_all.assert_called_once_with(
			"Employee Advance",
			filters={"employee": "EMP-1", "company": "Company A", "docstatus": 1},
			fields=eosb_calculation.EMPLOYEE_ADVANCE_FIELDS,
			order_by="posting_date, creation, name",
		)
		doc.validate_eosb_account.assert_called_once_with(
			"Advance - A", "Asset", "Employee Advance ADV-PAID Account"
		)

	def test_employee_advance_receivables_reuse_placeholder_update_and_preserve_other_rows(self):
		placeholder = SimpleNamespace(
			component="Employee Advance", reference_document_type="Employee Advance",
			reference_document=None, account=None, amount=None, status="Unsettled",
			remark=None, paid_via_salary_slip=0,
		)
		existing = SimpleNamespace(
			component="Employee Advance", reference_document_type="Employee Advance",
			reference_document="ADV-2", account="Old", amount=1, status="Unsettled",
			remark="Old", paid_via_salary_slip=1,
		)
		other = SimpleNamespace(
			component="Loan", reference_document_type="Employee Loan",
			reference_document="LOAN-1", account="Loan - A", amount=90,
			status="Settled", remark=None, paid_via_salary_slip=0,
		)
		statement = FakeFullAndFinal(receivables=[placeholder, existing, other])
		advances = [
			{"name": "ADV-1", "advance_account": "Advance - A", "recoverable_amount": 650},
			{"name": "ADV-2", "advance_account": "Advance - A", "recoverable_amount": 300},
		]
		doc = SimpleNamespace(get_outstanding_employee_advances=MagicMock(return_value=advances))

		for _repeat in range(2):
			eosb_calculation.EOSBCalculation.synchronize_employee_advance_receivables(doc, statement)

		self.assertEqual(len(statement.receivables), 3)
		self.assertIn(other, statement.receivables)
		self.assertEqual(placeholder.reference_document, "ADV-1")
		self.assertEqual(placeholder.amount, 650)
		self.assertEqual(existing.amount, 300)
		self.assertEqual(existing.status, "Settled")
		self.assertEqual(existing.paid_via_salary_slip, 0)

	def test_fnf_save_failure_restores_advance_receivables_atomically(self):
		payable = SimpleNamespace(
			component="Gratuity", reference_document_type="EOSB Calculation",
			reference_document="EOSB-1", account="Old Liability", amount=100,
			status="Settled", remark="Old", paid_via_salary_slip=0,
		)
		receivable = SimpleNamespace(
			component="Employee Advance", reference_document_type="Employee Advance",
			reference_document=None, account=None, amount=None, status="Unsettled",
			remark=None, paid_via_salary_slip=0,
		)
		statement = FakeFullAndFinal(payables=[payable], receivables=[receivable])
		statement.save.side_effect = RuntimeError("save failed")
		doc = self.make_sync_doc(statement)
		doc.get_outstanding_employee_advances = MagicMock(return_value=[
			{"name": "ADV-1", "advance_account": "Advance - A", "recoverable_amount": 500}
		])
		doc.synchronize_employee_advance_receivables = lambda source: (
			eosb_calculation.EOSBCalculation.synchronize_employee_advance_receivables(doc, source)
		)
		original_payable = vars(payable).copy()
		original_receivable = vars(receivable).copy()
		settings = SimpleNamespace(eos_liability_account="EOS Liability - A")

		with patch.object(eosb_calculation.frappe, "get_single", return_value=settings):
			with self.assertRaisesRegex(RuntimeError, "save failed"):
				self.call_unwrapped(eosb_calculation.EOSBCalculation.sync_eosb_to_full_and_final, doc)

		self.assertEqual(vars(payable), original_payable)
		self.assertEqual(vars(receivable), original_receivable)
		self.assertEqual(statement.receivables, [receivable])
		self.assertEqual(doc.workflow_status, "Approved")

	def test_sync_rejects_unapproved_submitted_cancelled_and_duplicate_sources(self):
		settings = SimpleNamespace(eos_liability_account="EOS Liability - A")
		cases = (
			("Calculated", FakeFullAndFinal(), "Approve"),
			("Approved", FakeFullAndFinal(docstatus=1), "submitted"),
			("Approved", FakeFullAndFinal(docstatus=2), "cancelled"),
		)
		for state, statement, expected in cases:
			doc = self.make_sync_doc(statement, state=state)
			if statement.docstatus == 2:
				doc.get_linked_full_and_final = lambda source=statement, **_kwargs: eosb_calculation.EOSBCalculation.get_linked_full_and_final(
					SimpleNamespace(
						full_and_final_statement=source.name, employee="EMP-1", company="Company A"
					)
				)
			with self.subTest(state=state, docstatus=statement.docstatus), patch.object(
				eosb_calculation.frappe, "get_single", return_value=settings
			), patch.object(
				eosb_calculation.frappe, "get_doc", return_value=statement
			), patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					self.call_unwrapped(
						eosb_calculation.EOSBCalculation.sync_eosb_to_full_and_final, doc
					)
			self.assertIn(expected, throw.call_args.args[0])
			statement.save.assert_not_called()

		duplicate = SimpleNamespace(reference_document_type="EOSB Calculation", reference_document="EOSB-1")
		statement = FakeFullAndFinal([duplicate, duplicate])
		doc = self.make_sync_doc(statement)
		with patch.object(eosb_calculation.frappe, "get_single", return_value=settings), patch.object(
			eosb_calculation, "_", side_effect=lambda message: message
		), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError) as throw:
			with self.assertRaises(RuntimeError):
				self.call_unwrapped(
					eosb_calculation.EOSBCalculation.sync_eosb_to_full_and_final, doc
				)
		self.assertIn("duplicate EOSB payable", throw.call_args.args[0])

	def test_linked_fnf_rejects_missing_stale_cross_employee_and_cross_company(self):
		doc = SimpleNamespace(
			full_and_final_statement=None, employee="EMP-1", company="Company A"
		)
		with patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw:
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.get_linked_full_and_final(doc)
		self.assertIn("Select a Full and Final Statement", throw.call_args.args[0])

		doc.full_and_final_statement = "FNF-MISSING"
		with patch.object(
			eosb_calculation.frappe, "get_doc", side_effect=eosb_calculation.frappe.DoesNotExistError
		), patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw:
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.get_linked_full_and_final(doc)
		self.assertIn("no longer exists", throw.call_args.args[0])

		for statement, expected in (
			(FakeFullAndFinal(employee="EMP-2"), "employee EMP-2"),
			(FakeFullAndFinal(company="Company B"), "company Company B"),
		):
			with self.subTest(expected=expected), patch.object(
				eosb_calculation.frappe, "get_doc", return_value=statement
			), patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.get_linked_full_and_final(doc)
			self.assertIn(expected, throw.call_args.args[0])

	def test_sync_rejects_competing_standard_gratuity_and_restores_failed_update(self):
		payable = SimpleNamespace(
			component="Gratuity", reference_document_type="Gratuity",
			reference_document="GRA-1", account="Old", amount=10000,
			status="Settled", paid_via_salary_slip=0, remark="Old",
		)
		statement = FakeFullAndFinal([payable])
		doc = self.make_sync_doc(statement)
		settings = SimpleNamespace(eos_liability_account="EOS Liability - A")
		with patch.object(eosb_calculation.frappe, "get_single", return_value=settings), patch.object(
			eosb_calculation, "_", side_effect=lambda message: message
		), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError) as throw:
			with self.assertRaises(RuntimeError):
				self.call_unwrapped(
					eosb_calculation.EOSBCalculation.sync_eosb_to_full_and_final, doc
				)
		self.assertIn("linked standard Gratuity", throw.call_args.args[0])

		payable.reference_document_type = "EOSB Calculation"
		payable.reference_document = "EOSB-1"
		original = vars(payable).copy()
		statement.save.side_effect = RuntimeError("save failed")
		with patch.object(eosb_calculation.frappe, "get_single", return_value=settings):
			with self.assertRaisesRegex(RuntimeError, "save failed"):
				self.call_unwrapped(
					eosb_calculation.EOSBCalculation.sync_eosb_to_full_and_final, doc
				)
		self.assertEqual(vars(payable), original)
		self.assertEqual(doc.workflow_status, "Approved")

	def test_approved_financial_values_are_frozen_until_controlled_reset(self):
		previous = SimpleNamespace(workflow_status="Approved")
		current = SimpleNamespace(flags=SimpleNamespace(), workflow_status="Approved")
		for fieldname in eosb_calculation.EOSB_FINANCIAL_FIELDS:
			setattr(previous, fieldname, 100)
			setattr(current, fieldname, 100)
		self.assertIsNone(
			eosb_calculation.EOSBCalculation.validate_approved_financial_values(current, previous)
		)

		current.final_eos_amount = 101
		with patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw:
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.validate_approved_financial_values(current, previous)
		self.assertIn("final_eos_amount", throw.call_args.args[0])

		current.flags.eosb_lifecycle_action = "reset"
		self.assertIsNone(
			eosb_calculation.EOSBCalculation.validate_approved_financial_values(current, previous)
		)
		current.final_eos_amount = 100

		previous.workflow_status = "Synced to FnF"
		previous.full_and_final_statement = "FNF-1"
		current.flags = SimpleNamespace()
		current.full_and_final_statement = "FNF-2"
		with patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw:
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.validate_approved_financial_values(current, previous)
		self.assertIn("full_and_final_statement", throw.call_args.args[0])

	def test_approval_recalculates_then_creates_one_true_up_je(self):
		doc = SimpleNamespace(
			name="EOSB-1",
			workflow_status="Calculated",
			flags=SimpleNamespace(),
			journal_entry=None,
			is_new=lambda: False,
			save=MagicMock(),
			create_final_true_up_journal_entry=MagicMock(return_value="JV-1"),
		)
		fake_db = MagicMock()
		fake_db.get_value.return_value = SimpleNamespace(
			workflow_status="Calculated", journal_entry=None
		)
		with patch.object(eosb_calculation.frappe, "db", fake_db):
			result = self.call_unwrapped(eosb_calculation.EOSBCalculation.approve_eosb, doc)

		self.assertEqual(result, None)
		self.assertEqual(doc.workflow_status, "Approved")
		self.assertEqual(doc.flags.eosb_lifecycle_action, "approve")
		self.assertEqual(doc.save.call_count, 2)
		doc.create_final_true_up_journal_entry.assert_called_once_with()
		fake_db.get_value.assert_called_once_with(
			"EOSB Calculation",
			"EOSB-1",
			["workflow_status", "journal_entry"],
			as_dict=True,
			for_update=True,
		)

	def test_concurrent_approval_reuses_identity_locked_true_up_je(self):
		doc = SimpleNamespace(
			name="EOSB-1", workflow_status="Calculated", flags=SimpleNamespace(),
			journal_entry=None, is_new=lambda: False, save=MagicMock(),
			create_final_true_up_journal_entry=MagicMock(),
		)
		fake_db = MagicMock()
		fake_db.get_value.return_value = SimpleNamespace(
			workflow_status="Approved", journal_entry="JV-EXISTING"
		)
		with patch.object(eosb_calculation.frappe, "db", fake_db):
			result = self.call_unwrapped(eosb_calculation.EOSBCalculation.approve_eosb, doc)

		self.assertEqual(result, "JV-EXISTING")
		self.assertEqual(doc.journal_entry, "JV-EXISTING")
		doc.create_final_true_up_journal_entry.assert_not_called()
		doc.save.assert_not_called()

	def test_lifecycle_rejects_direct_approval_and_allows_explicit_transitions(self):
		for previous_state, state, action, allowed in (
			("Calculated", "Approved", None, False),
			("Calculated", "Approved", "approve", True),
			("Approved", "Synced to FnF", "sync", True),
			("Approved", "Calculated", "reset", True),
		):
			previous = SimpleNamespace(workflow_status=previous_state)
			doc = SimpleNamespace(
				workflow_status=state,
				flags=SimpleNamespace(eosb_lifecycle_action=action),
				get_doc_before_save=lambda source=previous: source,
			)
			with self.subTest(previous=previous_state, state=state, action=action), patch.object(
				eosb_calculation, "_", side_effect=lambda message: message
			), patch.object(eosb_calculation.frappe, "throw", side_effect=RuntimeError):
				if allowed:
					self.assertIs(
						eosb_calculation.EOSBCalculation.validate_lifecycle(doc), previous
					)
				else:
					with self.assertRaises(RuntimeError):
						eosb_calculation.EOSBCalculation.validate_lifecycle(doc)

	def test_reset_approval_requires_linked_je_to_be_cancelled(self):
		for docstatus in (0, 1):
			doc = SimpleNamespace(
				workflow_status="Approved", journal_entry="JV-1", flags=SimpleNamespace(),
			)
			with self.subTest(docstatus=docstatus), patch.object(
				eosb_calculation.frappe, "get_doc", return_value=SimpleNamespace(docstatus=docstatus)
			), patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			):
				with self.assertRaises(RuntimeError):
					self.call_unwrapped(eosb_calculation.EOSBCalculation.reset_approval, doc)

	def test_reset_approval_after_je_cancellation_unlinks_and_recalculates(self):
		doc = SimpleNamespace(
			workflow_status="Approved", journal_entry="JV-1", flags=SimpleNamespace(),
			get_linked_full_and_final=MagicMock(return_value=None), save=MagicMock(),
		)
		with patch.object(
			eosb_calculation.frappe, "get_doc", return_value=SimpleNamespace(docstatus=2)
		):
			self.call_unwrapped(eosb_calculation.EOSBCalculation.reset_approval, doc)
		self.assertIsNone(doc.journal_entry)
		self.assertEqual(doc.workflow_status, "Calculated")
		self.assertEqual(doc.flags.eosb_lifecycle_action, "reset")
		doc.save.assert_called_once_with()

	def test_reset_approval_does_not_mutate_submitted_fnf(self):
		statement = SimpleNamespace(name="FNF-1", docstatus=1)
		doc = SimpleNamespace(
			workflow_status="Synced to FnF", journal_entry=None, flags=SimpleNamespace(),
			get_linked_full_and_final=MagicMock(return_value=statement),
		)
		with patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		):
			with self.assertRaises(RuntimeError):
				self.call_unwrapped(eosb_calculation.EOSBCalculation.reset_approval, doc)

	def test_true_up_je_positive_negative_directions_and_auto_submit(self):
		for adjustment, auto_submit, debit, credit in (
			(9000, 0, "EOS Expense - A", "EOS Liability - A"),
			(-2000, 1, "EOS Liability - A", "EOS Expense - A"),
		):
			journal_entry = FakeJournalEntry()
			settings = SimpleNamespace(
				auto_create_journal_entry=1,
				auto_submit_journal_entry=auto_submit,
				eos_expense_account="EOS Expense - A",
				eos_liability_account="EOS Liability - A",
				journal_entry_remark="EOSB {eosb_calculation} - {employee}",
			)
			doc = SimpleNamespace(
				name="EOSB-1", employee="EMP-1", company="Company A",
				relieving_date="2025-01-31", adjustment_amount=adjustment,
				journal_entry=None,
				validate_eosb_account=MagicMock(),
				resolve_employee_cost_center=MagicMock(return_value="Payroll - A"),
			)
			with self.subTest(adjustment=adjustment), patch.object(
				eosb_calculation.frappe, "get_single", return_value=settings
			), patch.object(eosb_calculation.frappe, "new_doc", return_value=journal_entry):
				result = eosb_calculation.EOSBCalculation.create_final_true_up_journal_entry(doc)

			self.assertEqual(result, "JV-TRUE-UP-1")
			self.assertEqual(doc.journal_entry, "JV-TRUE-UP-1")
			self.assertEqual(journal_entry.accounts[0].account, debit)
			self.assertEqual(journal_entry.accounts[0].debit_in_account_currency, abs(adjustment))
			self.assertEqual(journal_entry.accounts[1].account, credit)
			self.assertEqual(journal_entry.accounts[1].credit_in_account_currency, abs(adjustment))
			expense_row = next(row for row in journal_entry.accounts if row.account == "EOS Expense - A")
			liability_row = next(row for row in journal_entry.accounts if row.account == "EOS Liability - A")
			self.assertEqual(expense_row.cost_center, "Payroll - A")
			self.assertIsNone(getattr(liability_row, "cost_center", None))
			journal_entry.insert.assert_called_once_with()
			if auto_submit:
				journal_entry.submit.assert_called_once_with()
			else:
				journal_entry.submit.assert_not_called()

	def test_true_up_auto_create_off_zero_and_existing_je_create_nothing(self):
		base = dict(
			name="EOSB-1", employee="EMP-1", company="Company A",
			relieving_date="2025-01-31", validate_eosb_account=MagicMock(),
		)
		for label, adjustment, journal_entry, auto_create in (
			("off", 100, None, 0),
			("zero", 0, None, 1),
			("existing", 100, "JV-1", 1),
		):
			doc = SimpleNamespace(
				**base, adjustment_amount=adjustment, journal_entry=journal_entry
			)
			settings = SimpleNamespace(auto_create_journal_entry=auto_create)
			fake_db = MagicMock()
			fake_db.exists.return_value = True
			with self.subTest(label=label), patch.object(
				eosb_calculation.frappe, "get_single", return_value=settings
			), patch.object(eosb_calculation.frappe, "new_doc") as new_doc, patch.object(
				eosb_calculation.frappe, "db", fake_db
			):
				result = eosb_calculation.EOSBCalculation.create_final_true_up_journal_entry(doc)
			self.assertEqual(result, journal_entry)
			new_doc.assert_not_called()

	def test_eosb_account_validation_rejects_invalid_company_type_group_and_disabled(self):
		cases = (
			(SimpleNamespace(company="Company B", disabled=0, is_group=0, root_type="Expense"), "belongs to company"),
			(SimpleNamespace(company="Company A", disabled=1, is_group=0, root_type="Expense"), "disabled"),
			(SimpleNamespace(company="Company A", disabled=0, is_group=1, root_type="Expense"), "ledger account"),
			(SimpleNamespace(company="Company A", disabled=0, is_group=0, root_type="Liability"), "root type Expense"),
		)
		for account, expected in cases:
			doc = SimpleNamespace(company="Company A")
			with self.subTest(expected=expected), patch.object(
				eosb_calculation.frappe, "get_cached_doc", return_value=account
			), patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.validate_eosb_account(
						doc, "Account - A", "Expense", "EOS Expense Account"
					)
			self.assertIn(expected, throw.call_args.args[0])

	def test_employee_cost_center_resolution_is_direct_and_fail_closed(self):
		doc = SimpleNamespace(employee="EMP-1", company="Company A")
		employee = SimpleNamespace(name="EMP-1", company="Company A", payroll_cost_center="Payroll - A")
		cost_center = SimpleNamespace(company="Company A", disabled=0, is_group=0)
		with patch.object(
			eosb_calculation.frappe, "get_cached_doc", side_effect=[employee, cost_center]
		):
			self.assertEqual(
				eosb_calculation.EOSBCalculation.resolve_employee_cost_center(doc), "Payroll - A"
			)

		cross_company_employee = SimpleNamespace(
			name="EMP-1", company="Company B", payroll_cost_center="Payroll - A"
		)
		with patch.object(
			eosb_calculation.frappe, "get_cached_doc", return_value=cross_company_employee
		), patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
			eosb_calculation.frappe, "throw", side_effect=RuntimeError
		) as throw:
			with self.assertRaises(RuntimeError):
				eosb_calculation.EOSBCalculation.resolve_employee_cost_center(doc)
		self.assertIn("belongs to company", throw.call_args.args[0])

		for invalid_cost_center, expected in (
			(SimpleNamespace(company="Company B", disabled=0, is_group=0), "belongs to company"),
			(SimpleNamespace(company="Company A", disabled=1, is_group=0), "disabled"),
			(SimpleNamespace(company="Company A", disabled=0, is_group=1), "leaf Cost Center"),
		):
			with self.subTest(expected=expected), patch.object(
				eosb_calculation.frappe, "get_cached_doc", side_effect=[employee, invalid_cost_center]
			), patch.object(eosb_calculation, "_", side_effect=lambda message: message), patch.object(
				eosb_calculation.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					eosb_calculation.EOSBCalculation.resolve_employee_cost_center(doc)
			self.assertIn(expected, throw.call_args.args[0])

	def test_true_up_insert_failure_does_not_link_partial_je(self):
		journal_entry = FakeJournalEntry()
		journal_entry.insert.side_effect = RuntimeError("insert failed")
		settings = SimpleNamespace(
			auto_create_journal_entry=1, auto_submit_journal_entry=0,
			eos_expense_account="Expense", eos_liability_account="Liability",
			journal_entry_remark="EOSB {employee}",
		)
		doc = SimpleNamespace(
			name="EOSB-1", employee="EMP-1", company="Company A",
			relieving_date="2025-01-31", adjustment_amount=100,
			journal_entry=None, validate_eosb_account=MagicMock(),
			resolve_employee_cost_center=MagicMock(return_value="Payroll - A"),
		)
		with patch.object(
			eosb_calculation.frappe, "get_single", return_value=settings
		), patch.object(eosb_calculation.frappe, "new_doc", return_value=journal_entry):
			with self.assertRaisesRegex(RuntimeError, "insert failed"):
				eosb_calculation.EOSBCalculation.create_final_true_up_journal_entry(doc)
		self.assertIsNone(doc.journal_entry)


if __name__ == "__main__":
	unittest.main()
