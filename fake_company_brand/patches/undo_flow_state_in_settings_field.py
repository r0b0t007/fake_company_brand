"""Undo what an earlier build of the Flow switch did, which kept its state in a settings field
(`etat_flow`) and recognised its Custom DocPerm rows by their shape. That build was only on
development sites. after_migrate then hides Flow again, the current way, if the switch is off."""

import json

import frappe

SETTINGS = "Fake Company Brand Settings"


def execute():
	saved = frappe.db.sql(
		"select value from `tabSingles` where doctype = %s and field = 'etat_flow'", SETTINGS
	)
	if not saved:
		return
	try:
		state = json.loads(saved[0][0] or "{}")
	except ValueError:
		state = {}

	doctypes = frappe.get_all("DocType", filters={"module": "Flow", "istable": 0}, pluck="name")
	for row in frappe.get_all(
		"Custom DocPerm",
		filters={"parent": ["in", doctypes], "role": "Administrator", "permlevel": 0, "if_owner": 0},
		fields=["name", "read", "write", "create", "delete", "submit", "cancel", "amend"],
	):
		if row.read and not any(row[k] for k in ("write", "create", "delete", "submit", "cancel", "amend")):
			frappe.delete_doc("Custom DocPerm", row.name, ignore_permissions=True, force=True)
	for row in state.get("permissions") or []:
		frappe.get_doc({**row, "doctype": "Custom DocPerm"}).insert(ignore_permissions=True)
	for name in state.get("workspaces") or []:
		if frappe.db.exists("Workspace", name):
			frappe.db.set_value("Workspace", name, "is_hidden", 0, update_modified=False)
	for name in state.get("triggers") or []:
		if frappe.db.exists("Flow Trigger", name):
			frappe.db.set_value("Flow Trigger", name, "enabled", 1, update_modified=False)

	frappe.db.sql("delete from `tabSingles` where doctype = %s and field = 'etat_flow'", SETTINGS)
	frappe.clear_cache()
