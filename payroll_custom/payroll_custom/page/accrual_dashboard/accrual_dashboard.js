frappe.pages["accrual-dashboard"].on_page_load = function (wrapper) {
	const page = frappe.ui.make_app_page({
		parent: wrapper,
		title: __("Accrual Dashboard"),
		single_column: true,
	});

	new AccrualDashboard(page, wrapper);
};

class AccrualDashboard {
	constructor(page, wrapper) {
		this.page = page;
		this.wrapper = $(wrapper);
		this.charts = [];
		this.make_filters();
		this.load_gosi_categories();
		this.make_layout();
		this.page.set_primary_action(__("Refresh"), () => this.refresh(), "refresh");
		this.refresh();
	}

	make_filters() {
		const fields = [
			["company", __("Company"), "Link", "Company"],
			["from_date", __("Posting Date From"), "Date"],
			["to_date", __("Posting Date To"), "Date"],
			["employee", __("Employee"), "Link", "Employee"],
			["gosi_category", __("GOSI Category"), "Select", "\nSaudi Existing System\nSaudi New System\nNon Saudi\nBlank/Unassigned"],
			["accrual_type", __("Accrual Type"), "Select", "\nEOS\nVacation\nTicket\nIqama\nEmployer GOSI"],
			["cost_center", __("Cost Center"), "Link", "Cost Center"],
		];

		this.filters = {};
		fields.forEach(([fieldname, label, fieldtype, options]) => {
			this.filters[fieldname] = this.page.add_field({
				fieldname,
				label,
				fieldtype,
				options,
				change: () => this.refresh(),
			});
		});
	}

	async load_gosi_categories() {
		await frappe.model.with_doctype("Employee");
		const category_field = frappe.meta.get_docfield("Employee", "custom_gosi_category");
		if (category_field?.options) {
			const categories = category_field.options.split("\n").filter(Boolean);
			this.filters.gosi_category.set_data(["", ...categories, __("Blank/Unassigned")]);
		}
	}

	make_layout() {
		this.wrapper.find(".layout-main-section").html(`
			<style>
				.accrual-dashboard { --accrual-ink: #24332f; --accrual-green: #2f6b5f; --accrual-line: var(--border-color); color: var(--text-color); }
				.accrual-dashboard .kpi-grid { display: grid; grid-template-columns: repeat(6, minmax(135px, 1fr)); gap: 12px; margin-bottom: 24px; }
				.accrual-dashboard .kpi { min-height: 92px; padding: 14px 16px; border: 1px solid var(--accrual-line); border-radius: 8px; background: var(--card-bg); cursor: pointer; }
				.accrual-dashboard .kpi:hover { border-color: var(--accrual-green); }
				.accrual-dashboard .kpi-label { color: var(--text-muted); font-size: 12px; font-weight: 600; line-height: 1.3; }
				.accrual-dashboard .kpi-value { color: var(--accrual-ink); font-family: Georgia, serif; font-size: 24px; line-height: 1.35; margin-top: 8px; }
				.accrual-dashboard .health-grid { display: grid; grid-template-columns: repeat(4, minmax(180px, 1fr)); gap: 10px; margin-bottom: 16px; }
				.accrual-dashboard .health-card { border-left: 3px solid #c8493f; padding: 10px 12px; background: var(--subtle-fg); cursor: pointer; }
				.accrual-dashboard .health-count { float: right; color: var(--accrual-ink); font-weight: 700; }
				.accrual-dashboard .provenance { color: var(--text-muted); font-size: 12px; margin: -6px 0 10px; }
				.accrual-dashboard .section-title { color: var(--accrual-ink); font-family: Georgia, serif; font-size: 18px; margin: 4px 0 12px; }
				.accrual-dashboard .chart-grid { display: grid; grid-template-columns: repeat(2, minmax(300px, 1fr)); gap: 16px; margin-bottom: 24px; }
				.accrual-dashboard .chart-panel { min-height: 330px; border: 1px solid var(--accrual-line); border-radius: 8px; background: var(--card-bg); padding: 16px; }
				.accrual-dashboard .chart-panel.wide { grid-column: 1 / -1; }
				.accrual-dashboard .chart-title { display: flex; justify-content: space-between; align-items: center; font-weight: 600; margin-bottom: 8px; }
				.accrual-dashboard .chart-link { color: var(--accrual-green); cursor: pointer; font-size: 12px; }
				.accrual-dashboard .data-section { margin-bottom: 26px; }
				.accrual-dashboard .table-wrap { overflow-x: auto; border-top: 1px solid var(--accrual-line); border-bottom: 1px solid var(--accrual-line); }
				.accrual-dashboard table { width: 100%; min-width: 920px; border-collapse: collapse; }
				.accrual-dashboard th, .accrual-dashboard td { border-bottom: 1px solid var(--accrual-line); padding: 10px 12px; text-align: left; vertical-align: top; }
				.accrual-dashboard th { background: var(--subtle-fg); color: var(--text-muted); font-size: 11px; text-transform: uppercase; }
				.accrual-dashboard td.numeric { text-align: right; font-variant-numeric: tabular-nums; }
				.accrual-dashboard .record-link { color: var(--accrual-green); cursor: pointer; }
				.accrual-dashboard .empty { color: var(--text-muted); padding: 28px; text-align: center; }
				@media (max-width: 1200px) { .accrual-dashboard .kpi-grid, .accrual-dashboard .health-grid { grid-template-columns: repeat(4, minmax(135px, 1fr)); } }
				@media (max-width: 768px) { .accrual-dashboard .kpi-grid, .accrual-dashboard .health-grid { grid-template-columns: repeat(2, minmax(130px, 1fr)); } .accrual-dashboard .chart-grid { grid-template-columns: 1fr; } .accrual-dashboard .chart-panel.wide { grid-column: auto; } }
			</style>
			<div class="accrual-dashboard">
				<div class="kpi-grid" data-region="kpis"></div>
				<h2 class="section-title">${__("Accrual Analysis")}</h2>
				<div class="chart-grid" data-region="charts"></div>
				<section class="data-section"><h2 class="section-title">${__("Current GOSI Rates")}</h2><div class="provenance">${__("Reconstructed from current configuration. Historical ledger amounts are not recalculated.")}</div><div data-region="rates"></div></section>
				<section class="data-section"><h2 class="section-title">${__("Employer GOSI Analysis")}</h2><div class="provenance">${__("Rate and salary-base metadata is reconstructed from current configuration; GOSI Amount is the persisted historical ledger detail amount.")}</div><div data-region="gosi"></div></section>
				<section class="data-section"><h2 class="section-title">${__("Accounting Reconciliation")}</h2><div data-region="reconciliation"></div></section>
				<section class="data-section"><h2 class="section-title">${__("Accrual Configuration Issues")}</h2><div class="health-grid" data-region="health"></div><div data-region="exceptions"></div></section>
			</div>
		`);
	}

	get_filter_values() {
		const values = {};
		Object.entries(this.filters).forEach(([fieldname, field]) => {
			if (field.get_value()) values[fieldname] = field.get_value();
		});
		return values;
	}

	async refresh() {
		this.page.set_indicator(__("Loading"), "orange");
		try {
			const response = await frappe.call({
				method: "payroll_custom.payroll_custom.utils.accrual_reporting.get_dashboard_data",
				args: { filters: this.get_filter_values() },
				freeze: false,
			});
			this.render(response.message || {});
			this.page.set_indicator(__("Current"), "green");
		} catch (error) {
			this.page.set_indicator(__("Unable to load"), "red");
			throw error;
		}
	}

	render(data) {
		this.render_kpis(data.kpis || {});
		this.render_charts(data.charts || {}, data.current_gosi_rates || []);
		this.render_rates(data.current_gosi_rates || []);
		this.render_gosi(data.gosi_analysis || []);
		this.render_reconciliation(data.reconciliation || []);
		this.render_health(data.exception_counts || {});
		this.render_exceptions(data.exceptions || []);
	}

	render_kpis(kpis) {
		const currency = (value) => format_currency(value || 0);
		const count = (value) => format_number(value || 0, null, 0);
		const today = frappe.datetime.get_today();
		const month_start = moment(today).startOf("month").format("YYYY-MM-DD");
		const year_start = moment(today).startOf("year").format("YYYY-MM-DD");
		const cards = [
			[__("Total Accrual"), currency(kpis.total_accrual), {}],
			[__("Current Month Accrual"), currency(kpis.current_month_accrual), { from_date: month_start, to_date: today }],
			[__("Current Year Accrual"), currency(kpis.current_year_accrual), { from_date: year_start, to_date: today }],
			[__("EOS Accrual"), currency(kpis.eos), { accrual_type: "EOS" }],
			[__("Vacation Accrual"), currency(kpis.vacation), { accrual_type: "Vacation" }],
			[__("Ticket Accrual"), currency(kpis.ticket), { accrual_type: "Ticket" }],
			[__("Iqama Accrual"), currency(kpis.iqama), { accrual_type: "Iqama" }],
			[__("Employer GOSI"), currency(kpis.employer_gosi), { accrual_type: "Employer GOSI" }],
			[__("Current Month GOSI"), currency(kpis.current_month_gosi), { accrual_type: "Employer GOSI", from_date: month_start, to_date: today }],
			[__("Current Year GOSI"), currency(kpis.current_year_gosi), { accrual_type: "Employer GOSI", from_date: year_start, to_date: today }],
			[__("Employees"), count(kpis.employees), {}],
			[__("Salary Slips"), count(kpis.salary_slips), {}],
			[__("Accrual Ledgers"), count(kpis.ledgers), {}],
			[__("Journal Entries"), count(kpis.journal_entries), {}],
			[__("Submitted JEs"), count(kpis.submitted_journal_entries), { journal_entry_status: "Submitted" }],
			[__("Draft JEs"), count(kpis.draft_journal_entries), { journal_entry_status: "Draft" }],
			[__("Failed / Unposted"), count(kpis.failed_unposted), { exceptions: true }],
			[__("Missing GOSI Category"), count(kpis.missing_gosi_category), { exceptions: true }],
		];
		(kpis.gosi_categories || []).forEach((row) => {
			cards.push([
				__("{0} GOSI", [row.category]),
				currency(row.amount),
				{ accrual_type: "Employer GOSI", gosi_category: row.category },
			]);
		});
		const region = this.wrapper.find('[data-region="kpis"]').empty();
		cards.forEach(([label, value, route_filters]) => {
			const card = $(`<div class="kpi"><div class="kpi-label">${frappe.utils.escape_html(label)}</div><div class="kpi-value">${frappe.utils.escape_html(value)}</div></div>`);
			card.on("click", () => this.open_report(route_filters));
			region.append(card);
		});
	}

	render_charts(charts, rates) {
		this.charts = [];
		charts.current_gosi_rates = rates.map((row) => ({
			label: `${row.company} · ${row.category}`,
			value: row.rate,
			filter_value: row.category,
		}));
		const definitions = [
			["type", __("Accrual by Type"), "bar"],
			["monthly", __("Monthly Accrual Trend"), "line", true],
			["gosi_monthly", __("Employer GOSI Monthly Trend"), "line", true],
			["department", __("Accrual by Department"), "bar"],
			["cost_center", __("Accrual by Cost Center"), "bar"],
			["company", __("Accrual by Company"), "bar"],
			["gosi_category", __("Employer GOSI by Category"), "bar"],
			["current_gosi_rates", __("Current GOSI Rate Breakdown"), "bar"],
			["employees", __("Top Employees by Accrual"), "bar"],
			["accounts", __("Expense vs Liability / Payable"), "bar"],
		];
		const region = this.wrapper.find('[data-region="charts"]').empty();
		definitions.forEach(([key, title, type, wide]) => {
			const panel = $(`<div class="chart-panel ${wide ? "wide" : ""}"><div class="chart-title"><span>${frappe.utils.escape_html(title)}</span><span class="chart-link">${__("View report")}</span></div><div class="chart-target"></div></div>`);
			panel.find(".chart-link").on("click", () => this.open_report(this.chart_filters(key)));
			region.append(panel);
			this.make_chart(panel.find(".chart-target")[0], key, charts[key] || [], type);
		});
	}

	make_chart(target, key, rows, type) {
		let labels = rows.map((row) => row.label);
		let datasets;
		if (key === "monthly") {
			const series = ["eos", "vacation", "ticket", "iqama", "employer_gosi"];
			datasets = series.map((fieldname) => ({ name: frappe.unscrub(fieldname), values: rows.map((row) => row[fieldname] || 0) }));
		} else {
			datasets = [{ name: __("Amount"), values: rows.map((row) => row.value || 0) }];
		}
		if (!labels.length) {
			$(target).html(`<div class="empty">${__("No data for the selected filters")}</div>`);
			return;
		}
		this.charts.push(new frappe.Chart(target, {
			data: { labels, datasets },
			type,
			height: 260,
			colors: ["#2f6b5f", "#d19a3e", "#4f748d", "#9b5c54", "#70638f"],
			axisOptions: { xIsSeries: true },
			barOptions: { spaceRatio: 0.45 },
			tooltipOptions: { formatTooltipY: (value) => key === "current_gosi_rates" ? `${flt(value, 3)}%` : format_currency(value) },
			events: {
				dataPointSelection: (event) => {
					const index = event.index ?? event.dataIndex;
					this.open_report(this.chart_filters(key, rows[index]));
				},
			},
		}));
	}

	chart_filters(key, row) {
		const filters = {};
		const dimensions = { type: "accrual_type", department: "department", cost_center: "cost_center", company: "company", gosi_category: "gosi_category", employees: "employee" };
		if (["gosi_category", "gosi_monthly", "current_gosi_rates"].includes(key)) filters.accrual_type = "Employer GOSI";
		if (row && dimensions[key]) filters[dimensions[key]] = row.filter_value || row.label;
		if (row && key === "current_gosi_rates") filters.gosi_category = row.filter_value;
		if (row && ["monthly", "gosi_monthly"].includes(key)) {
			filters.from_date = moment(row.label, "MMM YYYY").startOf("month").format("YYYY-MM-DD");
			filters.to_date = moment(row.label, "MMM YYYY").endOf("month").format("YYYY-MM-DD");
		}
		return filters;
	}

	render_rates(rows) {
		this.render_table("rates", [
			[__("Company"), (row) => this.text(row.company)],
			[__("GOSI Category"), (row) => this.text(row.category)],
			[__("Current Employer Rate"), (row) => `${flt(row.rate, 3)}%`, "numeric"],
			[__("Effective From"), (row) => frappe.datetime.str_to_user(row.effective_from)],
			[__("Effective To"), (row) => row.effective_to ? frappe.datetime.str_to_user(row.effective_to) : __("Open")],
		], rows);
	}

	render_gosi(rows) {
		this.render_table("gosi", [
			[__("Employee"), (row) => this.link("Employee", row.employee, `${row.employee} - ${row.employee_name || ""}`)],
			[__("Category"), (row) => row.gosi_category || __("Blank/Unassigned")],
			[__("Effective From"), (row) => row.gosi_effective_from ? frappe.datetime.str_to_user(row.gosi_effective_from) : ""],
			[__("Effective To"), (row) => row.gosi_effective_to ? frappe.datetime.str_to_user(row.gosi_effective_to) : ""],
			[__("Salary Base"), (row) => format_currency(row.gosi_salary_base), "numeric"],
			[__("Ceiling"), (row) => format_currency(row.gosi_salary_ceiling), "numeric"],
			[__("After Ceiling"), (row) => format_currency(row.gosi_salary_after_ceiling), "numeric"],
			[__("Rate"), (row) => `${flt(row.gosi_employer_rate, 2)}%`, "numeric"],
			[__("GOSI Amount"), (row) => format_currency(row.accrual_amount), "numeric"],
		], rows);
	}

	render_reconciliation(rows) {
		this.render_table("reconciliation", [
			[__("Ledger"), (row) => this.link("Employee Accrual Ledger", row.employee_accrual_ledger)],
			[__("Journal Entry"), (row) => this.link("Journal Entry", row.journal_entry)],
			[__("Ledger Amount"), (row) => format_currency(row.ledger_amount), "numeric"],
			[__("JE Debit"), (row) => format_currency(row.journal_debit), "numeric"],
			[__("JE Credit"), (row) => format_currency(row.journal_credit), "numeric"],
			[__("Difference"), (row) => format_currency(row.difference), "numeric"],
			[__("Status"), (row) => this.indicator(row.reconciliation_status)],
		], rows);
	}

	render_exceptions(rows) {
		this.render_table("exceptions", [
			[__("Severity"), (row) => this.indicator(row.severity)],
			[__("Issue"), (row) => this.text(row.issue_type)],
			[__("Employee"), (row) => this.link("Employee", row.employee)],
			[__("Salary Slip"), (row) => this.link("Salary Slip", row.salary_slip)],
			[__("Reference"), (row) => this.link(row.reference_doctype, row.reference_name)],
			[__("What Is Missing / Invalid"), (row) => this.text(row.detail)],
		], rows);
	}

	render_health(counts) {
		const region = this.wrapper.find('[data-region="health"]').empty();
		Object.entries(counts).forEach(([label, value]) => {
			const card = $(`<div class="health-card"><span>${frappe.utils.escape_html(__(label))}</span><span class="health-count">${format_number(value, null, 0)}</span></div>`);
			card.on("click", () => this.open_report({ exceptions: true }));
			region.append(card);
		});
		if (!Object.keys(counts).length) region.html(`<div class="empty">${__("No exceptions for the selected filters")}</div>`);
	}

	render_table(region_name, columns, rows) {
		const region = this.wrapper.find(`[data-region="${region_name}"]`).empty();
		if (!rows.length) {
			region.html(`<div class="empty">${__("No records for the selected filters")}</div>`);
			return;
		}
		const head = columns.map(([label]) => `<th>${frappe.utils.escape_html(label)}</th>`).join("");
		const body = rows.map((row) => {
			const cells = columns.map(([, formatter, css_class]) => `<td class="${css_class || ""}">${formatter(row) || ""}</td>`).join("");
			return `<tr>${cells}</tr>`;
		}).join("");
		region.html(`<div class="table-wrap"><table><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table></div>`);
		region.find("[data-doctype][data-name]").on("click", (event) => {
			frappe.set_route("Form", event.currentTarget.dataset.doctype, event.currentTarget.dataset.name);
		});
	}

	link(doctype, name, label) {
		if (!doctype || !name) return "";
		return `<span class="record-link" data-doctype="${frappe.utils.escape_html(doctype)}" data-name="${frappe.utils.escape_html(name)}">${frappe.utils.escape_html(label || name)}</span>`;
	}

	text(value) {
		return frappe.utils.escape_html(String(value ?? ""));
	}

	indicator(status) {
		const colors = { Balanced: "green", Submitted: "green", Warning: "orange", Draft: "orange", Error: "red", Critical: "red", Unbalanced: "red", Cancelled: "red" };
		return `<span class="indicator ${colors[status] || "gray"}">${frappe.utils.escape_html(status || "")}</span>`;
	}

	open_report(extra_filters = {}) {
		if (extra_filters.exceptions) {
			frappe.set_route("query-report", "Accrual Configuration Issues", this.get_filter_values());
			return;
		}
		frappe.set_route("query-report", "Accrual Management Report", { ...this.get_filter_values(), ...extra_filters });
	}
}
