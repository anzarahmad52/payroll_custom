# Copyright (c) 2026, Payroll Custom and Contributors
# See license.txt

import json
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from payroll_custom.payroll_custom.doctype.eosb_salary_component import eosb_salary_component


class TestEOSBSalaryComponent(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.metadata = json.loads(Path(__file__).with_name("eosb_salary_component.json").read_text())
		cls.fields = {field["fieldname"]: field for field in cls.metadata["fields"]}

	def setUp(self):
		self.translation_patcher = patch.object(eosb_salary_component, "_", side_effect=lambda message: message)
		self.translation_patcher.start()

	def tearDown(self):
		self.translation_patcher.stop()

	def test_salary_component_link_is_required(self):
		field = self.fields["salary_component"]
		self.assertEqual(field["fieldtype"], "Link")
		self.assertEqual(field["options"], "Salary Component")
		self.assertEqual(field["reqd"], 1)

	def test_include_in_eosb_defaults_to_enabled(self):
		field = self.fields["include_in_eosb"]
		self.assertEqual(field["fieldtype"], "Check")
		self.assertEqual(field["default"], "1")

	def test_doctype_is_a_child_table(self):
		self.assertEqual(self.metadata["istable"], 1)
		self.assertEqual(self.metadata["name"], "EOSB Salary Component")

	def test_component_validation_accepts_active_earning(self):
		row = SimpleNamespace(idx=1, salary_component="Basic")
		fake_db = MagicMock()
		fake_db.get_value.return_value = SimpleNamespace(name="Basic", disabled=0, type="Earning")
		with patch.object(eosb_salary_component.frappe, "db", fake_db):
			self.assertEqual(eosb_salary_component.validate_salary_component(row), "Basic")

	def test_component_validation_rejects_blank_missing_disabled_or_deduction(self):
		cases = (
			("Salary Component is missing", "", None),
			("does not exist", "Missing", None),
			("disabled", "Disabled", SimpleNamespace(name="Disabled", disabled=1, type="Earning")),
			("not an Earning", "Tax", SimpleNamespace(name="Tax", disabled=0, type="Deduction")),
		)
		for expected, component, details in cases:
			row = SimpleNamespace(idx=1, salary_component=component)
			fake_db = MagicMock()
			fake_db.get_value.return_value = details
			with self.subTest(expected=expected), patch.object(
				eosb_salary_component.frappe, "db", fake_db
			), patch.object(eosb_salary_component.frappe, "throw", side_effect=RuntimeError) as throw:
				with self.assertRaises(RuntimeError):
					eosb_salary_component.validate_salary_component(row)
				self.assertIn(expected, throw.call_args.args[0])

	def test_child_controller_runs_component_validation(self):
		doc = SimpleNamespace()
		with patch.object(eosb_salary_component, "validate_salary_component", return_value="Basic") as validate:
			eosb_salary_component.EOSBSalaryComponent.validate(doc)
		validate.assert_called_once_with(doc)


if __name__ == "__main__":
	unittest.main()
