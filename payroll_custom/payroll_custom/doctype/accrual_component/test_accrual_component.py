import unittest
from types import SimpleNamespace
from unittest.mock import patch

from payroll_custom.payroll_custom.utils import accrual as accrual_module


class TestAccrualComponent(unittest.TestCase):
    def _account(self, name, company="Test Company", root_type="Expense", is_group=0, disabled=0):
        return SimpleNamespace(
            name=name,
            company=company,
            root_type=root_type,
            is_group=is_group,
            disabled=disabled,
        )

    @patch.object(accrual_module, "frappe")
    def test_get_formula_amount_uses_configured_salary_components(self, mock_frappe):
        mock_frappe.get_doc.return_value = SimpleNamespace(
            formula_expression="gosi_salary_after_ceiling * employer_gosi_rate"
        )
        mock_frappe.safe_eval.side_effect = lambda expression, globals_dict, locals_dict: (
            locals_dict["gosi_salary_after_ceiling"] * locals_dict["employer_gosi_rate"]
        )
        mock_frappe.db.get_value.return_value = None

        employee = SimpleNamespace(
            name="EMP-001",
            date_of_joining="2020-06-15",
            custom_ticket_amount=0,
            custom_iqama_amount=0,
            custom_medical_amount=0,
            custom_vacation_days_per_year=0,
            custom_nationality="Saudi",
            custom_gosi_category="Custom Category",
        )
        salary_slip = SimpleNamespace(
            employee="EMP-001",
            posting_date="2025-12-31",
            end_date="2025-12-31",
            gross_pay=1800,
            net_pay=1800,
            earnings=[
                SimpleNamespace(salary_component="Fixed Pay Component X", abbr="FPX", amount=1500),
                SimpleNamespace(salary_component="Accommodation Component Y", abbr="ACY", amount=300),
                SimpleNamespace(salary_component="Transport Component Z", abbr="TRZ", amount=500),
            ],
            deductions=[],
        )
        row = SimpleNamespace(
            name="ROW-1",
            is_active=1,
            is_employer_gosi=1,
            gosi_employee_category="Custom Category",
            gosi_effective_from="2025-01-01",
            gosi_effective_to="2025-12-31",
            gosi_employer_rate=11.75,
            gosi_salary_ceiling=45000,
            gosi_salary_components='{"fixed_pay":"Fixed Pay Component X","accommodation":"Accommodation Component Y"}',
            formula="Standard Employer GOSI Accrual",
            expense_account="Employer GOSI Expense",
            liability_account="Employer GOSI Payable",
            company="Test Company",
        )

        runtime = accrual_module.build_employer_gosi_formula_variables(salary_slip, employee, row)
        amount = accrual_module.get_formula_amount(
            "Standard Employer GOSI Accrual",
            salary_slip,
            employee=employee,
            extra_variables=runtime,
        )

        self.assertEqual(runtime["gosi_salary_base"], 1800.0)
        self.assertEqual(runtime["gosi_salary_after_ceiling"], 1800.0)
        self.assertEqual(runtime["fixed_pay"], 1500.0)
        self.assertEqual(runtime["accommodation"], 300.0)
        self.assertEqual(amount, 211.5)

    @patch.object(accrual_module, "frappe")
    def test_select_employer_gosi_component_row_matches_generic_category_and_date(self, mock_frappe):
        mock_frappe.get_cached_doc.side_effect = [
            self._account("600000 - Test Expense", root_type="Expense"),
            self._account("200000 - Test Liability", root_type="Liability"),
            self._account("600000 - Test Expense", root_type="Expense"),
            self._account("200000 - Test Liability", root_type="Liability"),
        ]

        row_2025 = SimpleNamespace(
            name="ROW-2025",
            is_active=1,
            is_employer_gosi=1,
            gosi_employee_category="Custom Category A",
            gosi_effective_from="2025-01-01",
            gosi_effective_to="2025-12-31",
            gosi_employer_rate=11.75,
            gosi_salary_ceiling=45000,
            gosi_salary_components='["Fixed Pay Component X", "Accommodation Component Y"]',
            formula="Standard Employer GOSI Accrual",
            expense_account="Employer GOSI Expense",
            liability_account="Employer GOSI Payable",
            company="Test Company",
        )
        row_2026 = SimpleNamespace(
            name="ROW-2026",
            is_active=1,
            is_employer_gosi=1,
            gosi_employee_category="Custom Category A",
            gosi_effective_from="2026-01-01",
            gosi_effective_to=None,
            gosi_employer_rate=12.75,
            gosi_salary_ceiling=50000,
            gosi_salary_components='["Fixed Pay Component X", "Accommodation Component Y"]',
            formula="Standard Employer GOSI Accrual",
            expense_account="Employer GOSI Expense",
            liability_account="Employer GOSI Payable",
            company="Test Company",
        )
        accrual_doc = SimpleNamespace(company="Test Company", components=[row_2025, row_2026])
        salary_slip = SimpleNamespace(posting_date="2025-12-31", end_date="2025-12-31")
        employee = SimpleNamespace(name="EMP-001", custom_gosi_category="Custom Category A")

        selected = accrual_module.select_employer_gosi_component_row(accrual_doc, salary_slip, employee)

        self.assertEqual(selected.name, "ROW-2025")

    @patch.object(accrual_module, "frappe")
    def test_select_employer_gosi_component_row_raises_on_missing_category(self, mock_frappe):
        mock_frappe.bold.side_effect = lambda value: value
        mock_frappe.throw.side_effect = RuntimeError("missing category")
        mock_frappe.get_cached_doc.return_value = self._account("600000 - Test Expense", root_type="Expense")

        row = SimpleNamespace(
            name="ROW-1",
            is_active=1,
            is_employer_gosi=1,
            gosi_employee_category="Custom Category",
            gosi_effective_from="2025-01-01",
            gosi_effective_to=None,
            gosi_employer_rate=11.75,
            gosi_salary_ceiling=45000,
            gosi_salary_components='["Fixed Pay Component X"]',
            formula="Standard Employer GOSI Accrual",
            expense_account="600000 - Test Expense",
            liability_account="200000 - Test Liability",
            company="Test Company",
        )

        accrual_doc = SimpleNamespace(components=[row])
        salary_slip = SimpleNamespace(posting_date="2025-12-31", end_date="2025-12-31")
        employee = SimpleNamespace(name="EMP-001", custom_gosi_category=None)

        with self.assertRaisesRegex(RuntimeError, "missing category"):
            accrual_module.select_employer_gosi_component_row(accrual_doc, salary_slip, employee)

    @patch.object(accrual_module, "frappe")
    def test_validate_employer_gosi_component_row_rejects_missing_salary_components(self, mock_frappe):
        mock_frappe.bold.side_effect = lambda value: value
        mock_frappe.throw.side_effect = RuntimeError("validation error")
        mock_frappe.get_cached_doc.return_value = self._account("600000 - Test Expense", root_type="Expense")

        row = SimpleNamespace(
            name="ROW-1",
            is_employer_gosi=1,
            gosi_employee_category="Custom Category",
            gosi_effective_from="2025-01-01",
            gosi_employer_rate=11.75,
            gosi_salary_ceiling=45000,
            gosi_salary_components=None,
            formula="Standard Employer GOSI Accrual",
            expense_account="600000 - Test Expense",
            liability_account="200000 - Test Liability",
            company="Test Company",
        )

        with self.assertRaisesRegex(RuntimeError, "validation error"):
            accrual_module.validate_employer_gosi_component_row(row)

    @patch.object(accrual_module, "frappe")
    def test_validate_employer_gosi_component_row_rejects_group_account(self, mock_frappe):
        mock_frappe.bold.side_effect = lambda value: value
        mock_frappe.throw.side_effect = RuntimeError("group account")
        mock_frappe.get_cached_doc.side_effect = [
            self._account("600000 - Test Expense", root_type="Expense", is_group=1),
            self._account("200000 - Test Liability", root_type="Liability"),
        ]

        row = SimpleNamespace(
            name="ROW-1",
            is_employer_gosi=1,
            gosi_employee_category="Custom Category",
            gosi_effective_from="2025-01-01",
            gosi_employer_rate=11.75,
            gosi_salary_ceiling=45000,
            gosi_salary_components='["Fixed Pay Component X"]',
            formula="Standard Employer GOSI Accrual",
            expense_account="600000 - Test Expense",
            liability_account="200000 - Test Liability",
            company="Test Company",
        )

        with self.assertRaisesRegex(RuntimeError, "group account"):
            accrual_module.validate_employer_gosi_component_row(row)

    @patch.object(accrual_module, "frappe")
    def test_select_employer_gosi_component_row_raises_on_overlap(self, mock_frappe):
        mock_frappe.bold.side_effect = lambda value: value
        mock_frappe.throw.side_effect = RuntimeError("Overlapping Employer GOSI rules")
        mock_frappe.get_cached_doc.side_effect = [
            self._account("600000 - Test Expense", root_type="Expense"),
            self._account("200000 - Test Liability", root_type="Liability"),
            self._account("600000 - Test Expense", root_type="Expense"),
            self._account("200000 - Test Liability", root_type="Liability"),
        ]

        row_1 = SimpleNamespace(
            name="ROW-1",
            is_active=1,
            is_employer_gosi=1,
            gosi_employee_category="Custom Category A",
            gosi_effective_from="2025-01-01",
            gosi_effective_to="2025-12-31",
            gosi_employer_rate=11.75,
            gosi_salary_ceiling=45000,
            gosi_salary_components='["Fixed Pay Component X"]',
            formula="Standard Employer GOSI Accrual",
            expense_account="600000 - Test Expense",
            liability_account="200000 - Test Liability",
            company="Test Company",
        )
        row_2 = SimpleNamespace(
            name="ROW-2",
            is_active=1,
            is_employer_gosi=1,
            gosi_employee_category="Custom Category A",
            gosi_effective_from="2025-06-01",
            gosi_effective_to="2025-12-31",
            gosi_employer_rate=12.75,
            gosi_salary_ceiling=50000,
            gosi_salary_components='["Fixed Pay Component X"]',
            formula="Standard Employer GOSI Accrual",
            expense_account="600000 - Test Expense",
            liability_account="200000 - Test Liability",
            company="Test Company",
        )
        accrual_doc = SimpleNamespace(company="Test Company", components=[row_1, row_2])
        salary_slip = SimpleNamespace(posting_date="2025-12-31", end_date="2025-12-31")
        employee = SimpleNamespace(name="EMP-001", custom_gosi_category="Custom Category A")

        with self.assertRaisesRegex(RuntimeError, "Overlapping Employer GOSI rules"):
            accrual_module.select_employer_gosi_component_row(accrual_doc, salary_slip, employee)
