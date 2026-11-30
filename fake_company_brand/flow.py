"""Show or hide Frappe's Flow assistant from Fake Company Brand Settings (CHW-386).

Off (the default) leaves Flow to Administrator alone:

- every DocType of the Flow module gets one Custom DocPerm row of this app, Administrator read.
  Frappe ignores a DocType's standard DocPerms once it has Custom DocPerms, and Administrator
  bypasses them, so nobody else reads it, and the Flow button and launcher (both gated on reading
  Flow Session) go. What the DocType had before (standard or its own rows) is kept as a baseline;
- the Flow workspaces are hidden (`Workspace.is_hidden`, which migrate keeps);
- enabled Flow Triggers are switched off, since a trigger runs as a user and starts its sessions
  without a permission check;
- public Flow Agents are made private, since Guest chats with a public agent skip permissions;
- Flow Knowledge Sources stop their daily auto sync;
- shares of Flow documents are deleted, since one share is enough for `has_permission` on the
  DocType to answer yes.

On undoes all of it from the saved state. Both are idempotent: they run after install, after
every migrate, after another app is installed and on each save of the settings.

The state lives in a global default (`tabDefaultValue`), not in the settings form: it travels
with database backups and saving it does not touch the settings' `modified`.
"""

import json

import frappe
from frappe.utils import now_datetime

SETTINGS = "Fake Company Brand Settings"
FLOW_MODULE = "Flow"
ADMINISTRATOR = "Administrator"
STATE_KEY = "fake_company_brand_flow_state"
STANDARD = "standard"

STATE_LISTS = ("own_rows", "workspaces", "triggers", "agents", "knowledge_sources", "shares")
# the row this app writes: Administrator, read, and nothing else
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
RULE_KEY = ("role", "permlevel", "if_owner")
# columns of a row that are bookkeeping, not part of the rule or share itself
BOOKKEEPING = (
	"name",
	"creation",
	"modified",
	"modified_by",
	"owner",
	"idx",
	"docstatus",
	"_user_tags",
	"_comments",
	"_assign",
	"_liked_by",
)
SHARE_FIELDS = ("share_doctype", "share_name", "user", "everyone", "read", "write", "share", "submit")


def apply_flow_visibility(show=None):
	"""Make the site match the switch. `show` defaults to the saved setting."""
	if not frappe.db.exists("Module Def", FLOW_MODULE):
		return
	if show is None:
		show = frappe.db.get_single_value(SETTINGS, "afficher_flow", cache=False)
	state = load_state()
	if show:
		_show(state)
	else:
		_hide(state)
	save_state(state)
	_clear_caches()


def after_app_install(app_name):
	"""after_app_install: the hook passes the app's name, which must not be read as `show`."""
	apply_flow_visibility()


def show_flow():
	"""before_uninstall: give the site its Flow back, whatever the setting says."""
	apply_flow_visibility(show=True)


def flow_doctypes():
	"""The Flow DocTypes that carry permissions; child tables follow their parent."""
	return frappe.get_all("DocType", filters={"module": FLOW_MODULE, "istable": 0}, pluck="name")


def load_state():
	"""The saved state, or an empty one. Bad data is logged and ignored, so migrate goes on."""
	saved = frappe.db.get_value("DefaultValue", {"parent": "__global", "defkey": STATE_KEY}, "defvalue")
	state = {}
	if saved:
		try:
			state = json.loads(saved)
			if not isinstance(state, dict):
				raise ValueError("not an object")
		except ValueError:
			frappe.log_error(title="Fake Company Brand: unreadable Flow state", message=saved)
			state = {}
	loaded = {key: list(state.get(key) or []) for key in STATE_LISTS}
	loaded["baseline"] = dict(state.get("baseline") or {})
	return loaded


def save_state(state):
	empty = not state["baseline"] and not any(state[key] for key in STATE_LISTS)
	frappe.db.set_global(STATE_KEY, None if empty else json.dumps(state, default=str))


def _hide(state):
	own_rows = set(state["own_rows"])
	for doctype in flow_doctypes():
		rows = frappe.get_all("Custom DocPerm", filters={"parent": doctype}, fields=["*"])
		if doctype not in state["baseline"]:
			# first hide of this DocType: keep what it had, then leave only this app's row
			theirs = [row for row in rows if row.name not in own_rows]
			state["baseline"][doctype] = [_strip(row) for row in theirs] or STANDARD
			for row in theirs:
				frappe.delete_doc("Custom DocPerm", row.name, ignore_permissions=True, force=True)
		# rows added next to this app's row while hidden are the site's choice: left alone
		if not any(row.name in own_rows for row in rows):
			state["own_rows"].append(_insert_own_row(doctype))

	_switch("Workspace", {"module": FLOW_MODULE, "is_hidden": 0}, "is_hidden", 1, state["workspaces"])
	_switch("Flow Trigger", {"enabled": 1}, "enabled", 0, state["triggers"])
	_switch("Flow Agent", {"public": 1}, "public", 0, state["agents"])
	_switch("Flow Knowledge Source", {"auto_sync": 1}, "auto_sync", 0, state["knowledge_sources"])
	_delete_shares(state)


def _show(state):
	for name in state["own_rows"]:
		if frappe.db.exists("Custom DocPerm", name):
			frappe.delete_doc("Custom DocPerm", name, ignore_permissions=True, force=True)

	for doctype, baseline in state["baseline"].items():
		if not frappe.db.exists("DocType", doctype):
			continue
		present = {_rule_key(row) for row in frappe.get_all("Custom DocPerm", {"parent": doctype}, ["*"])}
		if baseline == STANDARD:
			# nothing to put back, unless rows were added while hidden: then the standard rules
			# go in next to them, as Role Permission Manager does, so Flow is not on but unusable
			rows = frappe.get_all("DocPerm", {"parent": doctype}, ["*"]) if present else []
		else:
			rows = baseline
		for row in rows:
			if _rule_key(row) not in present:
				frappe.get_doc({**_strip(row), "doctype": "Custom DocPerm", "parent": doctype}).insert(
					ignore_permissions=True
				)
				present.add(_rule_key(row))

	for name in state["workspaces"]:
		if frappe.db.exists("Workspace", name):
			frappe.db.set_value("Workspace", name, "is_hidden", 0, update_modified=False)
	for name in state["agents"]:
		if frappe.db.exists("Flow Agent", name):
			frappe.db.set_value("Flow Agent", name, "public", 1, update_modified=False)
	for name in state["knowledge_sources"]:
		if frappe.db.exists("Flow Knowledge Source", name):
			frappe.db.set_value("Flow Knowledge Source", name, "auto_sync", 1, update_modified=False)
	for name in state["triggers"]:
		_enable_trigger(name)
	for share in state["shares"]:
		_restore_share(share)

	for key in STATE_LISTS:
		state[key] = []
	state["baseline"] = {}


def _switch(doctype, filters, fieldname, value, remembered):
	for name in frappe.get_all(doctype, filters=filters, pluck="name"):
		frappe.db.set_value(doctype, name, fieldname, value, update_modified=False)
		if name not in remembered:
			remembered.append(name)


def _insert_own_row(doctype):
	return (
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": doctype,
				"parenttype": "DocType",
				"parentfield": "permissions",
				**OWN_ROW,
				**dict.fromkeys(OTHER_RIGHTS, 0),
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


def _enable_trigger(name):
	"""Through the document, so it is validated (its user may have gone). A scheduled trigger
	counts from now, or every one of them would fire at the first tick."""
	if not frappe.db.exists("Flow Trigger", name):
		return
	trigger = frappe.get_doc("Flow Trigger", name)
	if trigger.enabled:
		return
	trigger.enabled = 1
	if trigger.event == "Scheduled":
		trigger.last_fired_at = now_datetime()
	try:
		trigger.save(ignore_permissions=True)
	except frappe.ValidationError:
		frappe.clear_last_message()
		frappe.log_error(title=f"Fake Company Brand: Flow Trigger {name} left disabled")


def _delete_shares(state):
	"""Delete the shares of Flow documents, keeping each to give it back. Through the document
	where it still exists, so Flow's own DocShare hook tells its live relay the access is gone."""
	shares = frappe.get_all(
		"DocShare", filters={"share_doctype": ["in", flow_doctypes()]}, fields=["name", *SHARE_FIELDS]
	)
	for share in shares:
		state["shares"].append({field: share.get(field) for field in SHARE_FIELDS})
		if share.share_name and frappe.db.exists(share.share_doctype, share.share_name):
			doc = frappe.get_doc("DocShare", share.name)
			doc.flags.ignore_share_permission = True
			doc.delete(ignore_permissions=True)
		else:
			frappe.db.delete("DocShare", {"name": share.name})


def _restore_share(share):
	if not frappe.db.exists(share["share_doctype"], share["share_name"]):
		return
	if share["user"] and not frappe.db.exists("User", share["user"]):
		return
	filters = {k: share[k] for k in ("share_doctype", "share_name", "user", "everyone")}
	if frappe.db.exists("DocShare", filters):
		return
	doc = frappe.new_doc("DocShare")
	doc.update(share)
	doc.flags.ignore_share_permission = True
	doc.insert(ignore_permissions=True)


def _strip(row):
	return {k: v for k, v in dict(row).items() if k not in BOOKKEEPING}


def _rule_key(row):
	return tuple(int(row.get(k) or 0) if k != "role" else row.get(k) for k in RULE_KEY)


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
