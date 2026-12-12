// Copyright (c) 2026, Framras AS and contributors
// For license information, please see license.txt

frappe.ui.form.on("IsNet Company Settings", {
	refresh(frm) {
		if (frm.is_new()) return;
		frm.add_custom_button(__("Bağlantıyı Test Et"), () =>
			frappe
				.xcall("isnet_erpnext.isnet_erpnext.doctype.isnet_company_settings.isnet_company_settings.test_connection", {
					company: frm.doc.company,
				})
				.then((r) => {
					const boxes = [...(r.mailboxes.outbox || []), ...(r.mailboxes.inbox || [])];
					frappe.msgprint({
						title: __("İş Net"),
						indicator: r.up ? "green" : "red",
						message: r.up
							? __("Servis yanıt verdi. Şirketin GİB posta kutuları: {0}", [
									boxes.map((b) => frappe.utils.escape_html(b)).join(", ") || __("yok"),
							  ])
							: __("Servis yanıt vermedi."),
					});
				})
		);
		if (frm.doc.enabled) {
			// trebelge's dialog; the documents are re-fetched from İş Net (trebelge.incoming_refetch).
			frm.add_custom_button(__("Gelen e-Belgeleri Yeniden Al"), () =>
				frappe.require("/assets/trebelge/js/refetch_dialog.js", () => trebelge_refetch_dialog(frm.doc.company, "isnet"))
			);
			// trebelge's dialog; what the company sent is taken from İş Net and matched (trebelge.sent_fetch).
			frm.add_custom_button(__("Gönderilmiş e-Belgeleri Al ve Eşleştir"), () =>
				frappe.require("/assets/trebelge/js/sent_fetch_dialog.js", () => trebelge_sent_fetch_dialog(frm.doc.company, "isnet"))
			);
		}
	},
});
