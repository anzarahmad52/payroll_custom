import frappe

def execute():
    try:
        df = frappe.get_meta("Journal Entry").get_field("voucher_type")
        if not df:
            return

        options = df.options or ""

        if "Payroll Entry" not in options:
            new_options = options + "\nPayroll Entry"

            frappe.db.set_value(
                "DocField",
                {
                    "parent": "Journal Entry",
                    "fieldname": "voucher_type"
                },
                "options",
                new_options
            )

            frappe.clear_cache(doctype="Journal Entry")

    except Exception as e:
        frappe.log_error(str(e), "Payroll Custom Patch Failed")