# Copyright (c) 2026, Payroll Custom and Contributors
# See license.txt

from types import SimpleNamespace
from unittest.mock import patch

from frappe.tests.utils import FrappeTestCase

from payroll_custom.payroll_custom.utils.accrual import (
	get_accrual_accounts,
	get_formula_amount,
	process_salary_slip_accrual,
)


class TestAccrualComponent(FrappeTestCase):
	@patch("payroll_custom.payroll_custom.utils.accrual.frappe.db.get_value")
	def test_get_accrual_accounts_reuses_cached_lookup(self, mock_get_value):
		mock_get_value.return_value = {
			"expense_account": "Expense Account",
			"liability_account": "Liability Account",
		}

		cache = {}
		first = get_accrual_accounts(
			accrual_advance="ACC-001",
			accrual_type="Vacation",
			company="Test Company",
			cost_center="CC-001",
			default_expense_account="Default Expense",
			default_liability_account="Default Liability",
			account_cache=cache,
		)
		second = get_accrual_accounts(
			accrual_advance="ACC-001",
			accrual_type="Vacation",
			company="Test Company",
			cost_center="CC-001",
			default_expense_account="Default Expense",
			default_liability_account="Default Liability",
			account_cache=cache,
		)

		self.assertEqual(first, ("Expense Account", "Liability Account"))
		self.assertEqual(second, ("Expense Account", "Liability Account"))
		mock_get_value.assert_called_once()

	@patch("payroll_custom.payroll_custom.utils.accrual.frappe.safe_eval")
	@patch("payroll_custom.payroll_custom.utils.accrual.frappe.get_doc")
	def test_get_formula_amount_exposes_required_variables(self, mock_get_doc, mock_safe_eval):
		formula_doc = SimpleNamespace(formula_expression="full_salary + service_years + base_salary")
		employee = SimpleNamespace(
			date_of_joining="2020-06-15",
			custom_ticket_amount=100,
			custom_iqama_amount=200,
			custom_medical_amount=300,
		)
		salary_slip = SimpleNamespace(
			employee="EMP-001",
			posting_date="2024-06-15",
			gross_pay=12000,
			net_pay=10000,
			earnings=[SimpleNamespace(salary_component="Basic", amount=8000)],
		)
		mock_get_doc.side_effect = [formula_doc, employee]
		mock_safe_eval.side_effect = lambda expression, globals_dict, locals_dict: (
			locals_dict["full_salary"] + locals_dict["service_years"] + locals_dict["base_salary"]
		)

		amount = get_formula_amount("Test Formula", salary_slip)

		self.assertEqual(amount, 20004.0)
		mock_safe_eval.assert_called_once()

	@patch("payroll_custom.payroll_custom.utils.accrual.create_employee_accrual_ledger")
	@patch("payroll_custom.payroll_custom.utils.accrual.frappe.get_all")
	@patch("payroll_custom.payroll_custom.utils.accrual.frappe.get_single")
	def test_process_salary_slip_accrual_filters_accruals_by_company(
		self,
		mock_get_single,
		mock_get_all,
		mock_create_employee_accrual_ledger,
	):
		mock_get_single.return_value = SimpleNamespace(
			enable_accrual_processing=1,
			create_on_salary_slip_submit=1,
		)
		mock_get_all.return_value = ["ACC-001"]
		salary_slip = SimpleNamespace(company="Test Company")

		process_salary_slip_accrual(salary_slip)

		mock_get_all.assert_called_once_with(
			"Accrual Advance",
			filters={"is_active": 1, "company": "Test Company"},
			pluck="name",
		)
		mock_create_employee_accrual_ledger.assert_called_once_with(salary_slip, "ACC-001")
