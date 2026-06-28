# /payroll_custom/payroll_custom/doctype/eosb_calculation/eosb_calculation.py

import frappe

from frappe.model.document import Document
from frappe.utils import getdate


class EOSBCalculation(Document):

    def validate(self):
        self.calculate_service_period()
        self.fetch_last_salary_slip()
        self.calculate_eosb()

    def calculate_service_period(self):
        if not self.date_of_joining or not self.relieving_date:
            return

        doj = getdate(self.date_of_joining)
        rel = getdate(self.relieving_date)

        total_days = (rel - doj).days

        years = total_days // 365
        remaining_days = total_days % 365

        months = remaining_days // 30
        days = remaining_days % 30

        self.service_years = round(total_days / 365, 3)
        self.service_months = months
        self.service_days = days

        self.service_period_text = f"{years} Years {months} Months {days} Days"

    def fetch_last_salary_slip(self):
        if not self.employee:
            return

        salary_slip = frappe.db.get_value(
            "Salary Slip",
            {"employee": self.employee, "docstatus": 1},
            "name",
            order_by="end_date desc",
        )

        self.last_salary_slip = salary_slip

    def calculate_eosb(self):
        if not self.employee:
            return

        if not self.last_salary_slip:
            return

        eos_salary = self.get_eos_salary()

        self.eos_salary = eos_salary

        gross_amount = self.calculate_gross_eos(eos_salary, self.service_years or 0)

        self.gross_eos_amount = gross_amount

        entitlement = self.get_entitlement_percentage()

        self.eosb_entitlement_percentage = entitlement

        final_amount = gross_amount * (entitlement / 100)

        self.final_eos_amount = round(final_amount, 2)

        self.calculated_eos_amount = self.final_eos_amount

        self.calculate_adjustment()

        self.eos_formula_details = (
            f"EOS Salary: {eos_salary}\n"
            f"Service Years: {self.service_years}\n"
            f"Gross EOS: {gross_amount}\n"
            f"Entitlement: {entitlement}%\n"
            f"Final EOS: {self.final_eos_amount}"
        )

    def get_eos_salary(self):
        ss = frappe.get_doc("Salary Slip", self.last_salary_slip)

        total = 0

        settings = frappe.get_single("EOSB Settings")

        allowed_components = []

        for row in settings.eosb_salary_components:
            if row.include_in_eosb:
                allowed_components.append(row.salary_component)

        for earning in ss.earnings:

            if earning.salary_component in allowed_components:
                total += earning.amount or 0

        return round(total, 2)

    def calculate_gross_eos(self, eos_salary, service_years):
        if service_years <= 5:

            return round(eos_salary * 0.5 * service_years, 2)

        first_five = eos_salary * 0.5 * 5

        remaining = eos_salary * (service_years - 5)

        return round(first_five + remaining, 2)

    def get_entitlement_percentage(self):

        years = self.service_years or 0

        reason = self.reason_for_termination or ""

        self.labor_law_article = ""

        if reason == "Resignation":

            self.labor_law_article = "Article 85"

            if years < 2:
                return 0

            elif years < 5:
                return 33.33

            elif years < 10:
                return 66.67

            else:
                return 100

        elif reason == ("Article 81 Resignation"):

            self.labor_law_article = "Article 81"

            return 100

        elif reason == ("Article 80 Termination"):

            self.labor_law_article = "Article 80"

            return 0

        else:

            self.labor_law_article = "Full EOS Entitlement"

            return 100

    def calculate_adjustment(self):

        accrued = self.accrued_eos_balance or 0

        final_eos = self.final_eos_amount or 0

        adjustment = final_eos - accrued

        self.adjustment_amount = round(adjustment, 2)

        self.settlement_amount = round(adjustment, 2)
