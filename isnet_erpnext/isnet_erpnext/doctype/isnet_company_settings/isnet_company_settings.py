# Copyright (c) 2026, Framras AS and contributors
# For license information, please see license.txt

"""One company's İş Net connection: on or off, environment and dealer number. There is nothing
secret to keep: İş Net admits a call by the caller's IP address and the company's VKN."""

from __future__ import annotations

import frappe
from frappe.model.document import Document


class IsNetCompanySettings(Document):
	def validate(self) -> None:
		self.vendor_number = (self.vendor_number or "").strip() or None


@frappe.whitelist()
def test_connection(company: str) -> dict:
	"""Is the service up, and does it answer for this company (its VKN, from this server's IP)?"""
	frappe.only_for("System Manager")
	from isnet_erpnext.client import Client

	client = Client.for_company(company)
	return {"up": client.health_check(), "mailboxes": client.mailboxes(client.tax_id)}
