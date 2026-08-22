# Copyright (c) 2026, Payroll Custom and Contributors
# See license.txt

import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from payroll_custom.payroll_custom.doctype.eosb_calculation import eosb_calculation
from payroll_custom.payroll_custom.doctype.eosb_settings import eosb_settings


class TestEOSBSettings(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.metadata = json.loads(Path(__file__).with_name("eosb_settings.json").read_text())
		cls.fields = {field["fieldname"]: field for field in cls.metadata["fields"]}

	def setUp(self):
		self.translation_patcher = patch.object(eosb_settings, "_", side_effect=lambda message: message)
		self.translation_patcher.start()

	def tearDown(self):
		self.translation_patcher.stop()

	def test_obsolete_policy_fields_are_removed_from_metadata(self):
		for fieldname in ("eos_basis", "service_days_per_month", "apply_resignation_rules"):
			with self.subTest(fieldname=fieldname):
				self.assertNotIn(fieldname, self.fields)
				self.assertNotIn(fieldname, self.metadata["field_order"])

		self.assertNotIn("section_break_policy", self.fields)
		self.assertNotIn("column_break_policy", self.fields)

	def test_metadata_has_compact_approved_layout(self):
		self.assertEqual(
			self.metadata["field_order"],
			[
				"section_break_general",
				"enable_eosb_processing",
				"section_break_calculation",
				"eosb_salary_components",
				"section_break_accounts",
				"auto_create_journal_entry",
				"auto_submit_journal_entry",
				"column_break_accounts",
				"eos_expense_account",
				"eos_liability_account",
				"journal_entry_remark",
			],
		)
		self.assertEqual(self.fields["section_break_general"]["label"], "General")
		self.assertEqual(self.fields["section_break_calculation"]["label"], "Salary Calculation")
		self.assertEqual(self.fields["section_break_accounts"]["label"], "Accounting")

	def test_salary_component_table_is_the_only_setting_read_by_salary_calculation(self):
		doc = SimpleNamespace(employee="EMP-001", company="Company A", relieving_date="2026-08-21")
		settings = SimpleNamespace(
			eosb_salary_components=[SimpleNamespace(salary_component="Basic", include_in_eosb=1)]
		)
		assignment = SimpleNamespace(name="SSA-1")
		structure = SimpleNamespace(name="STRUCT-1")
		with patch.object(
			eosb_calculation.frappe, "get_single", return_value=settings
		), patch.object(
			eosb_settings, "validate_salary_component", return_value="Basic"
		), patch.object(
			eosb_calculation, "_get_effective_salary_structure_assignment", return_value=assignment
		), patch.object(
			eosb_calculation, "_evaluate_contractual_salary_components",
			return_value=(structure, {"Basic": 1000}, 1000)
		):
			self.assertEqual(eosb_calculation.EOSBCalculation.get_eos_salary(doc), 1000)

	def test_service_period_and_entitlement_do_not_read_settings(self):
		doc = SimpleNamespace(
			date_of_joining="2024-01-01",
			relieving_date="2025-01-01",
			service_years=3,
			reason_for_termination="Resignation",
		)
		with patch.object(eosb_calculation.frappe, "get_single") as get_single:
			eosb_calculation.EOSBCalculation.calculate_service_period(doc)
			doc.service_years = 3
			self.assertEqual(eosb_calculation.EOSBCalculation.get_entitlement_percentage(doc), 33.33)
		get_single.assert_not_called()

	def test_salary_component_table_metadata(self):
		field = self.fields["eosb_salary_components"]
		self.assertEqual(field["fieldtype"], "Table")
		self.assertEqual(field["options"], "EOSB Salary Component")
		self.assertEqual(field["reqd"], 1)

	def test_settings_accepts_one_or_multiple_included_components(self):
		for components in (("Basic",), ("Basic", "Housing")):
			doc = SimpleNamespace(
				eosb_salary_components=[
					SimpleNamespace(idx=index, salary_component=component, include_in_eosb=1)
					for index, component in enumerate(components, 1)
				],
			)
			with self.subTest(components=components), patch.object(
				eosb_settings, "validate_salary_component", side_effect=list(components)
			):
				self.assertEqual(eosb_settings.validate_eosb_settings(doc), list(components))

	def test_settings_rejects_missing_or_empty_component_table(self):
		for settings in (SimpleNamespace(), SimpleNamespace(eosb_salary_components=[])):
			with self.subTest(settings=settings), patch.object(
				eosb_settings.frappe, "throw", side_effect=RuntimeError
			) as throw:
				with self.assertRaises(RuntimeError):
					eosb_settings.validate_eosb_settings(settings)
				self.assertIn("not configured", throw.call_args.args[0])

	def test_settings_rejects_all_excluded_components(self):
		settings = SimpleNamespace(
			eosb_salary_components=[SimpleNamespace(idx=1, salary_component="Basic", include_in_eosb=0)]
		)
		with patch.object(eosb_settings.frappe, "throw", side_effect=RuntimeError) as throw:
			with self.assertRaises(RuntimeError):
				eosb_settings.validate_eosb_settings(settings)
			self.assertIn("No EOSB salary component is included", throw.call_args.args[0])

	def test_excluded_invalid_component_does_not_satisfy_or_invalidate_configuration(self):
		settings = SimpleNamespace(
			eosb_salary_components=[
				SimpleNamespace(idx=1, salary_component="", include_in_eosb=0),
				SimpleNamespace(idx=2, salary_component="Basic", include_in_eosb=1),
			]
		)
		with patch.object(eosb_settings, "validate_salary_component", return_value="Basic") as validate:
			self.assertEqual(eosb_settings.validate_eosb_settings(settings), ["Basic"])
		validate.assert_called_once_with(settings.eosb_salary_components[1])

	def test_settings_rejects_duplicate_included_components(self):
		doc = SimpleNamespace(
			eosb_salary_components=[
				SimpleNamespace(idx=1, salary_component="Basic", include_in_eosb=1),
				SimpleNamespace(idx=2, salary_component="Basic", include_in_eosb=1),
			],
		)
		with patch.object(eosb_settings, "validate_salary_component", return_value="Basic"), patch.object(
			eosb_settings.frappe, "throw", side_effect=RuntimeError
		) as throw:
			with self.assertRaises(RuntimeError):
				eosb_settings.validate_eosb_settings(doc)
			self.assertIn("included more than once", throw.call_args.args[0])

	def test_accounting_settings_are_preserved_and_not_part_of_salary_component_validation(self):
		for fieldname in (
			"auto_create_journal_entry",
			"auto_submit_journal_entry",
			"eos_expense_account",
			"eos_liability_account",
			"journal_entry_remark",
		):
			self.assertIn(fieldname, self.fields)

		settings = SimpleNamespace(
			auto_create_journal_entry=1,
			auto_submit_journal_entry=1,
			eos_expense_account=None,
			eos_liability_account=None,
			journal_entry_remark=None,
			eosb_salary_components=[
				SimpleNamespace(idx=1, salary_component="Basic", include_in_eosb=1)
			],
		)
		with patch.object(eosb_settings, "validate_salary_component", return_value="Basic"):
			self.assertEqual(eosb_settings.validate_eosb_settings(settings), ["Basic"])

	def test_settings_controller_runs_validation(self):
		doc = SimpleNamespace()
		with patch.object(eosb_settings, "validate_eosb_settings", return_value=["Basic"]) as validate:
			eosb_settings.EOSBSettings.validate(doc)
		validate.assert_called_once_with(doc)


if __name__ == "__main__":
	unittest.main()
