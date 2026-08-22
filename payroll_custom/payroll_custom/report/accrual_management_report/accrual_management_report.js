frappe.query_reports["Accrual Management Report"] = {
	async onload(report) {
		await frappe.model.with_doctype("Employee");
		const category_field = frappe.meta.get_docfield("Employee", "custom_gosi_category");
		if (category_field?.options) {
			const categories = category_field.options.split("\n").filter(Boolean);
			report.get_filter("gosi_category").set_data(["", ...categories, __("Blank/Unassigned")]);
		}
	},
	filters: [
		{
			fieldname: "company",
			label: __("Company"),
			fieldtype: "Link",
			options: "Company",
		},
		{
			fieldname: "employee",
			label: __("Employee"),
			fieldtype: "Link",
			options: "Employee",
		},
		{
			fieldname: "employee_name",
			label: __("Employee Name"),
			fieldtype: "Data",
		},
		{
			fieldname: "department",
			label: __("Department"),
			fieldtype: "Link",
			options: "Department",
		},
		{
			fieldname: "designation",
			label: __("Designation"),
			fieldtype: "Link",
			options: "Designation",
		},
		{
			fieldname: "cost_center",
			label: __("Cost Center"),
			fieldtype: "Link",
			options: "Cost Center",
		},
		{
			fieldname: "gosi_category",
			label: __("GOSI Category"),
			fieldtype: "Select",
			options: "\nSaudi Existing System\nSaudi New System\nNon Saudi\nBlank/Unassigned",
		},
		{
			fieldname: "accrual_type",
			label: __("Accrual Type"),
			fieldtype: "Select",
			options: "\nEOS\nVacation\nTicket\nIqama\nEmployer GOSI\nMedical Insurance\nOther",
		},
		{
			fieldname: "salary_slip",
			label: __("Salary Slip"),
			fieldtype: "Link",
			options: "Salary Slip",
		},
		{
			fieldname: "payroll_entry",
			label: __("Payroll Entry"),
			fieldtype: "Link",
			options: "Payroll Entry",
		},
		{
			fieldname: "accrual_advance",
			label: __("Accrual Advance"),
			fieldtype: "Link",
			options: "Accrual Advance",
		},
		{
			fieldname: "journal_entry",
			label: __("Journal Entry"),
			fieldtype: "Link",
			options: "Journal Entry",
		},
		{
			fieldname: "from_date",
			label: __("Posting Date From"),
			fieldtype: "Date",
		},
		{
			fieldname: "to_date",
			label: __("Posting Date To"),
			fieldtype: "Date",
		},
		{
			fieldname: "payroll_period",
			label: __("Payroll Period"),
			fieldtype: "Data",
			description: __("Use YYYY-MM-DD to YYYY-MM-DD"),
		},
		{
			fieldname: "journal_entry_status",
			label: __("Journal Entry Status"),
			fieldtype: "Select",
			options: "\nDraft\nSubmitted\nCancelled\nMissing",
		},
		{
			fieldname: "process_status",
			label: __("Accrual Process Status"),
			fieldtype: "Select",
			options: "\nSuccess\nFailed\nCancelled",
		},
		{
			fieldname: "page_length",
			label: __("Rows Per Page"),
			fieldtype: "Select",
			options: "100\n250\n500\n1000",
			default: "250",
		},
		{
			fieldname: "page",
			label: __("Page"),
			fieldtype: "Int",
			default: 1,
		},
	],
};