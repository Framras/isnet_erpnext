# Copyright (c) 2026, Framras AS and contributors
# For license information, please see license.txt

"""İş Net's service addresses, per environment, for every company (a Single)."""

from __future__ import annotations

import frappe
from frappe import _
from frappe.model.document import Document

DOCTYPE = "IsNet Settings"
SERVICES = ("invoice", "addressbook")
ENVIRONMENTS = {"Test": "test", "Canlı": "production"}


class IsNetSettings(Document):
	def validate(self) -> None:
		for prefix in ENVIRONMENTS.values():
			for service in SERVICES:
				field = f"{prefix}_{service}_url"
				value = (self.get(field) or "").strip().rstrip("/")
				if value and not value.startswith("https://"):
					frappe.throw(_("{0}: adres https:// ile başlamalı.").format(self.meta.get_label(field)))
				self.set(field, value or None)


def service_url(environment: str, service: str) -> str:
	"""The address of ``service`` (invoice, addressbook) for the environment (Test, Canlı). A value
	never saved falls back to the field's default."""
	if environment not in ENVIRONMENTS or service not in SERVICES:
		frappe.throw(_("Bilinmeyen İş Net ortamı veya servisi: {0} / {1}").format(environment, service))
	field = f"{ENVIRONMENTS[environment]}_{service}_url"
	value = frappe.db.get_single_value(DOCTYPE, field) or frappe.get_meta(DOCTYPE).get_field(field).default
	if not value:
		frappe.throw(
			_("İş Net Ayarları'nda {0} ortamı için {1} adresi yok.").format(environment, service),
			title=_("İş Net"),
		)
	return value
