# Copyright (c) 2026, Framras AS and contributors
# For license information, please see license.txt

"""İş Net behind trebelge's integrator facade. trebelge builds, numbers, checks and records the
document (trebelge.sending); this class only talks to İş Net (isnet_erpnext.client):

- ``send_invoice``: e-Fatura with ``SendInvoiceXml`` (the receiver's mailbox as ``ReceiverTag``),
  e-Arşiv with ``SendArchiveInvoiceXml``. The XML carries its final number in ``cbc:ID``: trebelge
  numbers it when it is queued (``assigns_numbers = False``); İş Net refuses a number it holds.
- ``find_invoice`` / ``invoice_status``: ``SearchInvoice`` (Outgoing) or ``SearchArchiveInvoice``
  by ETTN.
- e-Arşiv: İş Net does not e-mail it by itself; trebelge asks once it is signed
  (``email_invoice``: ``SendArchiveInvoiceMail``). ``cancel_invoice``: ``CancelArchiveInvoice``.
- Received e-Fatura: isnet_erpnext.receiving; KABUL / RED with ``SendInvoiceReply``.
- ``sender_aliases``: the company's GB mailboxes from AddressBook ``GetTaxPayer``.

e-İrsaliye and İrsaliye Yanıtı are not connected yet: their methods stay trebelge's
NotImplementedError, so trebelge says the integrator does not send them.
"""

from __future__ import annotations

from typing import Any

import frappe
from frappe import _
from trebelge.integrators import Integrator, Outgoing, Refetched, Status

from isnet_erpnext.client import SETTINGS, Client, IsNetError, content

NAME = "isnet"
EFATURA, EARCHIVE = "e-Fatura", "e-Arşiv"

# e-Fatura: the receiver's answer and errors (Status), else the envelope's progress (DetailStatus).
ACCEPTED = {"Alici_Kabul_Etti", "Otomatik_Alici_Kabul_Etti"}
REJECTED = {"Alici_Reddetti", "Alici_Iade_Etti"}
FAILED = {"Gib_Tarafinda_Hata_Olustu", "Sistem_Hatasi", "Reddedildi", "Uygulama_Yaniti_Hata_Aldi"}
COMPLETED = "Basariyla_Tamamlandi"
IN_PROGRESS = {"Zarflanmadi", "Zarf_Kuyruga_Eklendi", "Zarf_Isleniyor", "Hedeften_Sistem_Yaniti_Gelmedi"}
# e-Arşiv: signed once İş Net prepares its PDF; done once GİB accepts the report.
SIGNED = {"Pdf_Hazirlaniyor", "Pdf_Imzalaniyor", "Fatura_Olusturuldu"}
REPORT_FAILED = {"Gib_Tarafinda_Hata_Olustu", "Gibe_Gonderilirken_Sistem_Hatasi_Olustu"}
REPORTED = "Gib_Raporu_Kabul_Etti"


class IsNet(Integrator):
	label = "İş Net"
	assigns_numbers = False
	needs_receiver_alias = True
	emails_after_signing = True
	incoming_types = (EFATURA,)
	sent_types = (EFATURA,)  # e-Arşiv, e-İrsaliye later (isnet_erpnext.sent_fetch)

	def client(self) -> Client:
		return Client.for_company(self.company)

	# Sending ------------------------------------------------------------------------------------

	def send_invoice(self, outgoing: Outgoing) -> str:
		if not frappe.db.get_value(SETTINGS, self.company, "enabled"):
			frappe.throw(_("{0} için İş Net bağlantısı kapalı.").format(self.company), IsNetError, title=_("İş Net"))
		client = self.client()
		try:
			if outgoing.document_type == EARCHIVE:
				sent = client.send_archive_xml(outgoing.xml)
				number = sent.get("ArchiveInvoiceNumber")
			else:
				sent = client.send_invoice_xml(outgoing.xml, outgoing.receiver_alias)
				number = sent.get("InvoiceNumber")
		except IsNetError:
			# An earlier attempt may have reached İş Net and lost its answer: then it holds the invoice.
			held = self.find_invoice(outgoing)
			if not held:
				raise
			return held
		return (number or "").strip() or outgoing.number

	def find_invoice(self, outgoing: Outgoing) -> str | None:
		found = self._find(outgoing.document_type, outgoing.ettn)
		return ((found or {}).get("InvoiceNumber") or "").strip() or None

	def invoice_status(self, document_type: str, profile: str, ettn: str) -> Status:
		found = self._find(document_type, ettn)
		if found is None:
			raise IsNetError(_("İş Net {0} ETTN'li faturayı bulamadı.").format(ettn))
		if document_type == EARCHIVE:
			return archive_status(found)
		return invoice_status(found)

	def cancel_invoice(self, document_type: str, ettn: str, number: str, note: str | None, emails: list[str]) -> None:
		if document_type != EARCHIVE:
			frappe.throw(_("İş Net üzerinden yalnız e-Arşiv faturası iptal edilir."), IsNetError, title=_("İş Net"))
		self.client().cancel_archive(ettn, note or _("İptal"))

	def email_invoice(self, document_type: str, ettn: str, emails: list[str]) -> None:
		if document_type != EARCHIVE:
			return
		client = self.client()
		for email in emails:
			client.mail_archive(ettn, email)

	def signed_xml(self, document_type: str, ettn: str) -> bytes | None:
		found = self._find(document_type, ettn, {"IsXMLIncluded": True})
		return content((found or {}).get("InvoiceXml"))

	def document_pdf(self, document_type: str, ettn: str, direction: str) -> bytes | None:
		if document_type not in (EFATURA, EARCHIVE):
			return None
		direction = "Incoming" if direction == "IN" else "Outgoing"
		found = self._find(document_type, ettn, {"IsPDFIncluded": True}, direction)
		return content((found or {}).get("InvoicePdf"))

	def sender_aliases(self) -> dict[str, list[str]]:
		"""The company's GB mailboxes for e-Fatura (GİB lists them newest last; reversed)."""
		client = self.client()
		boxes = [tag for tag in client.mailboxes(client.tax_id)["outbox"] if tag.startswith("urn:mail:")]
		return {EFATURA: list(reversed(boxes))} if boxes else {}

	# Receiving ----------------------------------------------------------------------------------

	def fetch_incoming(self, document_type: str) -> None:
		if document_type != EFATURA:
			raise NotImplementedError
		from isnet_erpnext.receiving import enqueue_fetch

		enqueue_fetch(self.company)

	def answer_invoice(self, ettn: str, answer: str, description: str | None) -> None:
		if answer not in ("KABUL", "RED"):
			frappe.throw(_("Yanıt KABUL veya RED olmalı: {0}").format(answer))
		self.client().reply(ettn, answer, description)

	def fetch_sent(self, document_type: str, start_date, end_date):
		"""trebelge's "Gönderilmiş e-Belgeleri Al ve Eşleştir" (isnet_erpnext.sent_fetch)."""
		if document_type != EFATURA:
			raise NotImplementedError
		from isnet_erpnext.sent_fetch import fetch_sent

		return fetch_sent(self.company, start_date, end_date)

	def refetch_incoming(self, document_type: str, start_date) -> Refetched:
		if document_type != EFATURA:
			raise NotImplementedError
		from isnet_erpnext.receiving import refetch

		return refetch(self.company, start_date)

	# -------------------------------------------------------------------------------------------

	def _find(self, document_type: str, ettn: str, result_set: dict | None = None, direction: str = "Outgoing") -> dict[str, Any] | None:
		client = self.client()
		if document_type == EARCHIVE:
			found, _paging = client.search_archive(per_page=1, result_set=result_set, Ettn=ettn)
		else:
			found, _paging = client.search_invoices(direction, per_page=1, result_set=result_set, Ettn=ettn)
		return found[0] if found else None


def invoice_status(found: dict[str, Any]) -> Status:
	"""trebelge's record status for a sent e-Fatura as İş Net lists it."""
	state, detail = found.get("Status"), found.get("DetailStatus")
	description = " ".join(
		filter(
			None,
			(
				state,
				detail,
				found.get("SystemResponseDescription"),
				found.get("ReceiverResponseDescription"),
				# The buyer's own reason of a RED (İş Net e-Fatura arayüzü: RejectReason).
				found.get("RejectReason") if found.get("RejectReason") != found.get("ReceiverResponseDescription") else None,
			),
		)
	)
	if state in ACCEPTED:
		status = "Kabul Edildi"
	elif state in REJECTED:
		status = "Reddedildi"
	elif state in FAILED:
		status = "Hata"
	elif detail == COMPLETED:
		status = "Tamamlandı"
	elif detail and detail not in IN_PROGRESS:
		status = "Hata"  # every other envelope status is one of GİB's refusals
	else:
		status = "Gönderildi"
	return Status(status, detail or state, description or None)


def archive_status(found: dict[str, Any]) -> Status:
	"""trebelge's record status for a sent e-Arşiv invoice as İş Net lists it."""
	state, report = found.get("Status"), found.get("ReportSendingStatus")
	signed = state in SIGNED
	if str(found.get("IsCanceled")).lower() == "true":
		status = "İptal Edildi"
	elif report in REPORT_FAILED or state == "Silindi":
		status = "Hata"
	elif report == REPORTED:
		status = "Tamamlandı"
	else:
		status = "Gönderildi"
	return Status(status, report or state, " ".join(filter(None, (state, report))) or None, signed=signed)
