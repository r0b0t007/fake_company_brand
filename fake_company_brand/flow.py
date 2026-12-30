"""Show or hide Frappe's Flow assistant from Fake Company Brand Settings (CHW-386).

Off (the default) leaves Flow to Administrator alone:

- every DocType of the Flow module gets one Custom DocPerm row of this app, Administrator read.
  Frappe ignores a DocType's standard DocPerms once it has Custom DocPerms, and Administrator
  bypasses them, so nobody else reads it, and the Flow button and launcher (both gated on reading
  Flow Session) go. What the DocType had before (standard or its own rows) is kept as a baseline;
- the Flow workspaces are hidden (`Workspace.is_hidden`, which migrate keeps);
- enabled Flow Triggers are switched off, since a trigger runs as a user and starts its sessions
  without a permission check;
- Flow Agents open to people without a Flow role go back to Flow users only, since those chats
  skip permissions: Chat Access « Guests » or « Website Users » (the `public` check on Frappe
  versions before Chat Access, which became « Guests »). Showing Flow puts a site agent's value
  back and has Frappe write the agents apps declare in code again from that code;
- Flow Knowledge Sources stop their daily auto sync;
- shares of Flow documents are deleted, since one share is enough for `has_permission` on the
  DocType to answer yes.

On undoes all of it from the saved state. An item that cannot be put back (a role or user gone,
a trigger that no longer validates) is logged and kept in the state for the next show, so it
never stops a show or an uninstall. Both are idempotent: they run after install, after every
migrate, after another app is installed and on each save of the settings.

The state is kept in the hidden Single "Fake Company Brand Flow State" (a long text, so its size
is no practical limit), written without touching any `modified`. It travels with backups. Each run
saves one, so a missing state means it was lost (or Flow was never hidden): then a lone row shaped
exactly like the app's is taken as the app's, so Flow is neither kept hidden nor left "on" for
nobody. A state that cannot be read stops both directions until it is fixed.
"""

import json

import frappe
from frappe import _

SETTINGS = "Fake Company Brand Settings"
STATE_DOCTYPE = "Fake Company Brand Flow State"
FLOW_MODULE = "Flow"
ADMINISTRATOR = "Administrator"
STANDARD = "standard"
FLOW_USERS_ONLY = "Flow Users"
# what a remembered agent with no recorded Chat Access was: public, which Frappe made « Guests »
WAS_PUBLIC = "Guests"

STATE_LISTS = (
	"own_rows",
	"pending_permissions",
	"workspaces",
	"triggers",
	"agents",
	"knowledge_sources",
	"shares",
)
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
# columns of a row that are bookkeeping, not part of the rule itself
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
SHARE_FIELDS = (
	"share_doctype",
	"share_name",
	"user",
	"everyone",
	"read",
	"write",
	"share",
	"submit",
	"owner",
)


def apply_flow_visibility(show=None):
	"""Make the site match the switch. `show` defaults to the saved setting."""
	if not frappe.db.exists("Module Def", FLOW_MODULE):
		return
	# locks the state row, so two runs at once do not both act on the same old state
	saved = _saved_state(for_update=True)
	state = _parse_state(saved)
	# every run saves a state, even an empty one: none at all means it was lost (or never hidden)
	lost = not saved
	if show is None:
		show = frappe.db.get_single_value(SETTINGS, "afficher_flow", cache=False)
	if show:
		_show(state, lost)
	else:
		_hide(state, lost)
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
	"""The saved state, or an empty one when nothing is saved."""
	return _parse_state(_saved_state())


def _saved_state(for_update=False):
	return frappe.db.get_single_value(STATE_DOCTYPE, "state", cache=False, for_update=for_update)


def _parse_state(saved):
	"""A saved value that cannot be read stops here: acting without it could record the app's own
	rows as the site's, and saving over it would lose it."""
	state = {}
	if saved:
		try:
			state = json.loads(saved)
			if not isinstance(state, dict):
				raise ValueError("not an object")
		except ValueError:
			frappe.throw(
				_(
					"L'état enregistré de l'assistant Flow ({0}) est illisible. Corrigez-le ou videz-le "
					"avant d'afficher ou de masquer Flow."
				).format(_(STATE_DOCTYPE)),
				title=_("État Flow illisible"),
			)
	loaded = {key: list(state.get(key) or []) for key in STATE_LISTS}
	loaded["baseline"] = dict(state.get("baseline") or {})
	return loaded


def save_state(state):
	frappe.db.set_single_value(STATE_DOCTYPE, "state", json.dumps(state, default=str), update_modified=False)


def is_own_shape(row) -> bool:
	"""Exactly the row this app writes. Only used when the state was lost."""
	return (
		row.get("role") == ADMINISTRATOR
		and all(int(row.get(k) or 0) == v for k, v in OWN_ROW.items() if k != "role")
		and not any(row.get(right) for right in OTHER_RIGHTS)
	)


def _hide(state, lost=False):
	own_rows = set(state["own_rows"])
	for doctype in flow_doctypes():
		rows = frappe.get_all("Custom DocPerm", filters={"parent": doctype}, fields=["*"])
		if lost and len(rows) == 1 and is_own_shape(rows[0]):
			# the state went missing while hidden: this is the app's row, not the site's
			own_rows.add(rows[0].name)
			state["own_rows"].append(rows[0].name)
		if doctype not in state["baseline"]:
			# first hide of this DocType: keep what it had, then leave only this app's row
			theirs = [row for row in rows if row.name not in own_rows]
			state["baseline"][doctype] = [_strip(row) for row in theirs] or STANDARD
			for row in theirs:
				frappe.delete_doc("Custom DocPerm", row.name, ignore_permissions=True, force=True)
		# rows added next to this app's row while hidden are the site's choice: left alone
		if not any(row.name in own_rows for row in rows):
			state["own_rows"].append(_insert_own_row(doctype))

	if lost:
		# which workspaces this app hid went with the state: the Flow ones are taken as its own
		state["workspaces"] = frappe.get_all("Workspace", {"module": FLOW_MODULE}, pluck="name")
	_switch("Workspace", {"module": FLOW_MODULE, "is_hidden": 0}, "is_hidden", 1, state["workspaces"])
	_switch("Flow Trigger", {"enabled": 1}, "enabled", 0, state["triggers"])
	_close_agents(state["agents"])
	_switch("Flow Knowledge Source", {"auto_sync": 1}, "auto_sync", 0, state["knowledge_sources"])
	_delete_shares(state)


def _show(state, lost=False):
	if lost:
		# the state went missing while hidden: a lone row shaped like the app's is the app's
		for doctype in flow_doctypes():
			rows = frappe.get_all("Custom DocPerm", filters={"parent": doctype}, fields=["*"])
			if len(rows) == 1 and is_own_shape(rows[0]):
				frappe.delete_doc("Custom DocPerm", rows[0].name, ignore_permissions=True, force=True)
		# which workspaces were hidden went with it; showing Flow shows its workspaces
		state["workspaces"] = frappe.get_all("Workspace", {"module": FLOW_MODULE}, pluck="name")
	for name in state["own_rows"]:
		if frappe.db.exists("Custom DocPerm", name):
			frappe.delete_doc("Custom DocPerm", name, ignore_permissions=True, force=True)

	pending = []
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
			row = {**_strip(row), "parent": doctype}
			if _rule_key(row) in present:
				continue
			if _restore_permission(row):
				present.add(_rule_key(row))
			else:
				pending.append(row)
	for row in state["pending_permissions"]:
		if not _restore_permission(row):
			pending.append(row)

	# the permissions just changed: what follows checks them (a trigger's user must read its agent)
	_clear_caches()

	for name in state["workspaces"]:
		if frappe.db.exists("Workspace", name):
			frappe.db.set_value("Workspace", name, "is_hidden", 0, update_modified=False)
	agents = _keep_failed(state["agents"], _reopen_agent)
	_resync_declared_agents()
	sources = _keep_failed(
		state["knowledge_sources"], lambda name: _set_back("Flow Knowledge Source", name, "auto_sync", 1)
	)
	triggers = _keep_failed(state["triggers"], _enable_trigger)
	shares = _keep_failed(state["shares"], _restore_share)

	for key in STATE_LISTS:
		state[key] = []
	state["baseline"] = {}
	state.update(
		pending_permissions=pending,
		agents=agents,
		knowledge_sources=sources,
		triggers=triggers,
		shares=shares,
	)


def _attempt(title, action):
	"""Run `action` in a savepoint. On error undo it, log it and return False."""
	savepoint = f"fcb_flow_{frappe.generate_hash(length=8)}"
	frappe.db.savepoint(savepoint)
	try:
		result = action()
	except Exception:
		frappe.db.rollback(save_point=savepoint)
		frappe.clear_last_message()
		frappe.log_error(title=title)
		return False
	frappe.db.release_savepoint(savepoint)
	return result is not False


def _keep_failed(items, restore):
	"""Restore each item; return the ones that could not be, to try again on the next show."""
	return [item for item in items if not _attempt(_("Flow : élément non rétabli"), lambda: restore(item))]


def _restore_permission(row):
	if not frappe.db.exists("Role", row.get("role")):
		return False
	return _attempt(
		_("Flow : droit non rétabli sur {0}").format(row.get("parent")),
		lambda: frappe.get_doc({**row, "doctype": "Custom DocPerm"}).insert(ignore_permissions=True),
	)


def _set_back(doctype, name, fieldname, value):
	if frappe.db.exists(doctype, name):
		frappe.db.set_value(doctype, name, fieldname, value, update_modified=False)


def _has_chat_access() -> bool:
	"""Frappe replaced the Flow Agent's `public` check with Chat Access (patch
	set_flow_agent_chat_access); the old column can stay behind, so ask the meta, not the table."""
	return frappe.get_meta("Flow Agent").has_field("chat_access")


def _close_agents(remembered):
	"""Agents others can chat with go back to Flow users only. A site's own agent is remembered as
	{"name", "chat_access"} (by name alone on a Frappe without Chat Access, where it was public); a
	change of it made while Flow was hidden replaces what was remembered, the site having chosen
	last. An agent an app declares in code is closed but not remembered: Frappe writes it again from
	its code after each migrate, and showing Flow asks Frappe to do so (`_resync_declared_agents`)."""
	known = {_agent_name(item): index for index, item in enumerate(remembered)}
	if not _has_chat_access():
		for name in frappe.get_all("Flow Agent", filters={"public": 1}, pluck="name"):
			frappe.db.set_value("Flow Agent", name, "public", 0, update_modified=False)
			if name not in known:
				remembered.append(name)
		return
	for agent in frappe.get_all(
		"Flow Agent",
		filters={"chat_access": ("not in", ("", FLOW_USERS_ONLY))},
		fields=["name", "chat_access", "is_system_generated"],
	):
		frappe.db.set_value("Flow Agent", agent.name, "chat_access", FLOW_USERS_ONLY, update_modified=False)
		if agent.is_system_generated:
			continue
		entry = {"name": agent.name, "chat_access": agent.chat_access}
		if agent.name in known:
			remembered[known[agent.name]] = entry
		else:
			remembered.append(entry)


def _reopen_agent(item):
	"""Put back what `_close_agents` remembered. A name alone was a public agent, hidden before
	Frappe had Chat Access: it gets « Guests », as Frappe's own patch does. An entry without a value,
	or one the running Frappe cannot express, stays closed and is kept for the next show (False).
	An agent declared in code is left to `_resync_declared_agents`."""
	name = _agent_name(item)
	if not frappe.db.exists("Flow Agent", name):
		return None
	value = item.get("chat_access") if isinstance(item, dict) else WAS_PUBLIC
	if _has_chat_access():
		if frappe.db.get_value("Flow Agent", name, "is_system_generated"):
			return None
		if not value:
			return False
		frappe.db.set_value("Flow Agent", name, "chat_access", value, update_modified=False)
	elif value == WAS_PUBLIC:
		frappe.db.set_value("Flow Agent", name, "public", 1, update_modified=False)
	else:
		# « Website Users » has no equivalent before Chat Access
		return False
	return None


def _resync_declared_agents():
	"""Agents the apps declare in code get exactly what their code says now (Frappe's after_migrate
	does the same), whatever they had when Flow was hidden."""
	try:
		from frappe.flow.lib.agent import sync_agents
	except ImportError:
		return
	_attempt(_("Flow : agents déclarés non resynchronisés"), sync_agents)


def _agent_name(item):
	return item["name"] if isinstance(item, dict) else item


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
		trigger.last_fired_at = frappe.utils.now_datetime()
	trigger.save(ignore_permissions=True)


def _delete_shares(state):
	"""Delete the shares of Flow documents, keeping each to give it back. Straight from the table,
	since DocShare would comment "un-shared" on each document, then through the DocShare on_trash
	hooks of the apps (Flow's tells its live relay that the access is gone)."""
	shares = frappe.get_all(
		"DocShare", filters={"share_doctype": ["in", flow_doctypes()]}, fields=["name", *SHARE_FIELDS]
	)
	hooks = frappe.get_hooks("doc_events").get("DocShare", {}).get("on_trash", [])
	for share in shares:
		state["shares"].append({field: share.get(field) for field in SHARE_FIELDS})
		doc = frappe.get_doc("DocShare", share.name)
		frappe.db.delete("DocShare", {"name": share.name})
		for method in hooks:
			frappe.get_attr(method)(doc, "on_trash")


def _restore_share(share):
	"""Put a share back as it was, owner included, without the "shared" comment DocShare adds."""
	if not frappe.db.exists("DocType", share["share_doctype"]):
		return
	if not frappe.db.exists(share["share_doctype"], share["share_name"]):
		return
	if share["user"] and not frappe.db.exists("User", share["user"]):
		return
	filters = {k: share[k] for k in ("share_doctype", "share_name", "user", "everyone")}
	if frappe.db.exists("DocShare", filters):
		return
	doc = frappe.new_doc("DocShare")
	doc.update(share)
	doc.creation = doc.modified = frappe.utils.now()
	doc.modified_by = frappe.session.user
	doc.set_new_name()
	doc.db_insert()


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
