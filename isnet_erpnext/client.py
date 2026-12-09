# Copyright (c) 2026, Framras AS and contributors
# For license information, please see license.txt

"""İş Net's SOAP (WCF) web services, as plain HTTP: no SOAP library.

- Two services: InvoiceService (e-Fatura, e-Arşiv, e-İrsaliye) and AddressBookService (GİB's
  users and their mailboxes). Their addresses come from İş Net Ayarları, per environment.
- No user name or password: İş Net admits a call by the caller's IP address and the company's VKN
  (``CompanyTaxCode`` in the request).
- WCF's serializer reads a request's members in a fixed order and silently skips one out of
  place, so members are always written in ordinal (alphabetical) order, as the WSDL lists them
  and İş Net's documentation requires.
- An answer is a ``...Result`` element with ``Result`` (Success / Failed) and ``ErrorMessage``;
  Failed and SOAP faults raise ``IsNetError``.
"""

from __future__ import annotations

import base64
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import frappe
import requests
from frappe import _

SETTINGS = "IsNet Company Settings"
SOAP = "http://schemas.xmlsoap.org/soap/envelope/"
TEMPURI = "http://tempuri.org/"
MODEL = "http://schemas.datacontract.org/2004/07/EInvoice.Service.Model"
ARRAYS = "http://schemas.microsoft.com/2003/10/Serialization/Arrays"
XSI = "http://www.w3.org/2001/XMLSchema-instance"
CONTRACTS = {"invoice": "IInvoiceService", "addressbook": "IAddressBookService"}
TIMEOUT = 120


class IsNetError(frappe.ValidationError):
	pass


@dataclass
class Items:
	"""A list member of a request: each value written as an ``element`` (in ``namespace``)."""

	element: str
	values: list
	namespace: str = MODEL


def strings(values: list[str]) -> Items:
	return Items("string", list(values), ARRAYS)


def envelope(operation: str, request: dict[str, Any] | None) -> bytes:
	"""The SOAP envelope of ``operation`` with ``request`` as its ``request`` member."""
	ET.register_namespace("s", SOAP)
	root = ET.Element(f"{{{SOAP}}}Envelope")
	body = ET.SubElement(root, f"{{{SOAP}}}Body")
	call = ET.SubElement(body, f"{{{TEMPURI}}}{operation}")
	if request is not None:
		_write(ET.SubElement(call, f"{{{TEMPURI}}}request"), request)
	return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _write(parent: ET.Element, members: dict[str, Any]) -> None:
	for name in sorted(members):  # ordinal order: WCF reads members only in this order
		value = members[name]
		if value is None:
			continue
		_value(ET.SubElement(parent, f"{{{MODEL}}}{name}"), value)


def _value(element: ET.Element, value: Any) -> None:
	if isinstance(value, dict):
		_write(element, value)
	elif isinstance(value, Items):
		for item in value.values:
			_value(ET.SubElement(element, f"{{{value.namespace}}}{value.element}"), item)
	elif isinstance(value, bool):
		element.text = "true" if value else "false"
	elif isinstance(value, bytes):
		element.text = base64.b64encode(value).decode()
	elif isinstance(value, datetime):
		element.text = value.strftime("%Y-%m-%dT%H:%M:%S")
	elif isinstance(value, date):
		element.text = value.strftime("%Y-%m-%dT00:00:00")
	else:
		element.text = str(value)


def parse(element: ET.Element) -> Any:
	"""An answer element as Python: text, None (``i:nil``), or a dict of its members; a member
	that repeats becomes a list (use ``items`` to read an array)."""
	if element.get(f"{{{XSI}}}nil") == "true":
		return None
	children = list(element)
	if not children:
		return element.text
	found: dict[str, Any] = {}
	for child in children:
		name = child.tag.rsplit("}", 1)[-1]
		value = parse(child)
		if name in found:
			if not isinstance(found[name], list) or not getattr(found[name], "_repeated", False):
				found[name] = _Repeated([found[name]])
			found[name].append(value)
		else:
			found[name] = value
	return found


class _Repeated(list):
	_repeated = True


def items(array: Any, element: str) -> list:
	"""The entries of an array member (``<Invoices><Invoice/>...</Invoices>``), always a list."""
	if not array:
		return []
	value = array.get(element) if isinstance(array, dict) else None
	if value is None:
		return []
	return list(value) if isinstance(value, _Repeated) else [value]


def answer(content: bytes, operation: str) -> dict[str, Any]:
	"""The ``<operation>Result`` of a SOAP answer; raises on a fault or a Failed result."""
	root = ET.fromstring(content)
	fault = root.find(f".//{{{SOAP}}}Fault")
	if fault is not None:
		raise IsNetError(_("İş Net {0}: {1}").format(operation, (fault.findtext("faultstring") or "").strip()))
	result = root.find(f".//{{{TEMPURI}}}{operation}Result")
	if result is None:
		raise IsNetError(_("İş Net {0}: yanıtta sonuç yok.").format(operation))
	found = parse(result)
	found = found if isinstance(found, dict) else {"value": found}
	if found.get("Result") == "Failed":
		raise IsNetError(_("İş Net {0}: {1}").format(operation, found.get("ErrorMessage") or _("başarısız")))
	return found


class Client:
	"""One company's calls to İş Net."""

	def __init__(self, urls: dict[str, str], tax_id: str, vendor_number: str | None = None):
		self.urls = urls
		self.tax_id = tax_id
		self.vendor_number = vendor_number

	@classmethod
	def for_company(cls, company: str) -> Client:
		from isnet_erpnext.isnet_erpnext.doctype.isnet_settings.isnet_settings import SERVICES, service_url

		settings = frappe.db.get_value(SETTINGS, company, ["environment", "vendor_number"], as_dict=True)
		if not settings:
			frappe.throw(_("{0} için İş Net Şirket Ayarları yok.").format(company), title=_("İş Net"))
		tax_id = (frappe.db.get_value("Company", company, "tax_id") or "").strip()
		if not tax_id:
			frappe.throw(_("{0} şirketinin vergi numarası yok.").format(company), title=_("İş Net"))
		urls = {service: service_url(settings.environment, service) for service in SERVICES}
		return cls(urls, tax_id, settings.vendor_number)

	# Transport -----------------------------------------------------------------------------------

	def call(self, service: str, operation: str, request: dict[str, Any] | None = None) -> dict[str, Any]:
		headers = {
			"Content-Type": "text/xml; charset=utf-8",
			"SOAPAction": f'"{TEMPURI}{CONTRACTS[service]}/{operation}"',
		}
		try:
			response = requests.post(self.urls[service], data=envelope(operation, request), headers=headers, timeout=TIMEOUT)
		except requests.RequestException as e:
			raise IsNetError(_("İş Net'e bağlanılamadı: {0}").format(e)) from e
		if response.status_code != 200 and b"Fault" not in response.content:
			raise IsNetError(_("İş Net {0}: HTTP {1}").format(operation, response.status_code))
		return answer(response.content, operation)

	def company(self, **members: Any) -> dict[str, Any]:
		"""A request's members with the company it acts for."""
		return {"CompanyTaxCode": self.tax_id, "CompanyVendorNumber": self.vendor_number, **members}

	# Operations ---------------------------------------------------------------------------------

	def health_check(self) -> bool:
		return str(self.call("invoice", "HealthCheck").get("value")).lower() == "true"

	def mailboxes(self, tax_id: str) -> dict[str, list[str]]:
		"""GİB's mailboxes of a VKN/TCKN (GetTaxPayer): ``inbox`` (PK) and ``outbox`` (GB)."""
		found = self.call("addressbook", "GetTaxPayer", {"TaxPayerTaxCode": tax_id})
		payers = items(found.get("TaxPayers"), "TaxPayer")
		boxes = {"inbox": [], "outbox": []}
		for payer in payers:
			for key, member in (("inbox", "InboxTagList"), ("outbox", "OutboxTagList")):
				boxes[key] += [tag for tag in items(payer.get(member), "string") if tag]
		return boxes

	def send_invoice_xml(self, xml: bytes, receiver_tag: str | None) -> dict[str, Any]:
		"""SendInvoiceXml: one e-Fatura numbered in its own ``cbc:ID``; returns its InvoiceReturn."""
		found = self.call(
			"invoice",
			"SendInvoiceXml",
			{"Invoices": Items("InvoiceXml", [{"InvoiceContent": xml, "ReceiverTag": receiver_tag}])},
		)
		return (items(found.get("Invoices"), "InvoiceReturn") or [{}])[0]

	def send_archive_xml(self, xml: bytes) -> dict[str, Any]:
		"""SendArchiveInvoiceXml: one e-Arşiv invoice; İş Net does not e-mail it (trebelge asks)."""
		found = self.call(
			"invoice",
			"SendArchiveInvoiceXml",
			{"ArchiveInvoices": Items("ArchiveInvoiceXml", [{"ArchiveInvoiceContent": xml, "SendMailAutomatically": False}])},
		)
		return (items(found.get("ArchiveInvoices"), "ArchiveInvoiceReturn") or [{}])[0]

	def search_invoices(self, direction: str, page: int = 1, per_page: int = 50, result_set: dict | None = None, **filters: Any):
		"""SearchInvoice: e-Fatura of a direction (Incoming, Outgoing); returns (invoices, paging)."""
		found = self.call(
			"invoice",
			"SearchInvoice",
			self.company(
				InvoiceDirection=direction,
				PagingRequest={"PageNumber": page, "RecordsPerPage": per_page},
				ResultSet=_result_set(result_set),
				**filters,
			),
		)
		return items(found.get("Invoices"), "Invoice"), found.get("PagingResponse") or {}

	def search_archive(self, page: int = 1, per_page: int = 50, result_set: dict | None = None, **filters: Any):
		"""SearchArchiveInvoice: our e-Arşiv invoices; returns (invoices, paging)."""
		found = self.call(
			"invoice",
			"SearchArchiveInvoice",
			self.company(
				PagingRequest={"PageNumber": page, "RecordsPerPage": per_page},
				ResultSet=_result_set(result_set),
				**filters,
			),
		)
		return items(found.get("ArchiveInvoices"), "ArchiveInvoice"), found.get("PagingResponse") or {}

	def reply(self, ettn: str, response: str, description: str | None) -> None:
		"""SendInvoiceReply: KABUL / RED for a received TICARIFATURA."""
		self.call(
			"invoice",
			"SendInvoiceReply",
			self.company(
				InvoiceReplies=Items(
					"InvoiceReply",
					[{"InvoiceETTN": ettn, "InvoiceResponse": response, "InvoiceResponseDescription": description}],
				)
			),
		)

	def cancel_archive(self, ettn: str, reason: str) -> None:
		self.call(
			"invoice",
			"CancelArchiveInvoice",
			self.company(ArchiveInvoiceList=Items("ArchiveInvoiceCancellation", [{"CancellationReason": reason, "ETTN": ettn}])),
		)

	def mail_archive(self, ettn: str, email: str) -> None:
		self.call("invoice", "SendArchiveInvoiceMail", {"CompanyTaxCode": self.tax_id, "Email": email, "Ettn": ettn})


def _result_set(wanted: dict | None) -> dict[str, bool]:
	"""Which parts İş Net returns with each invoice: none unless asked (XML, PDF...)."""
	keys = (
		"IsAdditionalTaxIncluded",
		"IsArchiveIncluded",
		"IsAttachmentIncluded",
		"IsExternalUrlIncluded",
		"IsHtmlIncluded",
		"IsInvoiceDetailIncluded",
		"IsPDFIncluded",
		"IsXMLIncluded",
	)
	return {key: bool((wanted or {}).get(key)) for key in keys}


def content(value: str | None) -> bytes | None:
	"""A base64 member of an answer (InvoiceXml, InvoicePdf) as bytes."""
	return base64.b64decode(value) if value else None
