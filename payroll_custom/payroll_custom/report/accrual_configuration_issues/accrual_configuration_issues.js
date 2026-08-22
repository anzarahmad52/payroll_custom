frappe.query_reports["Accrual Configuration Issues"] = {
	filters: [
		{ fieldname: "company", label: __("Company"), fieldtype: "Link", options: "Company" },
		{ fieldname: "employee", label: __("Employee"), fieldtype: "Link", options: "Employee" },
		{ fieldname: "from_date", label: __("Posting Date From"), fieldtype: "Date" },
		{ fieldname: "to_date", label: __("Posting Date To"), fieldtype: "Date" },
	],
};