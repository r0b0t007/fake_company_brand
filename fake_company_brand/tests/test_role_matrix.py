from unittest.mock import patch

import frappe
from frappe import _
from frappe.permissions import setup_custom_perms
from frappe.tests import IntegrationTestCase
from frappe.utils.modules import get_blockable_module_names

from fake_company_brand import role_matrix
from fake_company_brand.role_matrix import MODULE, apply_matrices, child_table_parents

SELLER = "_Test RM Vendeur"
STORE = "_Test RM Magasin"
OTHER = "_Test RM Autre"
SELLER_USER = "_test_rm_vendeur@example.com"
STORE_USER = "_test_rm_magasin@example.com"
CARD_USER = "_test_rm_cartes@example.com"
LEVEL = 7
REPORT = "Addresses And Contacts"


CACHED_GET_META = frappe.get_meta


def _uncached_meta():
	"""Read metadata from the database, not the shared cache: other processes of the bench (workers,
	web) can cache the committed meta again between this transaction's changes and the reads."""
	get_meta = frappe.get_meta
	return patch("frappe.get_meta", lambda doctype, cached=True: get_meta(doctype, cached=False))


def _apply(matrix):
	return apply_matrices([("test", matrix)])


def _rows(doctype, role, level=None):
	filters = {"parent": doctype, "role": role}
	if level is not None:
		filters["permlevel"] = level
	return frappe.get_all("Custom DocPerm", filters=filters, fields=["*"])


def _insert_row(doctype, role, level=0, if_owner=0, **flags):
	setup_custom_perms(doctype)
	return (
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": doctype,
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": role,
				"permlevel": level,
				"if_owner": if_owner,
				**flags,
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


def _make_user(email, *roles):
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "Test RM",
				"send_welcome_email": 0,
				"roles": [{"role": r} for r in roles],
			}
		).insert(ignore_permissions=True)
	frappe.clear_cache(user=email)
	return email


def _profile_user(email, *profiles):
	"""A user holding these Role Profiles (and only them)."""
	if frappe.db.exists("User", email):
		user = frappe.get_doc("User", email)
	else:
		user = frappe.get_doc(
			{"doctype": "User", "email": email, "first_name": "Test RM", "send_welcome_email": 0}
		)
	user.set("role_profiles", [{"role_profile": p} for p in profiles])
	user.save(ignore_permissions=True)
	frappe.clear_cache(user=email)
	return email


def _blocked(user):
	return {row.module for row in frappe.get_doc("User", user).block_modules}


def _ensure_role(role):
	if not frappe.db.exists("Role", role):
		frappe.get_doc({"doctype": "Role", "role_name": role, "desk_access": 1}).insert(
			ignore_permissions=True
		)


def _standard_role():
	"""A role that some DocType grants as standard."""
	return frappe.get_all(
		"DocPerm", filters={"role": ("not in", ["System Manager", "All"])}, pluck="role", limit=1
	)[0]


def _hidden_matrix():
	return {
		"roles": [SELLER, STORE],
		"rights": {"Contact": {SELLER: "rw", STORE: "r"}, "Address": {SELLER: "r"}},
		"hidden": [
			{
				"level": LEVEL,
				"readers": {SELLER: "r", "System Manager": "rw"},
				"fields": {"Dynamic Link": ["link_title"]},
			}
		],
	}


class TestRoleMatrix(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		_ensure_role(OTHER)
		meta = _uncached_meta()
		meta.start()
		self.addCleanup(meta.stop)

	def tearDown(self):
		frappe.db.rollback()
		frappe.clear_cache()
		super().tearDown()

	def test_matrix_roles_get_exactly_their_rows(self):
		_ensure_role(SELLER)
		_ensure_role(STORE)
		# a wrong row, a duplicate, an if-owner row and a row the matrix does not ask for
		_insert_row("ToDo", SELLER, read=1, delete=1)
		_insert_row("ToDo", SELLER, read=1)
		_insert_row("ToDo", SELLER, if_owner=1, read=1)
		_insert_row("Note", SELLER, read=1)

		_apply({"roles": [SELLER, STORE], "rights": {"ToDo": {SELLER: "rwc", STORE: "r"}}})

		rows = _rows("ToDo", SELLER)
		self.assertEqual(len(rows), 1)
		row = rows[0]
		self.assertEqual(
			(row.read, row.write, row.create, row.share, row.delete, row.report, row.if_owner),
			(1, 1, 1, 1, 0, 1, 0),
		)
		self.assertEqual(row.submit, 0, "ToDo cannot be submitted")
		self.assertFalse(_rows("Note", SELLER))
		self.assertEqual(len(_rows("ToDo", STORE)), 1)

		# taken out of the matrix: its rows go
		_apply({"roles": [SELLER, STORE], "rights": {"ToDo": {SELLER: "rwc"}}})
		self.assertFalse(_rows("ToDo", STORE))

	def test_view_code_has_no_report_or_export(self):
		_apply({"roles": [STORE], "rights": {"ToDo": {STORE: "v"}}})
		row = _rows("ToDo", STORE)[0]
		self.assertEqual((row.read, row.select, row.print, row.report, row.export), (1, 1, 1, 0, 0))

		_apply({"roles": [STORE], "rights": {"ToDo": {STORE: "l"}}})
		row = _rows("ToDo", STORE)[0]
		self.assertEqual((row.read, row.select, row.print), (0, 1, 0))

	def test_import_code_sets_import(self):
		_apply({"roles": [STORE], "rights": {"ToDo": {STORE: "rwci"}}})
		row = _rows("ToDo", STORE)[0]
		self.assertEqual((row.read, row.write, row.create, row["import"]), (1, 1, 1, 1))

		_apply({"roles": [STORE], "rights": {"ToDo": {STORE: "rwc"}}})
		self.assertEqual(_rows("ToDo", STORE)[0]["import"], 0)

	def test_standard_rows_are_or_ed_in_and_never_removed(self):
		setup_custom_perms("ToDo")
		all_row = frappe.db.get_value("Custom DocPerm", {"parent": "ToDo", "role": "All", "permlevel": 0})
		# as if ERPNext had granted more since the custom rows were copied
		frappe.db.set_value("Custom DocPerm", all_row, {"write": 0, "delete": 0, "export": 1})
		for name in frappe.get_all(
			"Custom DocPerm", {"parent": "ToDo", "role": "System Manager"}, pluck="name"
		):
			frappe.delete_doc("Custom DocPerm", name, ignore_permissions=True, force=True)
		site_row = _insert_row("ToDo", OTHER, read=1)

		_apply({"roles": [SELLER], "rights": {"ToDo": {SELLER: "r"}}})

		refreshed = frappe.get_doc("Custom DocPerm", all_row)
		self.assertEqual((refreshed.write, refreshed.delete), (1, 1), "standard grants come back")
		self.assertEqual(refreshed.export, 1, "a grant the site added is kept")
		self.assertTrue(_rows("ToDo", "System Manager", 0), "a missing standard row is added")
		self.assertTrue(frappe.db.exists("Custom DocPerm", site_row), "other roles' rows are kept")

	def test_child_table_fields_open_on_every_parent(self):
		self.assertTrue({"Contact", "Address"} <= set(child_table_parents("Dynamic Link")))
		summary = _apply(_hidden_matrix())  # creates the roles
		self.assertFalse([w for w in summary["warnings"] if "not found" in w])
		seller = _make_user(SELLER_USER, SELLER)
		store = _make_user(STORE_USER, STORE)

		ps = frappe.db.get_value(
			"Property Setter",
			{"doc_type": "Dynamic Link", "field_name": "link_title", "property": "permlevel"},
			["value", "module"],
			as_dict=True,
		)
		self.assertEqual((int(ps.value), ps.module), (LEVEL, MODULE))
		self.assertEqual(frappe.get_meta("Dynamic Link").get_field("link_title").permlevel, LEVEL)

		for parent in ("Contact", "Address"):
			self.assertEqual(len(_rows(parent, SELLER, LEVEL)), 1, parent)
			self.assertIn(LEVEL, frappe.get_meta(parent).get_permlevel_access("read", user=seller), parent)
			self.assertIn(
				"link_title",
				frappe.get_meta("Dynamic Link").get_permitted_fieldnames(parenttype=parent, user=seller),
			)
		# the store reads Contact, but is not a reader
		self.assertFalse(_rows("Contact", STORE, LEVEL))
		self.assertNotIn(LEVEL, frappe.get_meta("Contact").get_permlevel_access("read", user=store))
		self.assertNotIn(
			"link_title",
			frappe.get_meta("Dynamic Link").get_permitted_fieldnames(parenttype="Contact", user=store),
		)
		# no level row where the reader cannot read the parent at all
		self.assertFalse(_rows("Event", SELLER, LEVEL))
		# a standard role reader gets its row where it reads the parent, remembered to undo it
		self.assertEqual(_rows("Contact", "System Manager", LEVEL)[0].write, 1)
		state = role_matrix._load_state()
		self.assertIn(["Contact", "System Manager", LEVEL], state["granted"])

		# the group goes: its setter and the rows it gave go with it
		_apply({"roles": [SELLER, STORE], "rights": {"Contact": {SELLER: "rw"}}})
		self.assertFalse(
			frappe.db.exists(
				"Property Setter", {"doc_type": "Dynamic Link", "field_name": "link_title", "module": MODULE}
			)
		)
		self.assertFalse(_rows("Contact", SELLER, LEVEL))
		self.assertFalse(_rows("Contact", "System Manager", LEVEL))
		self.assertTrue(_rows("Contact", "System Manager", 0), "its level 0 row stays")

	def test_reader_without_level_zero_is_reported(self):
		summary = _apply(
			{
				"roles": [SELLER],
				"rights": {},
				"hidden": [{"level": LEVEL, "readers": {SELLER: "r"}, "fields": {"ToDo": ["description"]}}],
			}
		)
		self.assertFalse(_rows("ToDo", SELLER, LEVEL))
		self.assertEqual(summary["readers_without_level_0"], [f"{SELLER}: ToDo level {LEVEL}"])

	def test_tables_are_never_hidden_and_helpers_take_computed_parent_fields(self):
		if "erpnext" not in frappe.get_installed_apps():
			self.skipTest("needs ERPNext DocTypes")
		summary = _apply(
			{
				"roles": [SELLER],
				"hidden": [
					{
						"level": LEVEL,
						"readers": {},
						"fields": {
							"Delivery Note": ["taxes", "*currency"],
							"Delivery Note Item": ["*currency"],
							"Bin": ["*valuation"],
							"Stock Ledger Entry": ["*valuation"],
						},
					}
				],
			}
		)
		self.assertTrue(any("is a table" in w for w in summary["warnings"]))

		def level(doctype, fieldname):
			return frappe.get_meta(doctype).get_field(fieldname).permlevel

		self.assertEqual(level("Delivery Note", "taxes"), 0)
		self.assertEqual(level("Delivery Note", "discount_amount"), 0, "an input field stays open")
		self.assertEqual(level("Delivery Note", "grand_total"), LEVEL)
		self.assertEqual(level("Delivery Note Item", "rate"), LEVEL, "child rows keep their values")
		self.assertEqual(level("Bin", "valuation_rate"), LEVEL, "Float valuation fields count")
		self.assertEqual(level("Bin", "stock_value"), LEVEL)
		self.assertEqual(level("Bin", "actual_qty"), 0)
		self.assertEqual(level("Stock Ledger Entry", "stock_queue"), LEVEL)

	def test_first_group_keeps_a_field(self):
		_apply(
			{
				"roles": [SELLER],
				"hidden": [
					{"level": LEVEL, "readers": {}, "fields": {"ToDo": ["description"]}},
					{"level": LEVEL + 1, "readers": {}, "fields": {"ToDo": ["description"]}},
				],
			}
		)
		self.assertEqual(frappe.get_meta("ToDo").get_field("description").permlevel, LEVEL)

	def test_report_roles_are_its_own_plus_the_matrix(self):
		own = frappe.get_all("Has Role", {"parenttype": "Report", "parent": REPORT}, pluck="role")
		self.assertTrue(own)
		_ensure_role(SELLER)
		for _i in range(2):
			frappe.get_doc({"doctype": "Custom Role", "report": REPORT, "roles": [{"role": SELLER}]}).insert(
				ignore_permissions=True
			)

		_apply({"roles": [SELLER], "reports": {REPORT: [SELLER]}})

		names = frappe.get_all("Custom Role", {"report": REPORT}, pluck="name")
		self.assertEqual(len(names), 1)
		roles = [r.role for r in frappe.get_doc("Custom Role", names[0]).roles]
		self.assertEqual(set(roles), {*own, SELLER})

		# no longer listed: the matrix role leaves, the report's own roles stay
		_apply({"roles": [SELLER], "reports": {}})
		roles = [r.role for r in frappe.get_doc("Custom Role", names[0]).roles]
		self.assertEqual(set(roles), set(own))

	def test_settings_are_set_once_and_only_when_empty(self):
		frappe.db.set_single_value("Website Settings", {"title_prefix": "", "app_name": "Déjà là"})
		matrix = {
			"settings": {
				"Website Settings": {
					"title_prefix": "_Test RM",
					"app_name": "_Test RM",
					"_test_rm_missing_field": "x",
				}
			}
		}
		summary = _apply(matrix)
		self.assertEqual(frappe.db.get_single_value("Website Settings", "title_prefix"), "_Test RM")
		self.assertEqual(frappe.db.get_single_value("Website Settings", "app_name"), "Déjà là")
		self.assertEqual(summary["settings_pending"], 1)
		state = role_matrix._load_state()
		self.assertIn("Website Settings.title_prefix", state["settings"])
		self.assertNotIn("Website Settings._test_rm_missing_field", state["settings"])

		# a value cleared later by a user is left alone
		frappe.db.set_single_value("Website Settings", "title_prefix", "")
		_apply(matrix)
		self.assertEqual(frappe.db.get_single_value("Website Settings", "title_prefix"), "")

	def test_settings_of_a_fixture_single_come_back_after_each_sync(self):
		matrix = {"settings": {"Website Settings": {"title_prefix": "_Test RM"}}}
		frappe.db.set_single_value("Website Settings", "title_prefix", "")
		with patch.object(role_matrix, "_fixture_doctypes", return_value={"Website Settings"}):
			_apply(matrix)
			# the fixture sync rewrites the single without the field
			frappe.db.set_single_value("Website Settings", "title_prefix", "")
			_apply(matrix)
			self.assertEqual(frappe.db.get_single_value("Website Settings", "title_prefix"), "_Test RM")
			# a value the fixture carries is left alone
			frappe.db.set_single_value("Website Settings", "title_prefix", "Autre")
			_apply(matrix)
			self.assertEqual(frappe.db.get_single_value("Website Settings", "title_prefix"), "Autre")

	def test_other_roles_reading_a_hidden_level_are_reported(self):
		_ensure_role(SELLER)
		_insert_row("ToDo", OTHER, level=LEVEL, read=1)
		summary = _apply(
			{
				"roles": [SELLER],
				"rights": {"ToDo": {SELLER: "r"}},
				"hidden": [{"level": LEVEL, "readers": {SELLER: "r"}, "fields": {"ToDo": ["description"]}}],
			}
		)
		self.assertTrue(any(OTHER in w and "not readers" in w for w in summary["warnings"]))

	def test_reserved_and_standard_roles_cannot_be_matrix_roles(self):
		for role in ("System Manager", "All"):
			with self.assertRaises(frappe.ValidationError, msg=role):
				_apply({"roles": [role]})
		# a role that a DocType grants as standard would lose its rows
		with self.assertRaises(frappe.ValidationError):
			_apply({"roles": [_standard_role()]})

	def test_guard_refetches_hidden_inputs_of_new_and_rekeyed_rows(self):
		_apply(
			{
				"roles": [SELLER, STORE],
				"rights": {"Contact": {SELLER: "rwc", STORE: "rwc"}},
				"hidden": [
					{
						"level": LEVEL,
						"readers": {SELLER: "rw"},
						"fields": {"Contact Phone": ["is_primary_phone"]},
						"guard": {
							"row_keys": ["phone"],
							"refetch_always": {"Contact Phone": ["is_primary_mobile_no"]},
							"submit_requires": {"Contact Phone": "is_primary_mobile_no"},
						},
					}
				],
			}
		)
		contact = frappe.get_doc(
			{
				"doctype": "Contact",
				"first_name": "_Test RM Garde",
				"phone_nos": [
					{"phone": "0600000001", "is_primary_phone": 1},
					{"phone": "0600000002", "is_primary_phone": 0},
				],
			}
		).insert(ignore_permissions=True)

		def edited(user):
			frappe.set_user(user)
			doc = frappe.get_doc("Contact", contact.name)
			doc._doc_before_save = frappe.get_doc("Contact", contact.name)
			doc._action = "save"
			doc.phone_nos[1].phone = "0600000009"  # re-keyed row
			doc.append("phone_nos", {"phone": "0600000003", "is_primary_phone": 1})  # new row
			for row in doc.phone_nos:
				row.is_primary_mobile_no = 1
			role_matrix.guard_rows(doc)
			return doc

		try:
			store = edited(_make_user(STORE_USER, STORE))
			self.assertEqual([r.is_primary_phone for r in store.phone_nos], [1, None, None])
			self.assertEqual([r.is_primary_mobile_no for r in store.phone_nos], [None, None, None])
			store._action = "submit"
			with self.assertRaises(frappe.PermissionError):
				role_matrix.guard_rows(store)

			# a user who writes the level is left alone
			seller = edited(_make_user(SELLER_USER, SELLER))
			self.assertEqual([r.is_primary_phone for r in seller.phone_nos], [1, 0, 1])
		finally:
			frappe.set_user("Administrator")

	def test_guard_runs_on_a_real_save_for_restricted_users_only(self):
		_apply(
			{
				"roles": [SELLER, STORE],
				"rights": {"Contact": {SELLER: "rwc", STORE: "rwc"}},
				"hidden": [
					{
						"level": LEVEL,
						"readers": {SELLER: "rw"},
						"fields": {"Contact Phone": ["is_primary_phone"]},
						"guard": {
							# a phone row needs a contact of that first name: a rule only a save can show
							"require_existing": {
								"Contact Phone": {"doctype": "Contact", "match": {"first_name": "phone"}}
							}
						},
					}
				],
			}
		)
		contact = frappe.get_doc({"doctype": "Contact", "first_name": "_Test RM Sauvegarde"}).insert(
			ignore_permissions=True
		)
		try:
			for user, refused in (
				(_make_user(STORE_USER, STORE), True),
				(_make_user(SELLER_USER, SELLER), False),
			):
				frappe.set_user(user)
				doc = frappe.get_doc("Contact", contact.name)
				doc.append("phone_nos", {"phone": "0600000077"})
				if refused:
					with self.assertRaises(frappe.PermissionError):
						doc.save()
				else:
					doc.save()
					self.assertEqual(len(doc.phone_nos), 1)
		finally:
			frappe.set_user("Administrator")

	def test_profiles_hold_exactly_their_roles(self):
		_ensure_role(SELLER)
		frappe.get_doc(
			{"doctype": "Role Profile", "role_profile": SELLER, "roles": [{"role": OTHER}]}
		).insert(ignore_permissions=True)
		_apply({"roles": [SELLER, STORE], "profiles": {SELLER: [SELLER, STORE]}})
		roles = [r.role for r in frappe.get_doc("Role Profile", SELLER).roles]
		self.assertEqual(roles, [SELLER, STORE])

	def test_second_run_changes_nothing(self):
		matrix = _hidden_matrix()
		matrix["rights"]["ToDo"] = "r"
		matrix["reports"] = {REPORT: [SELLER]}
		matrix["profiles"] = {SELLER: [SELLER]}
		matrix["modules"] = {SELLER: ["Contacts", "Printing"]}
		_apply(matrix)
		_profile_user(SELLER_USER, SELLER)
		_apply(matrix)
		summary = _apply(matrix)
		changes = {
			k: v for k, v in summary.items() if not isinstance(v, list) and k != "settings_pending" and v
		}
		self.assertEqual(changes, {})

	def test_bad_data_stops_the_run(self):
		for matrix in (
			{"roles": [SELLER], "rights": {"ToDo": {SELLER: "rq"}}},
			{"roles": [SELLER], "rights": {"ToDo": {STORE: "r"}}},
			{"roles": [SELLER], "hidden": [{"level": 0, "fields": {}}]},
			{"roles": [SELLER], "hidden": [{"level": 3, "fields": {"ToDo": ["*money"]}}]},
			{"roles": [SELLER], "reports": {REPORT: [STORE]}},
			{"roles": [SELLER], "unknown": {}},
			{"roles": [SELLER], "modules": {SELLER: "Contacts"}},
		):
			with self.assertRaises(frappe.ValidationError, msg=str(matrix)):
				_apply(matrix)

	def test_rerun_is_for_system_managers_only(self):
		_make_user(STORE_USER, STORE if frappe.db.exists("Role", STORE) else OTHER)
		frappe.set_user(STORE_USER)
		try:
			with self.assertRaises(frappe.PermissionError):
				role_matrix.apply_role_matrix()
		finally:
			frappe.set_user("Administrator")

	# modules

	def _modules_matrix(self):
		return {
			"roles": [SELLER, STORE],
			"profiles": {SELLER: [SELLER], STORE: [STORE]},
			"modules": {SELLER: ["Contacts", "Printing", "Website"], STORE: ["Website", "Email"]},
		}

	def test_profile_users_see_only_their_modules(self):
		matrix = self._modules_matrix()
		_apply(matrix)
		_profile_user(SELLER_USER, SELLER)
		_apply(matrix)
		user = frappe.get_doc("User", SELLER_USER)
		self.assertEqual(user.module_profile, SELLER)
		blocked = _blocked(SELLER_USER)
		self.assertTrue({"Automation", "Geo", "Integrations", "Workflow", "Email"} <= blocked)
		self.assertFalse({"Contacts", "Printing", "Website"} & blocked)
		profile = {row.module for row in frappe.get_doc("Module Profile", SELLER).block_modules}
		self.assertEqual(profile, blocked)

	def test_several_profiles_block_only_what_all_block(self):
		matrix = self._modules_matrix()
		_apply(matrix)
		_profile_user(SELLER_USER, SELLER, STORE)
		_apply(matrix)
		self.assertIsNone(frappe.get_doc("User", SELLER_USER).module_profile)
		blocked = _blocked(SELLER_USER)
		self.assertFalse({"Contacts", "Printing", "Website", "Email"} & blocked)
		self.assertIn("Automation", blocked)

	def test_a_user_without_the_profile_gets_the_modules_back(self):
		matrix = self._modules_matrix()
		_apply(matrix)
		_profile_user(SELLER_USER, SELLER)
		_apply(matrix)
		_profile_user(SELLER_USER)
		_apply(matrix)
		user = frappe.get_doc("User", SELLER_USER)
		self.assertIsNone(user.module_profile)
		self.assertEqual(_blocked(SELLER_USER), set())

	def test_a_user_saved_later_gets_the_modules_of_the_profile(self):
		matrix = self._modules_matrix()
		_apply(matrix)
		context = frappe._dict(
			modules=matrix["modules"],
			known=set(get_blockable_module_names()),
			owned=set(matrix["modules"]),
			managed=set(),
		)
		with patch.object(role_matrix, "_installed_module_context", return_value=context):
			_profile_user(STORE_USER, STORE)
		self.assertEqual(frappe.get_doc("User", STORE_USER).module_profile, STORE)
		self.assertIn("Contacts", _blocked(STORE_USER))
		self.assertNotIn("Email", _blocked(STORE_USER))

	def test_unknown_modules_are_reported(self):
		matrix = self._modules_matrix()
		matrix["modules"][SELLER].append("_Test RM Module Inexistant")
		summary = _apply(matrix)
		self.assertTrue(any("_Test RM Module Inexistant" in w for w in summary["warnings"]))

	def test_a_user_who_loses_several_profiles_gets_the_modules_back(self):
		matrix = self._modules_matrix()
		_apply(matrix)
		_profile_user(SELLER_USER, SELLER, STORE)
		_apply(matrix)
		self.assertIn("Automation", _blocked(SELLER_USER))
		_profile_user(SELLER_USER)
		_apply(matrix)
		self.assertEqual(_blocked(SELLER_USER), set())

	def test_a_profile_no_longer_listed_is_removed(self):
		matrix = self._modules_matrix()
		_apply(matrix)
		_profile_user(SELLER_USER, SELLER)
		_apply(matrix)
		del matrix["modules"][SELLER]
		summary = _apply(matrix)
		user = frappe.get_doc("User", SELLER_USER)
		self.assertIsNone(user.module_profile)
		self.assertEqual(_blocked(SELLER_USER), set())
		self.assertFalse(frappe.db.exists("Module Profile", SELLER))
		self.assertEqual(summary["module_profiles_deleted"], 1)

	def test_a_changed_list_applies_again_at_once(self):
		"""Outside tests a Module Profile save locks it until a worker job runs: the engine unlocks."""
		matrix = self._modules_matrix()
		in_test = frappe.flags.in_test
		frappe.flags.in_test = False
		try:
			_apply(matrix)
			matrix["modules"][SELLER].append("Email")
			_apply(matrix)
		finally:
			frappe.flags.in_test = in_test
		blocked = {row.module for row in frappe.get_doc("Module Profile", SELLER).block_modules}
		self.assertNotIn("Email", blocked)
		# a lock left by a run whose job never ran (workers stopped, rollback) does not stop the next
		frappe.get_doc("Module Profile", SELLER).lock()
		matrix["modules"][SELLER].remove("Email")
		_apply(matrix)
		self.assertFalse(frappe.get_doc("Module Profile", SELLER).is_locked)

	def test_a_user_that_cannot_be_saved_does_not_stop_the_run(self):
		matrix = self._modules_matrix()
		_apply(matrix)
		_profile_user(SELLER_USER, SELLER)
		matrix["modules"][SELLER].append("Email")
		from frappe.core.doctype.user.user import User

		with patch.object(User, "validate_user_image", side_effect=frappe.ValidationError("exemple")):
			summary = _apply(matrix)
		self.assertTrue(any(SELLER_USER in w for w in summary["warnings"]))
		blocked = {row.module for row in frappe.get_doc("Module Profile", SELLER).block_modules}
		self.assertNotIn("Email", blocked)

	# cards

	def _cards_on_page(self, matrix, user, workspace="Build", lang=None):
		"""The card labels of a workspace page as `user` gets them, with only `matrix` installed."""
		role_matrix._card_roles.clear_cache()
		previous_lang = frappe.local.lang
		frappe.set_user(user)
		if lang:
			frappe.local.lang = lang
		try:
			# the page builds the user's rights over every DocType: cached meta, or the test takes minutes
			with (
				patch("frappe.get_meta", CACHED_GET_META),
				patch.object(role_matrix, "load_matrices", return_value=[("test", matrix)]),
			):
				page = role_matrix.get_desktop_page(frappe.as_json({"name": workspace}))
		finally:
			frappe.local.lang = previous_lang
			frappe.set_user("Administrator")
			role_matrix._card_roles.clear_cache()
		return [card["label"] for card in page["cards"]["items"]]

	def test_a_card_is_kept_for_its_roles(self):
		user = _make_user(CARD_USER, "System Manager", OTHER)
		matrix = {"cards": {"Build": {"Modules": [SELLER], "Scripting": [OTHER, SELLER]}}}
		labels = self._cards_on_page(matrix, user)
		self.assertNotIn("Modules", labels)
		self.assertIn("Scripting", labels)
		self.assertIn("Views", labels)  # not listed: Frappe's own rule
		self.assertIn("Modules", self._cards_on_page(matrix, "Administrator"))

	def test_a_card_is_hidden_by_its_translated_label(self):
		user = _make_user(CARD_USER, "System Manager", OTHER)
		matrix = {"cards": {"Build": {"Customization": [SELLER]}}}
		# A stand-in French translation, for the page and the matrix alike: test sites may have no
		# compiled translations.
		french = {"Customization": "Personnalisation"}

		def translate(msg, lang=None, context=None):
			if (lang or frappe.local.lang) == "fr" and msg in french:
				return french[msg]
			return _(msg, lang=lang, context=context)

		with (
			patch("frappe.desk.desktop._", side_effect=translate),
			patch.object(role_matrix, "_", side_effect=translate),
		):
			self.assertIn("Personnalisation", self._cards_on_page({}, user, lang="fr"))
			self.assertNotIn("Personnalisation", self._cards_on_page(matrix, user, lang="fr"))

	def test_workspace_managers_see_every_card(self):
		# a page saved by an editor who does not see a card would lose it for everyone
		user = _make_user(CARD_USER, "System Manager", "Workspace Manager")
		labels = self._cards_on_page({"cards": {"Build": {"Modules": [SELLER]}}}, user)
		self.assertIn("Modules", labels)

	def test_the_desk_calls_the_matrix_page(self):
		self.assertEqual(
			frappe.get_hooks("override_whitelisted_methods").get(role_matrix.DESKTOP_PAGE, [])[-1],
			role_matrix.PAGE_OVERRIDE,
		)
		frappe.is_whitelisted(role_matrix.get_desktop_page)

	def test_another_override_of_the_page_is_reported(self):
		hooks = frappe.get_hooks

		def get_hooks(hook=None, *args, **kwargs):
			if hook == "override_whitelisted_methods":
				return {role_matrix.DESKTOP_PAGE: [role_matrix.PAGE_OVERRIDE, "other_app.page"]}
			return hooks(hook, *args, **kwargs)

		with patch("frappe.get_hooks", get_hooks):
			summary = _apply({"cards": {"Build": {"Modules": [OTHER]}}})
		self.assertTrue(any("other_app.page" in w for w in summary["warnings"]))

	def test_cards_of_several_matrices_are_joined(self):
		merged = role_matrix.merge_matrices(
			[
				("a", {"cards": {"Build": {"Modules": [SELLER]}}}),
				("b", {"cards": {"Build": {"Modules": [STORE, SELLER], "Views": [STORE]}}}),
			]
		)
		self.assertEqual(merged["cards"], {"Build": {"Modules": [SELLER, STORE], "Views": [STORE]}})

	def test_cards_that_match_nothing_are_reported(self):
		summary = _apply(
			{
				"cards": {
					"Build": {"_Test RM Carte": [OTHER], "Modules": ["_Test RM Rôle Inexistant"]},
					"_Test RM Page": {"Modules": [OTHER]},
				}
			}
		)
		for name in ("_Test RM Carte", "_Test RM Rôle Inexistant", "_Test RM Page"):
			self.assertTrue(any(name in w for w in summary["warnings"]), name)

	def test_bad_cards_hide_nothing_and_stop_the_run(self):
		user = _make_user(CARD_USER, "System Manager")
		for cards in ({"Build": {"Modules": SELLER}}, {"Build": ["Modules"]}, {"Build": {"Modules": []}}):
			with self.assertRaises(frappe.ValidationError, msg=str(cards)):
				_apply({"cards": cards})
			self.assertIn("Modules", self._cards_on_page({"cards": cards}, user))
