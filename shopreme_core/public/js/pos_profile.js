// Release Till: frees this POS Profile so another computer can be linked to it.
// The till that had it stops syncing at once (its key is blocked); its record stays on
// Shopreme Till as history, and the same computer can be linked again later.
frappe.ui.form.on("POS Profile", {
	refresh(frm) {
		if (frm.is_new() || !frm.doc.custom_shopreme_bound_device_id) return;
		if (!frappe.user.has_role(["Shopreme Till Manager", "System Manager"])) return;
		frm.add_custom_button(__("Release Till"), () => release_till(frm));
	},
});

function release_till(frm) {
	frappe.call({
		method: "shopreme_core.till_api.till_of_profile",
		args: { pos_profile: frm.doc.name },
	}).then(({ message: till }) => {
		const esc = frappe.utils.escape_html;
		const who = till
			? __("the till {0} ({1})", [`<b>${esc(till.device_name || till.name)}</b>`, esc(till.name)])
			: __("the till linked to it");
		let unsent = "";
		if (till && (cint(till.pending) || cint(till.failed))) {
			unsent = `<p class="text-danger"><b>${__(
				"When it last reported ({0}), it had {1} records not sent and {2} failed. They stay on that computer and reach the Backend only if it is linked again.",
				[till.last_contact ? frappe.datetime.str_to_user(till.last_contact) : __("never"), cint(till.pending), cint(till.failed)]
			)}</b></p>`;
		}
		frappe.confirm(
			`<p>${__("Release {0} from {1}?", [`<b>${esc(frm.doc.name)}</b>`, who])}</p>
			<p>${__("That till stops syncing at once and must be linked again before it can sell. This POS Profile can then be linked to another computer.")}</p>
			${unsent}`,
			() =>
				frappe
					.call({
						method: "shopreme_core.till_api.release_till",
						args: { pos_profile: frm.doc.name },
						freeze: true,
						freeze_message: __("Releasing the till..."),
					})
					.then(() => {
						frappe.show_alert({ message: __("Till released"), indicator: "green" });
						frm.reload_doc();
					})
		);
	});
}
