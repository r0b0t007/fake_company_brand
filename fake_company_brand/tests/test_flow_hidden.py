import frappe
from frappe.permissions import reset_perms, setup_custom_perms
from frappe.tests import IntegrationTestCase
from frappe.utils import get_datetime, now_datetime

from fake_company_brand import flow

SETTINGS = "Fake Company Brand Settings"
STATE_DOCTYPE = "Fake Company Brand Flow State"
ADMINISTRATOR = "Administrator"
SYSTEM_MANAGER = "flow-switch-manager@example.com"
FLOW_USER = "flow-switch-member@example.com"
SHARED_WITH = "flow-switch-shared@example.com"
CHECKED_DOCTYPES = ("Flow Session", "Flow Run", "Flow Agent", "Flow Settings", "Flow Trigger")


def _make_user(email, *roles):
	user = frappe.get_doc(
		{"doctype": "User", "email": email, "first_name": email.split("@")[0], "send_welcome_email": 0}
	).insert(ignore_permissions=True)
	if roles:
		user.add_roles(*roles)
	return email


def _set_flow(show):
	"""Save the switch the way the form does, so the settings controller applies it."""
	settings = frappe.get_single(SETTINGS)
	settings.afficher_flow = int(show)
	settings.save(ignore_permissions=True)


def _chat_access_field():
	"""Frappe replaced the agent's `public` check with Chat Access; the tests run on both."""
	return frappe.get_meta("Flow Agent").has_field("chat_access")


def _access(chat_access):
	"""An agent's fields for a Chat Access value, on either Frappe."""
	if _chat_access_field():
		return {"chat_access": chat_access}
	return {"public": int(chat_access == "Guests")}


def _open_agents():
	"""Agents people without a Flow role can chat with."""
	if _chat_access_field():
		return frappe.get_all(
			"Flow Agent", {"chat_access": ["in", ["Guests", "Website Users"]]}, pluck="name", order_by="name"
		)
	return frappe.get_all("Flow Agent", {"public": 1}, pluck="name", order_by="name")


def _agent(title, chat_access="Flow Users"):
	model = frappe.db.get_value("Flow Model", {"title": "Flow Switch Model"}) or (
		frappe.get_doc(
			{
				"doctype": "Flow Model",
				"title": "Flow Switch Model",
				"model_id": "openai/gpt-4o-mini",
				"enabled": 1,
			}
		)
		.insert(ignore_permissions=True)
		.name
	)
	return (
		frappe.get_doc(
			{
				"doctype": "Flow Agent",
				"title": title,
				"model": model,
				"instructions": "x",
				"enabled": 1,
				**_access(chat_access),
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


def _site_state():
	"""What the switch manages, without the names of this app's own rows (new ones on each hide)."""
	rows = frappe.get_all(
		"Custom DocPerm",
		filters={"parent": ["in", flow.flow_doctypes()]},
		fields=["parent", "role", "permlevel", "if_owner", "read", "write", "create"],
	)
	state = flow.load_state()
	state["own_rows"] = len(state["own_rows"])
	return {
		"rows": sorted(tuple(row.values()) for row in rows),
		"state": state,
		"workspaces": frappe.get_all("Workspace", {"module": "Flow"}, ["name", "is_hidden"], order_by="name"),
		"triggers": frappe.get_all("Flow Trigger", {"enabled": 1}, pluck="name", order_by="name"),
		"open_agents": _open_agents(),
		"shares": frappe.db.count("DocShare", {"share_doctype": ["in", flow.flow_doctypes()]}),
	}


def _remembered(agent):
	"""The state's entries for one agent."""
	return [item for item in flow.load_state()["agents"] if flow._agent_name(item) == agent]


def _raw_state():
	return frappe.db.get_single_value(STATE_DOCTYPE, "state", cache=False)


def _write_raw_state(value):
	frappe.db.set_single_value(STATE_DOCTYPE, "state", value, update_modified=False)


def _lose_state():
	"""Remove the saved state, as if it had been lost."""
	_write_raw_state(None)


def _share_comments(name):
	return frappe.db.count(
		"Comment",
		{
			"reference_doctype": "Flow Session",
			"reference_name": name,
			"comment_type": ["in", ["Shared", "Unshared"]],
		},
	)


def _can_read(user, doctype):
	return frappe.has_permission(doctype, "read", user=user)


class TestFlowHidden(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		# registered first so it runs last, after the rollback: no cache keeps the test state
		cls.addClassCleanup(frappe.clear_cache)
		super().setUpClass()
		frappe.set_user(ADMINISTRATOR)
		_make_user(SYSTEM_MANAGER, "System Manager")
		_make_user(FLOW_USER, "Flow User")
		_make_user(SHARED_WITH)
		cls.agent = _agent("Flow Switch Agent")

	def setUp(self):
		super().setUp()
		frappe.set_user(ADMINISTRATOR)
		self.was_shown = frappe.db.get_single_value(SETTINGS, "afficher_flow", cache=False)
		self.before = _site_state()
		self.made = []

	def tearDown(self):
		frappe.set_user(ADMINISTRATOR)
		for doctype, name in reversed(self.made):
			frappe.db.delete("DocShare", {"share_doctype": doctype, "share_name": name})
			frappe.db.delete(doctype, {"name": name})
		_set_flow(self.was_shown)
		self.assertEqual(_site_state(), self.before, "the test left the site changed")
		super().tearDown()

	def assertCannotRead(self, user, doctype):
		self.assertFalse(_can_read(user, doctype), f"{user} reads {doctype}")

	def test_off_no_system_manager_or_flow_user_reads_a_flow_doctype(self):
		_set_flow(0)
		for user in (SYSTEM_MANAGER, FLOW_USER):
			for doctype in CHECKED_DOCTYPES:
				with self.subTest(user=user, doctype=doctype):
					self.assertCannotRead(user, doctype)
		# every DocType of the module, not only the ones listed above
		for doctype in flow.flow_doctypes():
			with self.subTest(doctype=doctype):
				self.assertCannotRead(SYSTEM_MANAGER, doctype)
				rows = frappe.get_all("Custom DocPerm", filters={"parent": doctype}, pluck="role")
				self.assertEqual(rows, [ADMINISTRATOR])
		# what the desk boots with, which gates the Flow button and the dock
		frappe.set_user(SYSTEM_MANAGER)
		self.assertNotIn("Flow Session", frappe.get_user().get_can_read())

	def test_off_twice_changes_nothing(self):
		_set_flow(0)
		before = frappe.get_all(
			"Custom DocPerm", filters={"parent": ["in", flow.flow_doctypes()]}, pluck="name"
		)
		_set_flow(0)
		after = frappe.get_all(
			"Custom DocPerm", filters={"parent": ["in", flow.flow_doctypes()]}, pluck="name"
		)
		self.assertEqual(sorted(before), sorted(after))

	def test_shares_are_removed_then_given_back(self):
		_set_flow(1)
		session = frappe.get_doc({"doctype": "Flow Session", "agent": self.agent}).insert(
			ignore_permissions=True
		)
		self.made.append(("Flow Session", session.name))
		# shared by someone else than Administrator, to check the owner comes back
		frappe.set_user(SYSTEM_MANAGER)
		frappe.share.add_docshare(
			"Flow Session", session.name, SHARED_WITH, read=1, flags={"ignore_share_permission": 1}
		)
		frappe.set_user(ADMINISTRATOR)
		shared = {"share_doctype": "Flow Session", "share_name": session.name, "user": SHARED_WITH}
		comments = _share_comments(session.name)

		_set_flow(0)
		self.assertFalse(frappe.db.exists("DocShare", shared))
		self.assertCannotRead(SHARED_WITH, "Flow Session")

		_set_flow(1)
		self.assertEqual(frappe.db.get_value("DocShare", shared, ["read", "owner"]), (1, SYSTEM_MANAGER))
		self.assertTrue(_can_read(SHARED_WITH, "Flow Session"))
		# hiding and showing is not someone sharing or un-sharing the chat
		self.assertEqual(_share_comments(session.name), comments)

	def test_triggers_are_switched_off_then_back_on(self):
		_set_flow(1)
		trigger = self._trigger("Flow Switch Trigger", enabled=1)
		left_off = self._trigger("Flow Switch Trigger Off", enabled=0)

		_set_flow(0)
		self.assertEqual(frappe.db.get_value("Flow Trigger", trigger, "enabled"), 0)

		started = now_datetime().replace(microsecond=0)
		_set_flow(1)
		self.assertEqual(frappe.db.get_value("Flow Trigger", trigger, "enabled"), 1)
		# counted from now, so it does not fire at the first tick
		fired = frappe.db.get_value("Flow Trigger", trigger, "last_fired_at")
		self.assertIsNotNone(fired)
		self.assertGreaterEqual(get_datetime(fired), started)
		# a trigger that was already off stays off
		self.assertEqual(frappe.db.get_value("Flow Trigger", left_off, "enabled"), 0)

	def test_off_replaces_custom_docperms_copied_before(self):
		_set_flow(1)
		# what Role Permission Manager does on its first change to a DocType
		setup_custom_perms("Flow Session")
		frappe.clear_cache(doctype="Flow Session")
		self.assertTrue(_can_read(SYSTEM_MANAGER, "Flow Session"))

		_set_flow(0)
		rows = frappe.get_all("Custom DocPerm", filters={"parent": "Flow Session"}, pluck="role")
		self.assertEqual(rows, [ADMINISTRATOR])
		self.assertCannotRead(SYSTEM_MANAGER, "Flow Session")

		# switching back on gives the site its own rows back
		_set_flow(1)
		roles = frappe.get_all("Custom DocPerm", filters={"parent": "Flow Session"}, pluck="role")
		self.assertIn("System Manager", roles)
		self.assertNotIn(ADMINISTRATOR, roles)
		self.assertTrue(_can_read(SYSTEM_MANAGER, "Flow Session"))
		reset_perms("Flow Session")

	def test_rows_added_while_hidden_are_kept_and_flow_stays_usable(self):
		_set_flow(1)
		_set_flow(0)
		added = frappe.get_doc(
			{"doctype": "Custom DocPerm", "parent": "Flow Session", "role": "Flow User", "read": 1}
		).insert(ignore_permissions=True)

		_set_flow(0)
		self.assertTrue(frappe.db.exists("Custom DocPerm", added.name))

		_set_flow(1)
		self.assertTrue(frappe.db.exists("Custom DocPerm", added.name))
		roles = frappe.get_all("Custom DocPerm", filters={"parent": "Flow Session"}, pluck="role")
		self.assertNotIn(ADMINISTRATOR, roles)
		# the standard rules came in next to it
		self.assertTrue(_can_read(SYSTEM_MANAGER, "Flow Session"))
		self.assertTrue(_can_read(FLOW_USER, "Flow Session"))
		reset_perms("Flow Session")

	def test_an_administrator_row_of_the_site_is_kept(self):
		_set_flow(1)
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": "Flow Session",
				"role": ADMINISTRATOR,
				"read": 1,
				"export": 0,
			}
		).insert(ignore_permissions=True)

		_set_flow(0)
		_set_flow(1)
		self.assertTrue(frappe.db.exists("Custom DocPerm", {"parent": "Flow Session", "role": ADMINISTRATOR}))
		reset_perms("Flow Session")

	def test_workspace_hidden_then_shown(self):
		workspaces = frappe.get_all("Workspace", filters={"module": "Flow"}, pluck="name")
		self.assertTrue(workspaces)

		_set_flow(0)
		for name in workspaces:
			self.assertEqual(frappe.db.get_value("Workspace", name, "is_hidden"), 1)

		_set_flow(1)
		for name in workspaces:
			self.assertEqual(frappe.db.get_value("Workspace", name, "is_hidden"), 0)

	def test_on_gives_back_the_standard_permissions(self):
		_set_flow(0)
		_set_flow(1)
		self.assertFalse(
			frappe.db.exists("Custom DocPerm", {"parent": "Flow Session", "role": ADMINISTRATOR})
		)
		self.assertTrue(_can_read(SYSTEM_MANAGER, "Flow Session"))
		self.assertTrue(_can_read(FLOW_USER, "Flow Session"))

	def test_guest_cannot_chat_with_an_agent_that_was_public(self):
		from frappe.flow.lib.session import new_session

		public = _agent("Flow Switch Public Agent", chat_access="Guests")
		self.made.append(("Flow Agent", public))

		_set_flow(0)
		self.assertNotIn(public, _open_agents())
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			new_session(public)
		frappe.set_user(ADMINISTRATOR)

		_set_flow(1)
		self.assertIn(public, _open_agents())
		if _chat_access_field():
			self.assertEqual(frappe.db.get_value("Flow Agent", public, "chat_access"), "Guests")

	def test_website_users_agent_is_closed_and_given_back(self):
		if not _chat_access_field():
			self.skipTest("this Frappe has no Chat Access on Flow Agent")
		agent = _agent("Flow Switch Website Agent", chat_access="Website Users")
		self.made.append(("Flow Agent", agent))

		_set_flow(0)
		self.assertEqual(frappe.db.get_value("Flow Agent", agent, "chat_access"), "Flow Users")
		_set_flow(0)  # idempotent: hiding again keeps what it was
		self.assertEqual(_remembered(agent), [{"name": agent, "chat_access": "Website Users"}])
		_set_flow(1)
		self.assertEqual(frappe.db.get_value("Flow Agent", agent, "chat_access"), "Website Users")

	def test_a_change_made_while_hidden_is_what_comes_back(self):
		if not _chat_access_field():
			self.skipTest("this Frappe has no Chat Access on Flow Agent")
		agent = _agent("Flow Switch Changed Agent", chat_access="Website Users")
		self.made.append(("Flow Agent", agent))

		_set_flow(0)
		# the site opens it to guests while Flow is hidden; the next run closes it again
		frappe.db.set_value("Flow Agent", agent, "chat_access", "Guests")
		flow.apply_flow_visibility()
		self.assertEqual(frappe.db.get_value("Flow Agent", agent, "chat_access"), "Flow Users")
		self.assertEqual(_remembered(agent), [{"name": agent, "chat_access": "Guests"}])
		_set_flow(1)
		self.assertEqual(frappe.db.get_value("Flow Agent", agent, "chat_access"), "Guests")

	def test_an_agent_declared_in_code_is_left_to_its_code(self):
		"""Frappe writes such an agent from its app's code after each migrate: hiding closes it every
		time, and showing leaves it to Frappe's sync (this one is declared nowhere, so it stays)."""
		if not _chat_access_field():
			self.skipTest("this Frappe has no Chat Access on Flow Agent")
		agent = _agent("Flow Switch Declared Agent", chat_access="Guests")
		self.made.append(("Flow Agent", agent))
		frappe.db.set_value("Flow Agent", agent, "is_system_generated", 1)

		_set_flow(0)
		self.assertEqual(frappe.db.get_value("Flow Agent", agent, "chat_access"), "Flow Users")
		self.assertEqual(_remembered(agent), [])
		# a migrate writes it from its code again; the after_migrate run closes it
		frappe.db.set_value("Flow Agent", agent, "chat_access", "Guests")
		flow.apply_flow_visibility()
		self.assertEqual(frappe.db.get_value("Flow Agent", agent, "chat_access"), "Flow Users")
		# remembered by an older version of this app: still not reopened by it
		state = flow.load_state()
		state["agents"].append({"name": agent, "chat_access": "Guests"})
		flow.save_state(state)
		_set_flow(1)
		self.assertEqual(frappe.db.get_value("Flow Agent", agent, "chat_access"), "Flow Users")
		self.assertEqual(_remembered(agent), [])

	def test_an_entry_without_a_value_stays_closed(self):
		if not _chat_access_field():
			self.skipTest("this Frappe has no Chat Access on Flow Agent")
		agent = _agent("Flow Switch Unknown Agent")
		self.made.append(("Flow Agent", agent))
		_set_flow(0)
		state = flow.load_state()
		state["agents"].append({"name": agent, "chat_access": None})
		flow.save_state(state)

		_set_flow(1)
		self.assertEqual(frappe.db.get_value("Flow Agent", agent, "chat_access"), "Flow Users")
		self.assertEqual(_remembered(agent), [{"name": agent, "chat_access": None}])
		# the test's own entry: out, so the site is as before
		state = flow.load_state()
		state["agents"] = [item for item in state["agents"] if flow._agent_name(item) != agent]
		flow.save_state(state)

	def test_agent_hidden_before_chat_access_is_given_back_as_guests(self):
		"""A site that hid Flow on a Frappe with the `public` check remembers the agent by name."""
		if not _chat_access_field():
			self.skipTest("this Frappe has no Chat Access on Flow Agent")
		agent = _agent("Flow Switch Old Public Agent")
		self.made.append(("Flow Agent", agent))
		_set_flow(0)
		state = flow.load_state()
		state["agents"].append(agent)
		flow.save_state(state)

		_set_flow(1)
		self.assertEqual(frappe.db.get_value("Flow Agent", agent, "chat_access"), "Guests")

	def test_knowledge_auto_sync_is_paused(self):
		base = frappe.get_doc(
			{"doctype": "Flow Knowledge Base", "name": "Flow Switch KB", "title": "Flow Switch KB"}
		)
		base.db_insert()
		self.made.append(("Flow Knowledge Base", base.name))
		source = frappe.get_doc(
			{
				"doctype": "Flow Knowledge Source",
				"name": "flow-switch-source",
				"title": "Flow Switch Source",
				"knowledge_base": base.name,
				"source_type": "DocType",
				"reference_doctype": "ToDo",
				"auto_sync": 1,
			}
		)
		source.db_insert()
		self.made.append(("Flow Knowledge Source", source.name))

		_set_flow(0)
		self.assertEqual(frappe.db.get_value("Flow Knowledge Source", source.name, "auto_sync"), 0)
		_set_flow(1)
		self.assertEqual(frappe.db.get_value("Flow Knowledge Source", source.name, "auto_sync"), 1)

	def test_the_same_settings_form_saves_twice(self):
		settings = frappe.get_single(SETTINGS)
		settings.afficher_flow = 0
		settings.save(ignore_permissions=True)
		settings.afficher_flow = 1
		settings.save(ignore_permissions=True)
		self.assertTrue(_can_read(SYSTEM_MANAGER, "Flow Session"))

	def test_after_app_install_keeps_the_switch(self):
		self.assertIn(
			"fake_company_brand.flow.after_app_install",
			frappe.get_hooks("after_app_install", app_name="fake_company_brand"),
		)
		_set_flow(0)
		flow.after_app_install("some_app")
		self.assertCannotRead(SYSTEM_MANAGER, "Flow Session")

	def test_apply_without_argument_reads_the_setting(self):
		# the after_install and after_migrate path
		frappe.db.set_single_value(SETTINGS, "afficher_flow", 1)
		flow.apply_flow_visibility()
		self.assertTrue(_can_read(SYSTEM_MANAGER, "Flow Session"))

		frappe.db.set_single_value(SETTINGS, "afficher_flow", 0)
		flow.apply_flow_visibility()
		self.assertCannotRead(SYSTEM_MANAGER, "Flow Session")

	def test_uninstall_gives_flow_back(self):
		_set_flow(0)
		hidden_by_app = flow.load_state()["workspaces"]
		flow.show_flow()
		self.assertTrue(_can_read(SYSTEM_MANAGER, "Flow Session"))
		for name in hidden_by_app:
			self.assertEqual(frappe.db.get_value("Workspace", name, "is_hidden"), 0)
		state = flow.load_state()
		self.assertFalse(state.pop("baseline"))
		self.assertFalse(any(state.values()))

	def test_a_trigger_running_as_a_flow_user_comes_back(self):
		_set_flow(1)
		trigger = self._trigger("Flow Switch Member Trigger", enabled=1, run_as=FLOW_USER)
		_set_flow(0)
		# loads the hidden permissions into the caches, as any request in between would
		self.assertCannotRead(FLOW_USER, "Flow Agent")
		_set_flow(1)
		self.assertEqual(frappe.db.get_value("Flow Trigger", trigger, "enabled"), 1)

	def test_unreadable_state_stops_hide_and_show(self):
		_set_flow(0)
		saved = _raw_state()
		_write_raw_state("{not json")
		with self.assertRaises(frappe.ValidationError):
			_set_flow(0)
		with self.assertRaises(frappe.ValidationError):
			flow.apply_flow_visibility(show=True)
		self.assertEqual(_raw_state(), "{not json")
		_write_raw_state(saved)

	def test_lost_state_does_not_leave_flow_on_for_nobody(self):
		_set_flow(0)
		rows = frappe.get_all("Custom DocPerm", filters={"parent": "Flow Session"}, pluck="name")
		# workspaces hidden by someone else than this app, to hide again at the end
		others = [
			name
			for name in frappe.get_all("Workspace", {"module": "Flow", "is_hidden": 1}, pluck="name")
			if name not in flow.load_state()["workspaces"]
		]
		_lose_state()

		# a hide takes the app's rows back instead of keeping them as the site's own
		_set_flow(0)
		self.assertEqual(
			frappe.get_all("Custom DocPerm", filters={"parent": "Flow Session"}, pluck="name"), rows
		)
		self.assertEqual(flow.load_state()["baseline"].get("Flow Session"), "standard")

		_lose_state()
		_set_flow(1)
		self.assertTrue(_can_read(SYSTEM_MANAGER, "Flow Session"))
		self.assertTrue(_can_read(FLOW_USER, "Flow Session"))
		for name in frappe.get_all("Workspace", filters={"module": "Flow"}, pluck="name"):
			self.assertEqual(frappe.db.get_value("Workspace", name, "is_hidden"), 0)
		for name in others:
			frappe.db.set_value("Workspace", name, "is_hidden", 1, update_modified=False)

	def test_a_large_state_round_trips(self):
		saved = flow.load_state()
		big = flow.load_state()
		big["shares"] = [
			{
				"share_doctype": "Flow Session",
				"share_name": f"flow-switch-{i:05d}",
				"user": f"flow-switch-{i:05d}@example.com",
				"everyone": 0,
				"read": 1,
				"write": 0,
				"share": 0,
				"submit": 0,
				"owner": ADMINISTRATOR,
			}
			for i in range(3000)
		]
		flow.save_state(big)
		self.assertEqual(flow.load_state()["shares"], big["shares"])
		flow.save_state(saved)

	def test_a_role_deleted_while_hidden_does_not_stop_show(self):
		_set_flow(1)
		role = frappe.get_doc({"doctype": "Role", "role_name": "Flow Switch Role"}).insert(
			ignore_permissions=True
		)
		setup_custom_perms("Flow Session")
		frappe.get_doc(
			{"doctype": "Custom DocPerm", "parent": "Flow Session", "role": role.name, "read": 1}
		).insert(ignore_permissions=True)
		_set_flow(0)
		frappe.delete_doc("Role", role.name, force=True, ignore_permissions=True)

		_set_flow(1)
		self.assertTrue(_can_read(SYSTEM_MANAGER, "Flow Session"))

		# the row it could not put back is tried again on the next show
		frappe.get_doc({"doctype": "Role", "role_name": "Flow Switch Role"}).insert(ignore_permissions=True)
		_set_flow(1)
		self.assertTrue(
			frappe.db.exists("Custom DocPerm", {"parent": "Flow Session", "role": "Flow Switch Role"})
		)
		reset_perms("Flow Session")
		frappe.delete_doc("Role", "Flow Switch Role", force=True, ignore_permissions=True)

	def _trigger(self, title, enabled, run_as=ADMINISTRATOR):
		name = (
			frappe.get_doc(
				{
					"doctype": "Flow Trigger",
					"title": title,
					"agent": self.agent,
					"event": "Scheduled",
					"cron_expression": "0 6 * * *",
					"prompt_template": "x",
					"run_as": run_as,
					"enabled": enabled,
				}
			)
			.insert(ignore_permissions=True)
			.name
		)
		self.made.append(("Flow Trigger", name))
		return name
