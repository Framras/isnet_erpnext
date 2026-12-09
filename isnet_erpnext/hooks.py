app_name = "isnet_erpnext"
app_title = "IsNet ERPNext"
app_publisher = "Framras AS"
app_description = "İş Net e-Fatura / e-Arşiv entegrasyonu, trebelge'nin ortak gönderimi üzerinden"
app_license = "mit"

required_apps = ["erpnext", "trebelge"]

# trebelge's integrator facade: chosen on TR GIB eBelge Company Settings → Entegratör. trebelge
# owns the documents and their sending (trebelge.sending); this app gives only İş Net's web service.
trebelge_integrators = {"isnet": "isnet_erpnext.integrator.IsNet"}

scheduler_events = {
	"cron": {
		"*/30 * * * *": ["isnet_erpnext.receiving.fetch_all"],
	},
}
