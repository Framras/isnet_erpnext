# Copyright (c) 2026, Framras AS and contributors
# For license information, please see license.txt

"""İş Net client and integrator against recorded answer shapes: no network, no data written."""

import base64
import xml.etree.ElementTree as ET
from datetime import datetime
from unittest.mock import patch

from frappe.tests import IntegrationTestCase

from isnet_erpnext import receiving
from isnet_erpnext.client import ARRAYS, MODEL, Client, IsNetError, Items, answer, envelope, items, strings
from isnet_erpnext.integrator import archive_status, invoice_status

URLS = {"invoice": "https://invoice.test/InvoiceService.svc", "addressbook": "https://ab.test/AddressBookService.svc"}


def wrap(operation: str, body: str) -> bytes:
	return (
		'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body>'
		f'<{operation}Response xmlns="http://tempuri.org/"><{operation}Result xmlns:a="{MODEL}" '
		f'xmlns:i="http://www.w3.org/2001/XMLSchema-instance" xmlns:b="{ARRAYS}">{body}'
		f"</{operation}Result></{operation}Response></s:Body></s:Envelope>"
	).encode()


class Response:
	def __init__(self, content: bytes, status_code: int = 200):
		self.content, self.status_code = content, status_code


class TestEnvelope(IntegrationTestCase):
	def test_members_are_written_in_ordinal_order(self):
		"""WCF skips a member out of order: the request is written sorted, whatever the dict order."""
		xml = envelope("SearchInvoice", {"ResultSet": {"IsXMLIncluded": True}, "CompanyTaxCode": "1", "InvoiceDirection": "Incoming"})
		request = ET.fromstring(xml).find(".//{http://tempuri.org/}request")
		self.assertEqual([c.tag.split("}")[1] for c in request], ["CompanyTaxCode", "InvoiceDirection", "ResultSet"])

	def test_none_is_left_out_and_values_are_typed(self):
		xml = envelope(
			"X",
			{"A": None, "B": False, "C": b"<x/>", "D": datetime(2026, 12, 1, 8, 30), "E": strings(["urn:mail:a"]), "F": Items("InvoiceXml", [{"ReceiverTag": "t"}])},
		)
		root = ET.fromstring(xml)
		request = root.find(".//{http://tempuri.org/}request")
		self.assertIsNone(request.find(f"{{{MODEL}}}A"))
		self.assertEqual(request.findtext(f"{{{MODEL}}}B"), "false")
		self.assertEqual(base64.b64decode(request.findtext(f"{{{MODEL}}}C")), b"<x/>")
		self.assertEqual(request.findtext(f"{{{MODEL}}}D"), "2026-12-01T08:30:00")
		self.assertEqual(request.findtext(f"{{{MODEL}}}E/{{{ARRAYS}}}string"), "urn:mail:a")
		self.assertEqual(request.findtext(f"{{{MODEL}}}F/{{{MODEL}}}InvoiceXml/{{{MODEL}}}ReceiverTag"), "t")


class TestAnswer(IntegrationTestCase):
	def test_failed_result_raises_with_the_message(self):
		with self.assertRaisesRegex(IsNetError, "numara kullanılmış"):
			answer(wrap("SendInvoiceXml", "<a:ErrorMessage>numara kullanılmış</a:ErrorMessage><a:Result>Failed</a:Result>"), "SendInvoiceXml")

	def test_fault_raises(self):
		fault = b'<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/"><s:Body><s:Fault><faultcode>a</faultcode><faultstring>IP yetkisiz</faultstring></s:Fault></s:Body></s:Envelope>'
		with self.assertRaisesRegex(IsNetError, "IP yetkisiz"):
			answer(fault, "SearchInvoice")

	def test_arrays_read_as_lists_with_one_or_many_entries(self):
		one = answer(wrap("S", '<a:Result>Success</a:Result><a:Invoices><a:Invoice><a:ETTN>1</a:ETTN><a:Notes i:nil="true"/></a:Invoice></a:Invoices>'), "S")
		many = answer(wrap("S", "<a:Result>Success</a:Result><a:Invoices><a:Invoice><a:ETTN>1</a:ETTN></a:Invoice><a:Invoice><a:ETTN>2</a:ETTN></a:Invoice></a:Invoices>"), "S")
		self.assertEqual([i["ETTN"] for i in items(one["Invoices"], "Invoice")], ["1"])
		self.assertIsNone(items(one["Invoices"], "Invoice")[0]["Notes"])
		self.assertEqual([i["ETTN"] for i in items(many["Invoices"], "Invoice")], ["1", "2"])
		self.assertEqual(items(None, "Invoice"), [])

	def test_mailboxes(self):
		body = (
			"<a:Result>Success</a:Result><a:TaxPayers><a:TaxPayer>"
			"<a:InboxTagList><b:string>urn:mail:defaultpk@x.com</b:string></a:InboxTagList>"
			"<a:OutboxTagList><b:string>urn:mail:defaultgb@x.com</b:string><b:string>erreceipt</b:string></a:OutboxTagList>"
			"</a:TaxPayer></a:TaxPayers>"
		)
		client = Client(URLS, "1234567890")
		with patch("isnet_erpnext.client.requests.post", return_value=Response(wrap("GetTaxPayer", body))) as post:
			boxes = client.mailboxes("1234567890")
		self.assertEqual(boxes, {"inbox": ["urn:mail:defaultpk@x.com"], "outbox": ["urn:mail:defaultgb@x.com", "erreceipt"]})
		self.assertEqual(post.call_args.args[0], URLS["addressbook"])
		self.assertIn("IAddressBookService/GetTaxPayer", post.call_args.kwargs["headers"]["SOAPAction"])


class TestStatus(IntegrationTestCase):
	def test_efatura(self):
		cases = [
			({"Status": "Alici_Kabul_Etti"}, "Kabul Edildi"),
			({"Status": "Alici_Reddetti"}, "Reddedildi"),
			({"Status": "Gib_Tarafinda_Hata_Olustu"}, "Hata"),
			({"Status": "Gibe_Iletildi", "DetailStatus": "Basariyla_Tamamlandi"}, "Tamamlandı"),
			({"Status": "Gibe_Iletildi", "DetailStatus": "Zarf_Isleniyor"}, "Gönderildi"),
			({"Status": "Gibe_Iletildi", "DetailStatus": "Schematron_Kontrol_Sonucu_Hatali"}, "Hata"),
			({"Status": "Gonderildi"}, "Gönderildi"),
		]
		for found, expected in cases:
			with self.subTest(found=found):
				self.assertEqual(invoice_status(found).status, expected)

	def test_a_rejection_keeps_the_buyers_reason(self):
		found = invoice_status({"Status": "Alici_Reddetti", "RejectReason": "Fiyat hatalı"})
		self.assertEqual(found.status, "Reddedildi")
		self.assertIn("Fiyat hatalı", found.description)
		once = invoice_status({"Status": "Alici_Reddetti", "RejectReason": "Fiyat", "ReceiverResponseDescription": "Fiyat"})
		self.assertEqual(once.description.count("Fiyat"), 1)

	def test_earchive(self):
		self.assertEqual(archive_status({"IsCanceled": "true", "Status": "Fatura_Olusturuldu"}).status, "İptal Edildi")
		done = archive_status({"Status": "Fatura_Olusturuldu", "ReportSendingStatus": "Gib_Raporu_Kabul_Etti"})
		self.assertEqual((done.status, done.signed), ("Tamamlandı", True))
		waiting = archive_status({"Status": "Fatura_Imzalaniyor", "ReportSendingStatus": "Gibe_Otomatik_Raporlanacaktir"})
		self.assertEqual((waiting.status, waiting.signed), ("Gönderildi", False))
		self.assertEqual(archive_status({"Status": "Fatura_Olusturuldu", "ReportSendingStatus": "Gib_Tarafinda_Hata_Olustu"}).status, "Hata")


class TestReceiving(IntegrationTestCase):
	def test_listed_invoice_is_handed_to_trebelge(self):
		"""On an incoming invoice İş Net's Receiver block is the sender."""
		row = {
			"ETTN": "8cdca027-0000-4000-8000-000000000001",
			"InvoiceNumber": "ABC2026000000001",
			"InvoiceDate": "2026-12-09T00:00:00",
			"InvoiceCreationDate": "2026-12-09T16:05:04.423",
			"ScenarioType": "TICARIFATURA",
			"InvoiceType": "SATIS",
			"TotalPayableAmount": "100.00",
			"CurrencyCode": "TRY",
			"Receiver": {"ReceiverTaxCode": "4440000001", "ReceiverName": "Satıcı A.Ş."},
			"InvoiceXml": base64.b64encode(b"<Invoice/>").decode(),
		}
		with patch("trebelge.received.store_invoice") as store_invoice:
			receiving.store("Test Company", row)
		company, integrator, xml, listed = store_invoice.call_args.args
		self.assertEqual((company, integrator, xml), ("Test Company", "isnet", b"<Invoice/>"))
		self.assertEqual(listed["sender"], "4440000001")
		self.assertEqual(listed["issue_date"], "2026-12-09")
		self.assertEqual(listed["received_on"], datetime(2026, 12, 9, 16, 5, 4))

	def test_invoice_without_xml_is_refused(self):
		with self.assertRaises(ValueError):
			receiving.store("Test Company", {"ETTN": "x"})

	def test_pages_are_followed_and_stored_ones_skipped(self):
		pages = {
			1: ([{"ETTN": "a"}, {"ETTN": "b"}], {"TotalNumberOfPages": "2"}),
			2: ([{"ETTN": "c"}], {"TotalNumberOfPages": "2"}),
		}
		client = Client(URLS, "1")
		with (
			patch.object(Client, "for_company", return_value=client),
			patch.object(Client, "search_invoices", side_effect=lambda *a, page, **k: pages[page]),
			patch("isnet_erpnext.receiving.is_stored", side_effect=lambda ettn: ettn == "b"),
			patch("isnet_erpnext.receiving.try_store", return_value=True) as try_store,
		):
			result = receiving.fetch_since("Test Company", datetime(2026, 12, 1))
		self.assertEqual((result.listed, result.added, result.failed), (3, 2, 0))
		self.assertEqual([c.args[1]["ETTN"] for c in try_store.call_args_list], ["a", "c"])


class TestSettings(IntegrationTestCase):
	def test_address_defaults_are_full_https_addresses(self):
		"""A default is only the field's first content: a full https address, without a trailing /."""
		import frappe

		for df in frappe.get_meta("IsNet Settings").fields:
			if df.options == "URL" and df.default:
				with self.subTest(field=df.fieldname):
					self.assertTrue(df.default.startswith("https://") and not df.default.endswith("/"))

	def test_missing_address_is_reported(self):
		import frappe

		from isnet_erpnext.isnet_erpnext.doctype.isnet_settings.isnet_settings import service_url

		with patch("frappe.db.get_single_value", return_value=None), self.assertRaises(frappe.ValidationError):
			service_url("Canlı", "invoice")


class TestSentFetch(IntegrationTestCase):
	"""N-I3: what the company sent, for trebelge's matching (isnet_erpnext.sent_fetch)."""

	def fetch(self, pages):
		from isnet_erpnext import sent_fetch

		asked = []

		def search(direction, page, **kwargs):
			asked.append((direction, page, kwargs))
			return pages[page]

		client = Client(URLS, "1")
		with (
			patch.object(Client, "for_company", return_value=client),
			patch.object(Client, "search_invoices", side_effect=search),
			patch("frappe.log_error") as log,
		):
			from datetime import date

			files = list(sent_fetch.fetch_sent("Test Company", date(2026, 12, 1), date(2026, 12, 10)))
		return files, asked, log

	def test_outgoing_pages_in_the_period_with_their_xml(self):
		xml = base64.b64encode(b"<Invoice/>").decode()
		pages = {
			1: ([{"ETTN": "a", "InvoiceNumber": "ABC2026000000001", "InvoiceXml": xml}, {"ETTN": "b"}], {"TotalNumberOfPages": "2"}),
			2: ([{"ETTN": "c", "InvoiceXml": xml}], {"TotalNumberOfPages": "2"}),
		}
		files, asked, log = self.fetch(pages)
		self.assertEqual(files, [("ABC2026000000001.xml", b"<Invoice/>"), ("c.xml", b"<Invoice/>")])
		self.assertEqual([(d, p) for d, p, _k in asked], [("Outgoing", 1), ("Outgoing", 2)])
		self.assertEqual(
			(asked[0][2]["MinInvoiceDate"], asked[0][2]["MaxInvoiceDate"]),
			(datetime(2026, 12, 1), datetime(2026, 12, 10, 23, 59, 59)),
		)
		self.assertEqual(asked[0][2]["result_set"], {"IsXMLIncluded": True})
		log.assert_called_once()  # "b" came without its XML

	def test_the_integrator_offers_e_fatura_only(self):
		from isnet_erpnext.integrator import IsNet

		self.assertEqual(IsNet.sent_types, ("e-Fatura",))
		with self.assertRaises(NotImplementedError):
			IsNet.__new__(IsNet).fetch_sent("e-İrsaliye", None, None)

	def test_the_filters_go_into_the_request_in_wcf_order(self):
		body = envelope(
			"SearchInvoice",
			Client(URLS, "1").company(InvoiceDirection="Outgoing", MinInvoiceDate=datetime(2026, 12, 1), MaxInvoiceDate=datetime(2026, 12, 10)),
		).decode()
		self.assertLess(body.index("MaxInvoiceDate"), body.index("MinInvoiceDate"))
		self.assertIn("Outgoing", body)
