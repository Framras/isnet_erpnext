# Copyright (c) 2026, Framras AS and contributors
# For license information, please see license.txt

"""Receive incoming e-Fatura from İş Net: the connection only.

İş Net has no "mark as received": incoming invoices are listed (SearchInvoice, Incoming, with their
XML) by when they reached İş Net (``MinInvoiceCreationDate``), from the company's "Gelenler
Alındı" time less a day, page by page. Each one the system does not hold (by ETTN) is handed to
trebelge, which keeps it as a "TR GIB Gelen e-Belge" (trebelge.received) with its KABUL / RED,
sent through ``IsNet.answer_invoice``. The time moves on only when every listed invoice is stored,
so a failed one is listed again next time.

In İş Net's answer the ``Receiver`` block of an incoming invoice is the party that sent it.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

import frappe
from frappe import _
from frappe.utils import add_days, get_datetime, getdate, now_datetime
from trebelge.integrators import Refetched
from trebelge.received import is_stored

from isnet_erpnext.client import SETTINGS, Client, content
from isnet_erpnext.integrator import NAME

PER_PAGE = 25  # each invoice comes with its XML: keep a page small
MAX_PAGES = 200
OVERLAP = timedelta(days=1)
FIRST_DAYS = 7  # a company's first fetch looks this far back; older ones: "Yeniden Al"


def fetch_all() -> None:
	"""Scheduled: fetch new incoming invoices for every company with İş Net enabled."""
	for company in frappe.get_all(SETTINGS, filters={"enabled": 1}, pluck="name"):
		enqueue_fetch(company)


def enqueue_fetch(company: str) -> None:
	if not frappe.db.get_value(SETTINGS, company, "enabled"):
		frappe.throw(_("{0} için İş Net bağlantısı kapalı.").format(company))
	frappe.enqueue(
		"isnet_erpnext.receiving.fetch_incoming",
		queue="long",
		company=company,
		job_id=f"isnet_incoming::{company}",
		deduplicate=True,
		enqueue_after_commit=True,
	)


def fetch_incoming(company: str) -> Refetched:
	"""Store the invoices that reached İş Net since the last fetch; move the time on if all were stored."""
	started = now_datetime()
	until = frappe.db.get_value(SETTINGS, company, "fetched_until")
	since = get_datetime(until) - OVERLAP if until else add_days(started, -FIRST_DAYS)
	result = fetch_since(company, since)
	if not result.failed:
		frappe.db.set_value(SETTINGS, company, "fetched_until", started, update_modified=False)
	frappe.db.commit()  # nosemgrep: a worker job; the stored records and the time together
	return result


def refetch(company: str, start_date) -> Refetched:
	"""trebelge's "Gelen e-Belgeleri Yeniden Al": everything that reached İş Net from ``start_date``."""
	return fetch_since(company, datetime.combine(getdate(start_date), datetime.min.time()))


def fetch_since(company: str, since: datetime) -> Refetched:
	client = Client.for_company(company)
	result = Refetched()
	page = 1
	while page <= MAX_PAGES:
		invoices, paging = client.search_invoices(
			"Incoming", page=page, per_page=PER_PAGE, result_set={"IsXMLIncluded": True}, MinInvoiceCreationDate=since
		)
		for row in invoices:
			result.listed += 1
			if not row.get("ETTN") or is_stored(row["ETTN"]):
				continue
			if try_store(company, row):
				result.added += 1
			else:
				result.failed += 1
		frappe.db.commit()  # nosemgrep: each page's records are kept even if a later page fails
		if page >= int((paging or {}).get("TotalNumberOfPages") or 0):
			break
		page += 1
	return result


def try_store(company: str, row: dict[str, Any]) -> bool:
	"""Store one listed invoice. A failure is logged and does not hold up the others."""
	savepoint = "isnet_erpnext_store"
	frappe.db.savepoint(savepoint)
	try:
		store(company, row)
	except Exception:
		frappe.db.rollback(save_point=savepoint)
		frappe.log_error(title=_("İş Net gelen e-Fatura kaydedilemedi: {0}").format(row.get("InvoiceNumber") or row.get("ETTN")))
		return False
	return True


def store(company: str, row: dict[str, Any]):
	"""Hand one listed invoice to trebelge, which keeps it as a "TR GIB Gelen e-Belge"."""
	from trebelge.received import store_invoice

	xml = content(row.get("InvoiceXml"))
	if not xml:
		raise ValueError(_("İş Net faturanın XML'ini göndermedi."))
	sender = row.get("Receiver") or {}  # İş Net: on an incoming invoice, the party that sent it
	return store_invoice(
		company,
		NAME,
		xml,
		{
			"uuid": row["ETTN"],
			"number": row.get("InvoiceNumber"),
			"issue_date": (row.get("InvoiceDate") or "")[:10] or None,
			"sender": sender.get("ReceiverTaxCode"),
			"sender_name": sender.get("ReceiverName"),
			"profile_id": row.get("ScenarioType"),
			"invoice_type_code": row.get("InvoiceType"),
			"payable_amount": row.get("TotalPayableAmount"),
			"currency": row.get("CurrencyCode"),
			"received_on": _arrival(row.get("InvoiceCreationDate")),
		},
	)


def _arrival(created: str | None) -> datetime:
	"""When the invoice reached İş Net (Turkish time); now if İş Net does not say."""
	if created:
		try:
			return get_datetime(created[:19])
		except Exception:
			pass
	return now_datetime()
