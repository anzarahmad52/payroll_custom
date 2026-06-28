import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


def execute():
    custom_fields = {
        "Employee": [
            {
                "fieldname": "custom_ticket_amount",
                "label": "Ticket Amount",
                "fieldtype": "Currency",
                "insert_after": "payroll_cost_center"
            },
            {
                "fieldname": "custom_iqama_amount",
                "label": "Iqama Amount",
                "fieldtype": "Currency",
                "insert_after": "custom_ticket_amount"
            },
            {
                "fieldname": "custom_medical_amount",
                "label": "Medical Insurance Amount",
                "fieldtype": "Currency",
                "insert_after": "custom_iqama_amount"
            }
        ]
    }

    create_custom_fields(custom_fields, update=True)
