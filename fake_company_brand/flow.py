"""Show or hide Frappe's Flow assistant from Fake Company Brand Settings (CHW-386).

Off (the default) leaves Flow to Administrator alone:

- every DocType of the Flow module gets one Custom DocPerm row, Administrator read. Frappe ignores
  a DocType's standard DocPerms once it has Custom DocPerms, and Administrator bypasses them, so
  nobody else reads it, and the Flow button and launcher (both gated on reading Flow Session) go.
  Custom DocPerm rows the site had are kept in the settings to be put back;
- the Flow workspaces are hidden (`Workspace.is_hidden`, which migrate keeps);
- enabled Flow Triggers are switched off, since a trigger runs as a user and starts its sessions
  without a permission check;
- shares of Flow documents are deleted, since one share is enough for `has_permission` on the
  DocType to answer yes.

On undoes the first three from what the settings remember. Deleted shares do not come back.
Both are idempotent: they run after install, after every migrate and on each save of the settings.
"""

import json

import frappe

SETTINGS = "Fake Company Brand Settings"
FLOW_MODULE = "Flow"
ADMINISTRATOR = "Administrator"

# the only grant of the row this app writes; every other right is left at 0
OWN_ROW = {"role": ADMINISTRATOR, "permlevel": 0, "if_owner": 0, "read": 1}
OTHER_RIGHTS = (
	"write",
	"create",
	"delete",
	"submit",
	"cancel",
	"amend",
	"report",
	"export",
	"import",
	"share",
	"print",
	"email",
	"select",
	"mask",
)
# rights that make a row more than an Administrator read row, so not this app's
GRANTING_RIGHTS = ("write", "create", "delete", "submit", "cancel", "amend")
# columns of a Custom DocPerm row that are not part of the rule itself
BOOKKEEPING = ("name", "creation", "modified", "modified_by", "owner", "idx", "docstatus")


def apply_flow_visibility(show=None):
	"""Make the site match the switch. `show` defaults to the saved setting."""
	if not frappe.db.exists("Module Def", FLOW_MODULE):
		return
	if show is None:
		show = frappe.db.get_single_value(SETTINGS, "afficher_flow", cache=False)
	state = _load_state()
	if show:
		_show(state)
	else:
		_hide(state)
	frappe.db.set_single_value(SETTINGS, "etat_flow", json.dumps(state) if any(state.values()) else None)
	_clear_caches()


def show_flow():
	"""before_uninstall: give the site its Flow back, whatever the setting says."""
	apply_flow_visibility(show=True)


def flow_doctypes():
	"""The Flow DocTypes that carry permissions; child tables follow their parent."""
	return frappe.get_all("DocType", filters={"module": FLOW_MODULE, "istable": 0}, pluck="name")


def is_own_row(row) -> bool:
	"""An Administrator-only read row, the one this app writes."""
	return (
		row.role == ADMINISTRATOR
		and not row.permlevel
		and not row.if_owner
		and row.read
		and not any(row.get(right) for right in GRANTING_RIGHTS)
	)


def _hide(state):
	for doctype in flow_doctypes():
		rows = frappe.get_all("Custom DocPerm", filters={"parent": doctype}, fields=["*"])
		own = [row for row in rows if is_own_row(row)]
		if len(rows) == 1 and own:
			continue
		for row in rows:
			if row not in own:
				state["permissions"].append({k: v for k, v in row.items() if k not in BOOKKEEPING})
			frappe.delete_doc("Custom DocPerm", row.name, ignore_permissions=True, force=True)
		_insert_own_row(doctype)

	for name in frappe.get_all("Workspace", filters={"module": FLOW_MODULE, "is_hidden": 0}, pluck="name"):
		frappe.db.set_value("Workspace", name, "is_hidden", 1, update_modified=False)
		state["workspaces"].append(name)

	for name in frappe.get_all("Flow Trigger", filters={"enabled": 1}, pluck="name"):
		frappe.db.set_value("Flow Trigger", name, "enabled", 0, update_modified=False)
		state["triggers"].append(name)

	_delete_shares()


def _show(state):
	for doctype in flow_doctypes():
		for row in frappe.get_all("Custom DocPerm", filters={"parent": doctype}, fields=["*"]):
			if is_own_row(row):
				frappe.delete_doc("Custom DocPerm", row.name, ignore_permissions=True, force=True)

	for row in state["permissions"]:
		key = {k: row.get(k) for k in ("parent", "role", "permlevel", "if_owner")}
		if frappe.db.exists("DocType", row.get("parent")) and not frappe.db.exists("Custom DocPerm", key):
			frappe.get_doc({**row, "doctype": "Custom DocPerm"}).insert(ignore_permissions=True)

	for name in state["workspaces"]:
		if frappe.db.exists("Workspace", name):
			frappe.db.set_value("Workspace", name, "is_hidden", 0, update_modified=False)

	for name in state["triggers"]:
		if frappe.db.exists("Flow Trigger", name):
			frappe.db.set_value("Flow Trigger", name, "enabled", 1, update_modified=False)

	for key in state:
		state[key] = []


def _insert_own_row(doctype):
	frappe.get_doc(
		{
			"doctype": "Custom DocPerm",
			"parent": doctype,
			"parenttype": "DocType",
			"parentfield": "permissions",
			**OWN_ROW,
			**dict.fromkeys(OTHER_RIGHTS, 0),
		}
	).insert(ignore_permissions=True)


def _delete_shares():
	"""Delete the shares of Flow documents. Through the document where it still exists, so Flow's
	own DocShare hook tells its live relay that the access is gone."""
	shares = frappe.get_all(
		"DocShare",
		filters={"share_doctype": ["in", flow_doctypes()]},
		fields=["name", "share_doctype", "share_name"],
	)
	for share in shares:
		if share.share_name and frappe.db.exists(share.share_doctype, share.share_name):
			doc = frappe.get_doc("DocShare", share.name)
			doc.flags.ignore_share_permission = True
			doc.delete(ignore_permissions=True)
		else:
			frappe.db.delete("DocShare", {"name": share.name})


def _load_state():
	saved = frappe.db.get_single_value(SETTINGS, "etat_flow", cache=False)
	state = json.loads(saved) if saved else {}
	return {key: list(state.get(key) or []) for key in ("permissions", "workspaces", "triggers")}


def _clear_caches():
	"""Permissions, metadata, boot and desktop caches, now and once the change is committed, so
	no request caches the old state in between. Flow's own trigger cache too."""
	frappe.clear_cache()
	frappe.db.after_commit.add(frappe.clear_cache)
	try:
		from frappe.flow.triggers.triggers import clear_trigger_cache
	except ImportError:
		return
	clear_trigger_cache()
