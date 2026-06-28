import frappe


def validate_salary_structure_assignment(doc, method=None):

    settings = frappe.get_single(
        "Sponsorship Settings"
    )

    if not settings.enable_sponsorship_payroll_control:
        return

    if not settings.block_salary_structure_assignment:
        return

    employee = frappe.get_doc(
        "Employee",
        doc.employee
    )

    if (
        employee.custom_sponsorship_type
        == "Supplier Sponsorship"
    ):
        frappe.throw(
            f"""
            Salary Structure Assignment is not allowed.

            Employee: {employee.employee_name}
            Sponsorship Type: Supplier Sponsorship
            """
        )


def validate_salary_slip(doc, method=None):

    settings = frappe.get_single(
        "Sponsorship Settings"
    )

    if not settings.enable_sponsorship_payroll_control:
        return

    if not settings.block_manual_salary_slip_creation:
        return

    employee = frappe.get_doc(
        "Employee",
        doc.employee
    )

    if (
        employee.custom_sponsorship_type
        == "Supplier Sponsorship"
    ):
        frappe.throw(
            f"""
            Salary Slip creation is not allowed.

            Employee: {employee.employee_name}
            Sponsorship Type: Supplier Sponsorship
            """
        )