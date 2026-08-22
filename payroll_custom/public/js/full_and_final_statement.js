frappe.ui.form.on("Full and Final Statement", {
	refresh(frm) {
		if (!frm.is_new() && frm.doc.docstatus === 0) {
			frm.add_custom_button(__("Build Settlement"), () => run_settlement_action(frm, "build_settlement"));
			frm.add_custom_button(__("Refresh Settlement"), () => run_settlement_action(frm, "refresh_settlement"));
		}
		if (!frm.is_new()) {
			frm.add_custom_button(__("Review Settlement Items"), () => run_settlement_action(frm, "review_settlement", false));
		}
		const eosb = (frm.doc.payables || []).find(
			(row) => row.reference_document_type === "EOSB Calculation" && row.reference_document
		);
		if (eosb) {
			frm.add_custom_button(__("Open EOSB Calculation"), () => {
				frappe.set_route("Form", "EOSB Calculation", eosb.reference_document);
			});
		}
	},
});

async function run_settlement_action(frm, method, reload = true) {
	frappe.dom.freeze(__("Reviewing settlement sources..."));
	try {
		const response = await frappe.call({
			method: `payroll_custom.payroll_custom.fnf_automation.${method}`,
			args: { name: frm.doc.name },
		});
		show_settlement_review(response.message || {});
		if (reload) await frm.reload_doc();
	} finally {
		frappe.dom.unfreeze();
	}
}

function show_settlement_review(review) {
	const messages = [...(review.blockers || []), ...(review.warnings || [])];
	frappe.msgprint({
		title: __("Settlement Review — {0}", [review.status || __("Unknown")]),
		indicator: review.status === "READY" ? "green" : review.status === "WARNING" ? "orange" : "red",
		message: [
			__("Total Payables: {0}", [format_currency(review.total_payables || 0)]),
			__("Total Receivables: {0}", [format_currency(review.total_receivables || 0)]),
			__("Net Settlement: {0}", [format_currency(review.net_settlement || 0)]),
			...messages.map((message) => frappe.utils.escape_html(message)),
		].join("<br>"),
	});
}
