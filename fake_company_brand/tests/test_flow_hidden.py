import frappe
from frappe.permissions import setup_custom_perms
from frappe.tests import IntegrationTestCase

from fake_company_brand.flow import ADMINISTRATOR, SETTINGS, flow_doctypes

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


def _agent():
	model = frappe.get_doc(
		{
			"doctype": "Flow Model",
			"title": "Flow Switch Model",
			"model_id": "openai/gpt-4o-mini",
			"enabled": 1,
		}
	).insert(ignore_permissions=True)
	return (
		frappe.get_doc(
			{
				"doctype": "Flow Agent",
				"title": "Flow Switch Agent",
				"model": model.name,
				"instructions": "x",
				"enabled": 1,
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


class TestFlowHidden(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		# registered first so it runs last, after the rollback: no cache keeps the test state
		cls.addClassCleanup(frappe.clear_cache)
		super().setUpClass()
		frappe.set_user("Administrator")
		_make_user(SYSTEM_MANAGER, "System Manager")
		_make_user(FLOW_USER, "Flow User")
		_make_user(SHARED_WITH)
		cls.agent = _agent()

	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		self.was_shown = frappe.db.get_single_value(SETTINGS, "afficher_flow", cache=False)

	def tearDown(self):
		frappe.set_user("Administrator")
		_set_flow(self.was_shown)
		super().tearDown()

	def assertCannotRead(self, user, doctype):
		self.assertFalse(frappe.has_permission(doctype, "read", user=user), f"{user} reads {doctype}")

	def test_off_no_system_manager_or_flow_user_reads_a_flow_doctype(self):
		_set_flow(0)
		for user in (SYSTEM_MANAGER, FLOW_USER):
			for doctype in CHECKED_DOCTYPES:
				with self.subTest(user=user, doctype=doctype):
					self.assertCannotRead(user, doctype)
		# every DocType of the module, not only the ones listed above
		for doctype in flow_doctypes():
			with self.subTest(doctype=doctype):
				self.assertCannotRead(SYSTEM_MANAGER, doctype)
				rows = frappe.get_all("Custom DocPerm", filters={"parent": doctype}, pluck="role")
				self.assertEqual(rows, [ADMINISTRATOR])

	def test_off_twice_changes_nothing(self):
		_set_flow(0)
		before = frappe.get_all("Custom DocPerm", filters={"parent": ["in", flow_doctypes()]}, pluck="name")
		_set_flow(0)
		after = frappe.get_all("Custom DocPerm", filters={"parent": ["in", flow_doctypes()]}, pluck="name")
		self.assertEqual(sorted(before), sorted(after))

	def test_off_removes_shares_and_the_access_they_gave(self):
		session = frappe.get_doc({"doctype": "Flow Session", "agent": self.agent}).insert(
			ignore_permissions=True
		)
		frappe.share.add_docshare(
			"Flow Session", session.name, SHARED_WITH, read=1, flags={"ignore_share_permission": 1}
		)
		self.assertTrue(frappe.db.exists("DocShare", {"share_doctype": "Flow Session", "user": SHARED_WITH}))

		_set_flow(0)

		self.assertFalse(frappe.db.exists("DocShare", {"share_doctype": "Flow Session", "user": SHARED_WITH}))
		self.assertCannotRead(SHARED_WITH, "Flow Session")

	def test_triggers_are_switched_off_then_back_on(self):
		_set_flow(1)
		trigger = self._trigger("Flow Switch Trigger", enabled=1)
		left_off = self._trigger("Flow Switch Trigger Off", enabled=0)

		_set_flow(0)
		self.assertEqual(frappe.db.get_value("Flow Trigger", trigger, "enabled"), 0)

		_set_flow(1)
		self.assertEqual(frappe.db.get_value("Flow Trigger", trigger, "enabled"), 1)
		# a trigger that was already off stays off
		self.assertEqual(frappe.db.get_value("Flow Trigger", left_off, "enabled"), 0)

	def test_off_replaces_custom_docperms_copied_before(self):
		_set_flow(1)
		# what Role Permission Manager does on its first change to a DocType
		setup_custom_perms("Flow Session")
		frappe.clear_cache(doctype="Flow Session")
		self.assertTrue(frappe.has_permission("Flow Session", "read", user=SYSTEM_MANAGER))

		_set_flow(0)
		rows = frappe.get_all("Custom DocPerm", filters={"parent": "Flow Session"}, pluck="role")
		self.assertEqual(rows, [ADMINISTRATOR])
		self.assertCannotRead(SYSTEM_MANAGER, "Flow Session")

		# switching back on gives the site its own rows back
		_set_flow(1)
		roles = frappe.get_all("Custom DocPerm", filters={"parent": "Flow Session"}, pluck="role")
		self.assertIn("System Manager", roles)
		self.assertNotIn(ADMINISTRATOR, roles)
		self.assertTrue(frappe.has_permission("Flow Session", "read", user=SYSTEM_MANAGER))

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
		self.assertTrue(frappe.has_permission("Flow Session", "read", user=SYSTEM_MANAGER))
		self.assertTrue(frappe.has_permission("Flow Session", "read", user=FLOW_USER))

	def _trigger(self, title, enabled):
		return (
			frappe.get_doc(
				{
					"doctype": "Flow Trigger",
					"title": title,
					"agent": self.agent,
					"event": "Scheduled",
					"cron_expression": "0 6 * * *",
					"prompt_template": "x",
					"run_as": "Administrator",
					"enabled": enabled,
				}
			)
			.insert(ignore_permissions=True)
			.name
		)
