frappe.listview_settings["Inactive Customer Draft"] = {
	add_fields: ["status"],
	get_indicator(doc) {
		const colors = {
			"Awaiting Approval": "orange",
			Sent: "green",
			Rejected: "gray",
			Blocked: "red",
			Failed: "red",
		};
		return [__(doc.status), colors[doc.status] || "gray", "status,=," + doc.status];
	},
};
