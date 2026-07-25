# Copyright (c) 2026, Payroll Custom and Contributors
# See license.txt

import json
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from frappe.tests.utils import FrappeTestCase

from payroll_custom.payroll_custom.setup.install import (
	EMPLOYEE_VACATION_DAYS_CUSTOM_FIELD,
	load_default_accrual_formula_definitions,
	setup_accrual_defaults,
)


class TestInstall(FrappeTestCase):
	def _default_formula_records(self):
		return deepcopy(load_default_accrual_formula_definitions())

	def _doc_for_insert_recorder(self, payload, inserted_docs):
		doc = SimpleNamespace()
		doc.insert = lambda ignore_permissions=True: inserted_docs.append((payload, ignore_permissions))
		return doc

	def test_load_default_accrual_formula_definitions(self):
		definitions = load_default_accrual_formula_definitions()

		self.assertIsInstance(definitions, list)
		self.assertGreaterEqual(len(definitions), 2)
		formula_names = {row.get("formula_name") for row in definitions}
		self.assertIn("Standard KSA Vacation Accrual", formula_names)
		self.assertIn("Employee Wise Vacation Accrual", formula_names)

	@patch("payroll_custom.payroll_custom.setup.install.create_custom_fields")
	@patch("payroll_custom.payroll_custom.setup.install.load_default_accrual_formula_definitions")
	@patch("payroll_custom.payroll_custom.setup.install.frappe.db.exists")
	def test_setup_creates_employee_vacation_days_custom_field(
		self,
		mock_exists,
		mock_load_defaults,
		mock_create_custom_fields,
	):
		mock_load_defaults.return_value = []
		mock_exists.side_effect = lambda doctype, filters=None: False if doctype == "Custom Field" else None

		setup_accrual_defaults()

		mock_create_custom_fields.assert_called_once_with(
			{"Employee": [EMPLOYEE_VACATION_DAYS_CUSTOM_FIELD]},
			update=False,
		)

	@patch("payroll_custom.payroll_custom.setup.install.load_default_accrual_formula_definitions")
	@patch("payroll_custom.payroll_custom.setup.install.create_custom_fields")
	@patch("payroll_custom.payroll_custom.setup.install.frappe.db.exists")
	def test_employee_custom_field_creation_is_idempotent(
		self,
		mock_exists,
		mock_create_custom_fields,
		mock_load_defaults,
	):
		mock_load_defaults.return_value = []
		existing_custom_fields = set()

		def exists_side_effect(doctype, filters=None):
			if doctype == "Custom Field":
				return f"Employee-{EMPLOYEE_VACATION_DAYS_CUSTOM_FIELD['fieldname']}" in existing_custom_fields
			return False

		def create_custom_fields_side_effect(custom_fields, update=False):
			existing_custom_fields.add(f"Employee-{custom_fields['Employee'][0]['fieldname']}")

		mock_exists.side_effect = exists_side_effect
		mock_create_custom_fields.side_effect = create_custom_fields_side_effect

		setup_accrual_defaults()
		setup_accrual_defaults()

		mock_create_custom_fields.assert_called_once()

	@patch("payroll_custom.payroll_custom.setup.install.frappe.get_doc")
	@patch("payroll_custom.payroll_custom.setup.install.load_default_accrual_formula_definitions")
	@patch("payroll_custom.payroll_custom.setup.install.create_custom_fields")
	@patch("payroll_custom.payroll_custom.setup.install.frappe.db.exists")
	def test_setup_creates_both_vacation_accrual_formulas(
		self,
		mock_exists,
		mock_create_custom_fields,
		mock_load_defaults,
		mock_get_doc,
	):
		inserted_docs = []
		mock_load_defaults.return_value = self._default_formula_records()

		def exists_side_effect(doctype, filters=None):
			if doctype == "Custom Field":
				return True
			if doctype == "Accrual Formula":
				return False
			return False

		mock_exists.side_effect = exists_side_effect
		mock_get_doc.side_effect = lambda payload: self._doc_for_insert_recorder(payload, inserted_docs)

		setup_accrual_defaults()

		self.assertEqual(len(inserted_docs), 2)
		self.assertEqual([payload["formula_name"] for payload, _ in inserted_docs], [
			"Standard KSA Vacation Accrual",
			"Employee Wise Vacation Accrual",
		])
		self.assertTrue(all(payload["doctype"] == "Accrual Formula" for payload, _ in inserted_docs))
		self.assertTrue(all(payload.get("is_active") == 1 for payload, _ in inserted_docs))
		mock_create_custom_fields.assert_not_called()

	@patch("payroll_custom.payroll_custom.setup.install.frappe.get_doc")
	@patch("payroll_custom.payroll_custom.setup.install.load_default_accrual_formula_definitions")
	@patch("payroll_custom.payroll_custom.setup.install.create_custom_fields")
	@patch("payroll_custom.payroll_custom.setup.install.frappe.db.exists")
	def test_setup_is_idempotent_and_creates_no_duplicates(
		self,
		mock_exists,
		mock_create_custom_fields,
		mock_load_defaults,
		mock_get_doc,
	):
		mock_load_defaults.return_value = self._default_formula_records()
		existing_custom_fields = set()
		existing_formulas = set()
		inserted_formula_names = []

		def exists_side_effect(doctype, filters=None):
			if doctype == "Custom Field":
				return f"Employee-{EMPLOYEE_VACATION_DAYS_CUSTOM_FIELD['fieldname']}" in existing_custom_fields
			if doctype == "Accrual Formula":
				return filters["formula_name"] in existing_formulas
			return False

		def create_custom_fields_side_effect(custom_fields, update=False):
			existing_custom_fields.add(f"Employee-{custom_fields['Employee'][0]['fieldname']}")

		def get_doc_side_effect(payload):
			def insert(ignore_permissions=True):
				existing_formulas.add(payload["formula_name"])
				inserted_formula_names.append(payload["formula_name"])

			doc = SimpleNamespace(insert=insert)
			return doc

		mock_exists.side_effect = exists_side_effect
		mock_create_custom_fields.side_effect = create_custom_fields_side_effect
		mock_get_doc.side_effect = get_doc_side_effect

		setup_accrual_defaults()
		setup_accrual_defaults()

		self.assertEqual(inserted_formula_names, [
			"Standard KSA Vacation Accrual",
			"Employee Wise Vacation Accrual",
		])
		mock_create_custom_fields.assert_called_once()

	@patch("payroll_custom.payroll_custom.setup.install.frappe.get_doc")
	@patch("payroll_custom.payroll_custom.setup.install.load_default_accrual_formula_definitions")
	@patch("payroll_custom.payroll_custom.setup.install.create_custom_fields")
	@patch("payroll_custom.payroll_custom.setup.install.frappe.db.exists")
	def test_setup_does_not_overwrite_existing_formula(
		self,
		mock_exists,
		mock_create_custom_fields,
		mock_load_defaults,
		mock_get_doc,
	):
		mock_load_defaults.return_value = self._default_formula_records()

		def exists_side_effect(doctype, filters=None):
			if doctype == "Custom Field":
				return True
			if doctype == "Accrual Formula":
				return filters["formula_name"] == "Standard KSA Vacation Accrual"
			return False

		inserted_formula_names = []

		def get_doc_side_effect(payload):
			def insert(ignore_permissions=True):
				inserted_formula_names.append(payload["formula_name"])

			doc = SimpleNamespace(insert=insert)
			return doc

		mock_exists.side_effect = exists_side_effect
		mock_get_doc.side_effect = get_doc_side_effect

		setup_accrual_defaults()

		self.assertEqual(inserted_formula_names, ["Employee Wise Vacation Accrual"])
		mock_create_custom_fields.assert_not_called()

	@patch("payroll_custom.payroll_custom.setup.install.frappe.get_doc")
	@patch("payroll_custom.payroll_custom.setup.install.load_default_accrual_formula_definitions")
	@patch("payroll_custom.payroll_custom.setup.install.create_custom_fields")
	@patch("payroll_custom.payroll_custom.setup.install.frappe.db.exists")
	def test_existing_inactive_formula_stays_inactive(
		self,
		mock_exists,
		mock_create_custom_fields,
		mock_load_defaults,
		mock_get_doc,
	):
		mock_load_defaults.return_value = self._default_formula_records()

		def exists_side_effect(doctype, filters=None):
			if doctype == "Custom Field":
				return True
			if doctype == "Accrual Formula":
				return filters["formula_name"] == "Standard KSA Vacation Accrual"
			return False

		inserted_formula_names = []

		def get_doc_side_effect(payload):
			doc = SimpleNamespace()
			doc.insert = lambda ignore_permissions=True: inserted_formula_names.append(payload["formula_name"])
			return doc

		mock_exists.side_effect = exists_side_effect
		mock_get_doc.side_effect = get_doc_side_effect

		setup_accrual_defaults()

		self.assertEqual(inserted_formula_names, ["Employee Wise Vacation Accrual"])
		mock_create_custom_fields.assert_not_called()

	@patch("payroll_custom.payroll_custom.setup.install.frappe.get_doc")
	@patch("payroll_custom.payroll_custom.setup.install.load_default_accrual_formula_definitions")
	@patch("payroll_custom.payroll_custom.setup.install.create_custom_fields")
	@patch("payroll_custom.payroll_custom.setup.install.frappe.db.exists")
	def test_setup_creates_additional_valid_formula_without_python_changes(
		self,
		mock_exists,
		mock_create_custom_fields,
		mock_load_defaults,
		mock_get_doc,
	):
		records = self._default_formula_records()
		records.append(
			{
				"formula_name": "Temporary Test Formula",
				"formula_type": "Expression",
				"formula_expression": "full_salary / 30",
				"description": "Test formula",
				"remarks": "Test",
				"is_active": 1,
			}
		)
		mock_load_defaults.return_value = records

		inserted_formula_names = []

		def exists_side_effect(doctype, filters=None):
			if doctype == "Custom Field":
				return True
			if doctype == "Accrual Formula":
				return False
			return False

		def get_doc_side_effect(payload):
			doc = SimpleNamespace()
			doc.insert = lambda ignore_permissions=True: inserted_formula_names.append(payload["formula_name"])
			return doc

		mock_exists.side_effect = exists_side_effect
		mock_get_doc.side_effect = get_doc_side_effect

		setup_accrual_defaults()

		self.assertEqual(inserted_formula_names, [
			"Standard KSA Vacation Accrual",
			"Employee Wise Vacation Accrual",
			"Temporary Test Formula",
		])
		mock_create_custom_fields.assert_not_called()

	@patch("payroll_custom.payroll_custom.setup.install.DEFAULT_ACCRUAL_FORMULAS_FILE")
	def test_invalid_json_root_structure_raises_clear_error(self, mock_default_file):
		mock_default_file.read_text.return_value = json.dumps({"formula_name": "Invalid"})

		with self.assertRaisesRegex(Exception, "root must be a list"):
			load_default_accrual_formula_definitions()

	@patch("payroll_custom.payroll_custom.setup.install.DEFAULT_ACCRUAL_FORMULAS_FILE")
	def test_missing_required_fields_raises_clear_error(self, mock_default_file):
		mock_default_file.read_text.return_value = json.dumps([
			{
				"formula_name": "Missing Formula Type",
			}
		])

		with self.assertRaisesRegex(Exception, "missing required fields"):
			load_default_accrual_formula_definitions()