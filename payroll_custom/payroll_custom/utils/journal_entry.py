import frappe
from frappe.custom.doctype.property_setter.property_setter import make_property_setter


EXTRA_VOUCHER_TYPES = [
	"Payroll Entry",
	"Accrual Entry",
]


def ensure_journal_entry_voucher_types():
	"""Append custom Journal Entry voucher types without altering standard options."""
	voucher_type_options = frappe.db.get_value(
		"DocField",
		{"parent": "Journal Entry", "fieldname": "voucher_type"},
		"options",
	)

	if not voucher_type_options:
		return

	current_options = [option for option in voucher_type_options.split("\n") if option]
	updated_options = list(current_options)

	for option in EXTRA_VOUCHER_TYPES:
		if option not in updated_options:
			updated_options.append(option)

	if updated_options == current_options:
		return

	make_property_setter(
		"Journal Entry",
		"voucher_type",
		"options",
		"\n".join(updated_options),
		"Text",
		validate_fields_for_doctype=False,
	)
