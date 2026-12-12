# Copyright (c) 2026, Framras AS and contributors
# For license information, please see license.txt

"""What the company sent through İş Net, for trebelge's "Gönderilmiş e-Belgeleri Al ve Eşleştir"
(``IsNet.fetch_sent``, trebelge.sent_fetch).

SearchInvoice, direction Outgoing, invoice date in the period (MinInvoiceDate / MaxInvoiceDate),
with the XML, page by page. Nothing is stored here: trebelge matches and keeps what it needs.
e-Fatura only for now; e-Arşiv and e-İrsaliye follow when those parts of isnet_erpnext exist.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import date, datetime, time

import frappe
from frappe import _
from frappe.utils import getdate

from isnet_erpnext.client import Client, content
from isnet_erpnext.receiving import MAX_PAGES, PER_PAGE


def fetch_sent(company: str, start: date, end: date) -> Iterator[tuple[str, bytes]]:
	client = Client.for_company(company)
	since, until = datetime.combine(getdate(start), time.min), datetime.combine(getdate(end), time.max.replace(microsecond=0))
	page = 1
	while page <= MAX_PAGES:
		invoices, paging = client.search_invoices(
			"Outgoing", page=page, per_page=PER_PAGE, result_set={"IsXMLIncluded": True}, MinInvoiceDate=since, MaxInvoiceDate=until
		)
		for row in invoices:
			xml = content(row.get("InvoiceXml"))
			if not xml:
				frappe.log_error(
					title=_("İş Net gönderilmiş faturanın XML'i yok: {0}").format(row.get("InvoiceNumber") or row.get("ETTN")),
					message=frappe.as_json({k: v for k, v in row.items() if k != "InvoiceXml"}),
				)
				continue
			yield f"{row.get('InvoiceNumber') or row.get('ETTN')}.xml", xml
		if page >= int((paging or {}).get("TotalNumberOfPages") or 0):
			return
		page += 1
	frappe.log_error(
		title=_("İş Net: gönderilmiş fatura listesi {0} sayfada kesildi").format(MAX_PAGES),
		message=_("{0} – {1} dönemini daha kısa parçalarla alın.").format(start, end),
	)
