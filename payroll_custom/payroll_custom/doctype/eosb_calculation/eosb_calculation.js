// Copyright (c) 2026, Payroll Custom and contributors
// For license information, please see license.txt

frappe.ui.form.on("EOSB Calculation", {
	setup(frm) {
		frm.set_query("full_and_final_statement", () => ({
			filters: {
				employee: frm.doc.employee || "",
				docstatus: ["!=", 2],
			},
		}));
	},

	refresh(frm) {
		const financial_fields = [
			"employee",
			"employee_separation",
			"relieving_date",
			"termination_type",
			"reason_for_termination",
		];
		const is_frozen = ["Approved", "Synced to FnF"].includes(frm.doc.workflow_status);
		financial_fields.forEach((fieldname) => frm.toggle_enable(fieldname, !is_frozen));
		frm.toggle_enable("full_and_final_statement", frm.doc.workflow_status !== "Synced to FnF");

		if (!frm.is_new() && ["Draft", "Calculated"].includes(frm.doc.workflow_status)) {
			frm.add_custom_button(__("Calculate"), () => frm.save());
		}

		if (!frm.is_new() && frm.doc.workflow_status === "Calculated") {
			frm.add_custom_button(__("Approve"), () => {
				frm.call("approve_eosb").then(() => frm.reload_doc());
			});
		}

		if (["Approved", "Synced to FnF"].includes(frm.doc.workflow_status)) {
			frm.add_custom_button(__("Sync to Full & Final"), () => {
				frm.call("sync_eosb_to_full_and_final").then(() => frm.reload_doc());
			});
			frm.add_custom_button(__("Reset Approval"), () => {
				frm.call("reset_approval").then(() => frm.reload_doc());
			});
		}

		if (frm.doc.full_and_final_statement) {
			frm.add_custom_button(__("Open Full & Final"), () => {
				frappe.set_route("Form", "Full and Final Statement", frm.doc.full_and_final_statement);
			});
		}

		if (frm.doc.employee) {
			frm.add_custom_button(__("Review Settlement Items"), () => {
				frm.call("get_settlement_overview").then((response) => {
					const overview = response.message || {};
					const statements = overview.full_and_final_statements || [];
					const advances = overview.outstanding_employee_advances || [];
					const assets = overview.assigned_assets || [];
					frappe.msgprint({
						title: __("Standard Full & Final Review"),
						message: [
							__("Full and Final Statements: {0}", [statements.length]),
							__("Paid Employee Advances outstanding: {0}", [advances.length]),
							__("Assigned assets requiring standard review: {0}", [assets.length]),
							__("Complete advances, assets, and final settlement through standard HRMS Full and Final."),
						].join("<br>"),
						indicator: advances.length || assets.length ? "orange" : "blue",
					});
				});
			});
		}
	},
});
