"""CHW-123: "Masquer les mentions « Powered by »" defaults to on, but Frappe does not write a new
field's default into a Single that already exists. Write it once, where nothing is stored yet."""

import frappe

SETTINGS = "Fake Company Brand Settings"


def execute():
	if "masquer_powered_by" not in frappe.db.get_singles_dict(SETTINGS, cast=False):
		frappe.db.set_single_value(SETTINGS, "masquer_powered_by", 1, update_modified=False)
