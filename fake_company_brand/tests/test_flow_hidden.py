import frappe
from frappe.tests import IntegrationTestCase

TEST_USER = "flow-hidden-test@example.com"


class TestFlowHidden(IntegrationTestCase):
	def tearDown(self):
		frappe.set_user("Administrator")
		if frappe.db.exists("User", TEST_USER):
			frappe.delete_doc("User", TEST_USER, force=True, ignore_permissions=True)
		super().tearDown()

	def _make_user(self, role):
		frappe.set_user("Administrator")
		if frappe.db.exists("User", TEST_USER):
			frappe.delete_doc("User", TEST_USER, force=True, ignore_permissions=True)
		if not frappe.db.exists("Role", role):
			frappe.get_doc({"doctype": "Role", "role_name": role}).insert(ignore_permissions=True)
		frappe.get_doc(
			{
				"doctype": "User",
				"email": TEST_USER,
				"first_name": "Flow Test",
				"send_welcome_email": 0,
				"roles": [{"role": role}],
			}
		).insert(ignore_permissions=True)
		frappe.clear_cache(user=TEST_USER)

	def test_system_manager_cannot_read_flow_session(self):
		self._make_user("System Manager")
		self.assertFalse(frappe.has_permission("Flow Session", "read", user=TEST_USER))

	def test_flow_user_cannot_read_flow_session(self):
		self._make_user("Flow User")
		self.assertFalse(frappe.has_permission("Flow Session", "read", user=TEST_USER))

	def test_administrator_can_read_flow_session(self):
		self.assertTrue(frappe.has_permission("Flow Session", "read", user="Administrator"))
