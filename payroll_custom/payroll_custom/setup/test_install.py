# Copyright (c) 2026, Payroll Custom and Contributors
# See license.txt

import json
import unittest
from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import patch

from payroll_custom.payroll_custom.setup import install as install_module
from payroll_custom.payroll_custom.setup.install import (
    EMPLOYEE_GOSI_CATEGORY_CUSTOM_FIELD,
    EMPLOYEE_VACATION_DAYS_CUSTOM_FIELD,
    ensure_default_accrual_formulas,
    ensure_employee_accrual_custom_fields,
    load_default_accrual_formula_definitions,
    setup_accrual_defaults,
)


class TestInstall(unittest.TestCase):
    def _default_formula_records(self):
        return deepcopy(load_default_accrual_formula_definitions())

    def test_load_default_accrual_formula_definitions(self):
        definitions = load_default_accrual_formula_definitions()

        self.assertIsInstance(definitions, list)
        self.assertGreaterEqual(len(definitions), 3)
        formula_names = {row.get("formula_name") for row in definitions}
        self.assertIn("Standard KSA Vacation Accrual", formula_names)
        self.assertIn("Employee Wise Vacation Accrual", formula_names)
        self.assertIn("Standard Employer GOSI Accrual", formula_names)

    @patch.object(install_module, "create_custom_fields")
    @patch.object(install_module, "frappe")
    def test_ensure_employee_accrual_custom_fields_creates_missing_fields(
        self,
        mock_frappe,
        mock_create_custom_fields,
    ):
        mock_frappe.db.exists.return_value = False

        ensure_employee_accrual_custom_fields()

        mock_create_custom_fields.assert_called_once_with(
            {
                "Employee": [
                    EMPLOYEE_VACATION_DAYS_CUSTOM_FIELD,
                    EMPLOYEE_GOSI_CATEGORY_CUSTOM_FIELD,
                ]
            },
            update=True,
        )

    @patch.object(install_module, "create_custom_fields")
    @patch.object(install_module, "frappe")
    def test_ensure_employee_accrual_custom_fields_is_idempotent(
        self,
        mock_frappe,
        mock_create_custom_fields,
    ):
        existing = {
            "Employee-custom_vacation_days_per_year",
            "Employee-custom_gosi_category",
        }
        mock_frappe.db.exists.side_effect = lambda doctype, name: name in existing

        ensure_employee_accrual_custom_fields()

        mock_create_custom_fields.assert_called_once_with(
            {
                "Employee": [
                    EMPLOYEE_VACATION_DAYS_CUSTOM_FIELD,
                    EMPLOYEE_GOSI_CATEGORY_CUSTOM_FIELD,
                ]
            },
            update=True,
        )

    @patch.object(install_module, "frappe")
    def test_ensure_employee_accrual_custom_fields_migrates_and_deletes_legacy_field(self, mock_frappe):
        mock_frappe.db.exists.side_effect = lambda doctype, name: name == "Employee-custom_employer_gosi_category"
        mock_frappe.db.sql.return_value = [
            SimpleNamespace(name="EMP-001", custom_employer_gosi_category="Saudi Existing System", custom_gosi_category=""),
            SimpleNamespace(name="EMP-002", custom_employer_gosi_category="Saudi New System", custom_gosi_category="Saudi Existing System"),
            SimpleNamespace(name="EMP-003", custom_employer_gosi_category="Invalid Legacy", custom_gosi_category=""),
        ]

        with patch.object(install_module, "create_custom_fields") as mock_create_custom_fields, patch.object(
            install_module, "delete_legacy_employee_gosi_category_custom_field"
        ) as mock_delete_legacy, patch.object(install_module, "clear_employee_custom_field_cache") as mock_clear_cache:
            ensure_employee_accrual_custom_fields()

        mock_create_custom_fields.assert_called_once()
        mock_frappe.db.set_value.assert_called_once_with(
            "Employee",
            "EMP-001",
            "custom_gosi_category",
            "Saudi Existing System",
            update_modified=False,
        )
        mock_delete_legacy.assert_called_once_with()
        mock_clear_cache.assert_called_once_with()

    @patch.object(install_module, "frappe")
    def test_ensure_default_accrual_formulas_does_not_overwrite_existing(self, mock_frappe):
        inserted = []
        formulas = self._default_formula_records()

        def exists_side_effect(doctype, filters=None):
            if doctype == "Accrual Formula":
                return filters["formula_name"] == "Standard KSA Vacation Accrual"
            return False

        def get_doc_side_effect(payload):
            return SimpleNamespace(insert=lambda ignore_permissions=True: inserted.append(payload["formula_name"]))

        mock_frappe.db.exists.side_effect = exists_side_effect
        mock_frappe.get_doc.side_effect = get_doc_side_effect

        with patch.object(install_module, "load_default_accrual_formula_definitions", return_value=formulas):
            ensure_default_accrual_formulas()

        self.assertEqual(inserted, ["Employee Wise Vacation Accrual", "Standard Employer GOSI Accrual"])

    def test_setup_accrual_defaults_orchestrates_all_default_setup(self):
        with patch.object(install_module, "ensure_employee_accrual_custom_fields") as mock_fields, patch.object(
            install_module, "ensure_default_accrual_formulas"
        ) as mock_formulas:
            setup_accrual_defaults()

        mock_fields.assert_called_once_with()
        mock_formulas.assert_called_once_with()

    @patch.object(install_module, "_raise_setup_validation_error", side_effect=ValueError("root must be a list"))
    @patch.object(install_module, "DEFAULT_ACCRUAL_FORMULAS_FILE")
    def test_invalid_formula_json_root_raises_clear_error(self, mock_default_file, _mock_raise_error):
        mock_default_file.read_text.return_value = json.dumps({"formula_name": "Invalid"})

        with self.assertRaisesRegex(ValueError, "root must be a list"):
            load_default_accrual_formula_definitions()

    @patch.object(install_module, "_raise_setup_validation_error", side_effect=ValueError("missing required fields"))
    @patch.object(install_module, "DEFAULT_ACCRUAL_FORMULAS_FILE")
    def test_missing_required_formula_fields_raise_clear_error(self, mock_default_file, _mock_raise_error):
        mock_default_file.read_text.return_value = json.dumps([
            {
                "formula_name": "Missing Formula Type",
            }
        ])

        with self.assertRaisesRegex(ValueError, "missing required fields"):
            load_default_accrual_formula_definitions()
