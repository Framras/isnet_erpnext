# İş Net ERPNext

İş Net (özel entegratör) bağlantısı, [trebelge](https://github.com/Framras/trebelge) için. Belgeleri
trebelge üretir, numaralar ve saklar; bu uygulama yalnız İş Net'in SOAP web servisiyle konuşur.

- **Gönderim:** e-Fatura (`SendInvoiceXml`), e-Arşiv (`SendArchiveInvoiceXml`); durum, iptal (e-Arşiv),
  e-posta (e-Arşiv), imzalı XML ve PDF.
- **Gelen e-Fatura:** 30 dakikada bir alınır (`SearchInvoice`, Incoming); KABUL / RED (`SendInvoiceReply`).
- **Henüz yok:** e-İrsaliye ve İrsaliye Yanıtı.

## Kurulum
1. `bench get-app` ve `bench --site <site> install-app isnet_erpnext`.
2. **İş Net Ayarları:** İş Net'in bildirdiği test ve canlı servis adresleri (alanlar yayımlanan adreslerle dolu gelir; uygulama yalnız alandaki adresi kullanır).
3. **İş Net Şirket Ayarları:** şirket, Etkin, Ortam (Test / Canlı), varsa bayi numarası.
   *Bağlantıyı Test Et* servisin yanıt verdiğini ve şirketin GİB posta kutularını gösterir.
4. **TR GIB eBelge Company Settings → Entegratör:** İş Net.

## Kimlik doğrulama
Kullanıcı adı ve şifre yoktur: İş Net çağrıyı yapan sunucunun **IP adresi** ve şirketin **VKN**'si ile
tanır. Canlıya geçmeden önce sunucunun IP adresi ve test ortamında başarıyla tamamlanmış bir belgenin
XML'i İş Net'e iletilir; canlı adresleri bundan sonra gelir.
