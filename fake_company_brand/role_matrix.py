"""Role matrix engine (CHW-110): who does what, and who sees which amounts, from data.

An app declares one or more matrices in its hooks:

    role_matrix = ["role_matrix.json"]            # a JSON file, relative to the app's package
    role_matrix = ["my_app.roles.get_matrix"]     # or a dotted path to a dict (or a function returning one)

After every migrate (and when an app that declares one is installed) the engine merges all the
matrices of the installed apps and makes the site match them. A System Manager can run it again
with `fake_company_brand.role_matrix.apply_role_matrix` (queued on the long worker). It is
idempotent: a second run changes nothing. Everything happens in the caller's transaction (migrate,
install or the background job commits it), then the caches are cleared. On a fresh site, run a migrate after installing the apps: the
install hook runs before the installing app's fixtures are synced.

Data format (every key optional; keys starting with "_" are notes and ignored)::

    {
        "roles": ["Vendeur", "Magasinier"],
        "profiles": {"Vendeur": ["Vendeur"], "Patron": ["Patron", "Responsable Import"]},
        "rights": {
            "Sales Order": {"Vendeur": "rwcs", "Magasinier": "r"},
            "Warehouse": "r",  # a code alone: every matrix role
        },
        "hidden": [
            {
                "level": 5,
                "readers": {"Patron": "rw", "System Manager": "rw"},
                "fields": {"Item": ["valuation_rate"], "Delivery Note Item": ["*valuation"]},
                "guard": {  # optional, see guard_rows
                    "row_keys": ["item_code", "uom", "conversion_factor"],
                    "copy_from": {
                        "Delivery Note Item": {
                            "link": "so_detail",
                            "from": "Sales Order Item",
                            "parent_field": "against_sales_order",
                        }
                    },
                    "same_as_source": ["uom", "conversion_factor"],
                    "refetch_always": {"Stock Reconciliation Item": ["valuation_rate"]},
                    "submit_requires": {"Purchase Receipt Item": "purchase_order_item"},
                },
            }
        ],
        "reports": {"Stock Balance": ["Patron"]},
        "settings": {"Accounts Settings": {"credit_controller": "Patron"}},
        "modules": {"Vendeur": ["Selling", "CRM", "Stock"]},
        "cards": {"Selling": {"Setup": ["Patron"]}},
    }

Rights codes (level 0): r = read, report, print, email, select, export; v = read, select, print
(no report or export: list and report views stay closed); l = select only (picked in a link
field, never opened); w = write; c = create and share; i = import (Data Import);
s = submit; x = cancel and amend; d = delete. Submit, cancel and amend are dropped on a DocType that
cannot be submitted. Reader codes (hidden levels): r = read, w = write.

What the engine does, in order:

1. Roles: creates the matrix roles that are missing (desk access, custom). Existing roles are not
   changed. A matrix role must be the client's own: Administrator, Guest, All, Desk User, System
   Manager and any role that a DocType grants as standard are refused, since the matrix owns (and
   deletes) every Custom DocPerm row of its roles.
2. Profiles: each Role Profile gets exactly the roles listed (roles that do not exist are skipped).
3. Permissions ("replace" semantics for matrix roles, "add only" for every other role):
   - on each DocType it manages (the ones in `rights`, plus the parents that get hidden-level rows)
     it first calls `frappe.permissions.setup_custom_perms`, so the DocType's standard rows are
     copied once, the way Role Permission Manager does;
   - matrix roles: exactly one Custom DocPerm row per (DocType, role, level), with the matrix flags
     and if_owner off. Duplicates go, and every Custom DocPerm row of a matrix role that the matrix
     does not ask for is deleted, on any DocType: the matrix owns its roles;
   - every other role (standard or another app's): for each standard DocPerm row of a managed
     DocType, a Custom DocPerm row with the same (role, level, if_owner) must exist, and it gets
     the standard flags OR-ed in. So rights that ERPNext, HRMS or an app add in a later version
     reach the site at the next migrate, and rights a site or an install added are kept. These
     rows are never deleted.
   Custom DocPerm replaces a DocType's standard rights: without the refresh above, the rights of
   every managed DocType would stay frozen as they were on the day of the first run. The refresh
   brings new grants, but not removals made upstream, and not new rows that a later version gives
   to a matrix role. See ADR 0002 in fake-company-infra.
4. Hidden fields: each field of a `hidden` group gets a permlevel Property Setter (marked with
   this app's module; the engine deletes its own setters that the matrix no longer asks for, and
   takes over a permlevel setter that someone else made on a listed field). The first group that
   lists a field keeps it. Helpers: "*currency" (Currency fields) and "*valuation" (any field whose
   name holds valuation, incoming_rate, outgoing_rate, stock_value or stock_queue, whatever its
   type). On a parent DocType the helpers only take read-only fields; on a child table, all.
   For a user who cannot write a level, Frappe resets its fields before validate: on a new
   document, the parent's fields (Table fields included) go back to their defaults, child rows are
   left alone; on a saved document, existing child rows get their saved values back and new child
   rows the child DocType's defaults (a rate of 0). So:
   - a Table field is never given a level (refused, logged);
   - on a parent, hide computed fields only (totals that validate recomputes). An input field
     listed by name on a parent is accepted, but a user without write at that level loses what
     they type or what a mapping filled in (fine for Item.valuation_rate, wrong for a discount);
   - hide amounts inside child tables instead, input fields included (rates): the engine's
     `guard_rows` (before_validate) then handles the saved-document cases for the users who cannot
     write the level (rules and their data in `guard_rows`): a new or re-keyed row gets its price
     inputs from the line it was made from and the other hidden fields emptied so the application
     fetches them again; a unit that differs from the source line, a row with no history, a submit
     without its source link, and header or tax rows that differ from the source documents are
     refused. The rules are saved in the state;
   - a child field's level is checked against the
     parent's permissions, and a child table can belong to many parents (Sales Taxes and Charges:
     Quotation, Sales Order, Delivery Note, Sales Invoice, POS Invoice and its template). The
     engine finds every parent (DocField and Custom Field Table options) and gives the readers
     their level rows on each one where the reader can read the parent at level 0. Elsewhere the
     amounts are hidden from everyone but Administrator, which is the point.
   A reader that is not a matrix role gets its level row added (or OR-ed) and remembered in the
   state, so the row goes again when the role is no longer a reader. List standard roles as
   readers when their users must keep seeing the amounts. Use levels no standard row or field uses
   on those DocTypes (ERPNext uses 1 and 2 in places, "All" reads level 1 on Sales Invoice): the
   engine logs a warning when it finds one.
5. Reports: one Custom Role per report listed, whose roles are the report's own roles (Has Role)
   plus the matrix roles listed. Extra Custom Roles of that report are deleted. Matrix roles are
   taken out of the Custom Roles of reports the matrix no longer lists.
6. Settings: each value is applied once, and only if the field is empty then (0 counts as empty
   for numbers and checks), through the single document (its validation and on_update run). Fields the site does not have yet are skipped and tried again at the
   next run. Applied keys are remembered in the state, so a value changed or cleared later by a
   user is left alone. Exception: a single DocType that an installed app syncs as a fixture is
   rewritten at every migrate (fields missing from the file come back empty), so its values are
   set again whenever they are empty.

7. Modules: what each profile sees in the desk navigation (sidebar, desktop icons, workspaces).
   Each profile listed gets a Module Profile of the same name that blocks every blockable module
   (every app's and every custom one) except those listed, so a module that an app adds later is
   blocked too. Each user holding that Role Profile gets that Module Profile; a user holding
   several listed profiles gets no Module Profile and blocks only what all of them block; a user
   who no longer holds any listed profile (or whose profile the matrix no longer lists) gets every
   module back, and a Module Profile no longer listed is deleted. The managed profiles and users
   are remembered in the state. Users are kept in step when they are saved (`set_user_modules` on
   User validate, which also puts back a module changed by hand) and at every run; a user that
   cannot be saved is logged and skipped.
   Blocking a module hides the way to its documents, never the documents: rights decide access.
   Modules listed in several matrices are joined.
8. Cards: a card of a workspace page (by workspace name and the card's label as the workspace
   defines it, in English) is shown only to users holding one of the roles listed. Frappe shows a
   card to whoever can read one of its links; a card listed here (ERPNext's Selling « Setup » with
   the tax and terms templates, which every seller reads to pick them) stays with the roles that
   manage it. Applied when the page loads (`get_desktop_page`, which overrides Frappe's); nothing
   is written, and the run only reports a workspace, card or role that does not exist. Roles listed
   in several matrices are joined. Administrator and Workspace Managers see every card: the desk
   drops from a saved page the cards its editor does not see. Navigation only, like modules: the
   rights still decide what a user may open, and the sidebar, a user's private copy of the page and
   a card renamed by a site customization are not covered. A changed matrix reaches the pages
   within five minutes.

Known limits: the permlevel only guards fields where Frappe filters them (forms, lists, reports,
exports, standard and builder print formats). It does not cover:
- a whitelisted method that returns a hidden amount (ERPNext's `get_item_details` returns
  valuation_rate, `get_stock_balance_for` the valuation of a stock count line), or a report or
  number card that sums it: close those through report roles, number card roles or the rights;
- the version history sent with a form (`getdoc` docinfo): the raw before/after values of a
  tracked DocType reach the browser, which only hides them on screen;
- Jinja print formats (custom_format), which print what their template prints;
- a document mapped for the form (`make_mapped_doc`: Create > Delivery Note from an order) comes
  back to the browser with its values, hidden ones included: stripping them would make the
  application fetch list prices instead of the order's;
- a saved draft edited by a user who cannot write the level: covered by `guard_rows` only for the
  row keys, links and fields the data lists;
- a document created in one call (REST, Data Import) by a user who cannot write the level: Frappe
  keeps the hidden child values it was sent with, and the guard only empties the
  `refetch_always` fields and applies its refusals (unit, source lock, existing record).
The refresh of standard rows (3.) also brings back a standard right that someone removed by hand on
a managed DocType: change rights through the matrix, not Role Permission Manager.
"""

import html
import json
import os
from collections import defaultdict

import frappe
from frappe import _
from frappe.model import no_value_fields, table_fields
from frappe.permissions import setup_custom_perms
from frappe.utils import cint, cstr, flt
from frappe.utils.caching import request_cache, site_cache
from frappe.utils.modules import get_blockable_module_names

HOOK = "role_matrix"
MODULE = "Fake Company Brand"
STATE_DOCTYPE = "Fake Company Brand Role Matrix State"
ADMINISTRATOR = "Administrator"
WORKSPACE_MANAGER = "Workspace Manager"
DESKTOP_PAGE = "frappe.desk.desktop.get_desktop_page"
PAGE_OVERRIDE = "fake_company_brand.role_matrix.get_desktop_page"

KEYS = ("roles", "profiles", "rights", "hidden", "reports", "settings", "modules", "cards")
CODES = {
	"r": ("read", "report", "print", "email", "select", "export"),
	"v": ("read", "select", "print"),
	"l": ("select",),
	"w": ("write",),
	"c": ("create", "share"),
	"i": ("import",),
	"s": ("submit",),
	"x": ("cancel", "amend"),
	"d": ("delete",),
}
LEVEL_CODES = {"r": ("read",), "w": ("write",)}
SUBMIT_RIGHTS = ("submit", "cancel", "amend")
HELPERS = ("*currency", "*valuation")
VALUATION_MARKERS = ("valuation", "incoming_rate", "outgoing_rate", "stock_value", "stock_queue")
NUMBER_TYPES = ("Check", "Int", "Float", "Currency", "Percent")
GUARD_KEYS = (
	"row_keys",
	"copy_from",
	"copy_fields",
	"same_as_source",
	"refetch_always",
	"submit_requires",
	"require_existing",
	"source_lock",
)
# what the guard copies from a row's source line: the price inputs; the rest is fetched again
COPY_FIELDS = (
	"rate",
	"price_list_rate",
	"discount_percentage",
	"discount_amount",
	"rate_with_margin",
	"margin_type",
	"margin_rate_or_amount",
)
# roles every user or the system holds: a matrix role owns all its rows, these cannot be owned
RESERVED_ROLES = ("Administrator", "Guest", "All", "Desk User", "System Manager")


def after_migrate():
	apply_matrices()


def after_app_install(app_name):
	"""after_app_install: an app that brings a matrix gets it applied at once."""
	if frappe.get_hooks(HOOK, app_name=app_name):
		apply_matrices()


@frappe.whitelist(methods=["POST"])
def apply_role_matrix():
	"""Apply the matrices again, for a System Manager, on the long queue (it can take a while).
	The summary lands in the state DocType."""
	frappe.only_for("System Manager")
	frappe.enqueue(
		"fake_company_brand.role_matrix.apply_matrices",
		queue="long",
		job_id="fcb_role_matrix",
		deduplicate=True,
	)
	return _("La matrice des rôles sera appliquée en arrière-plan.")


def load_matrices():
	"""[(source, matrix)] of every installed app's `role_matrix` hook, in app order."""
	matrices = []
	for app in frappe.get_installed_apps():
		for entry in frappe.get_hooks(HOOK, app_name=app) or []:
			matrices.append((f"{app}:{entry}", _load(app, entry)))
	return matrices


def _load(app, entry):
	if entry.endswith(".json"):
		# The path comes from an installed app's own hooks.py, never from a request; it must still
		# stay inside that app's folder.
		root = os.path.realpath(frappe.get_app_path(app))
		path = os.path.realpath(os.path.join(root, *entry.split("/")))
		if os.path.commonpath([root, path]) != root:
			frappe.throw(_("Matrice des rôles {0} hors de l'application {1}").format(entry, app))
		return frappe.get_file_json(path)
	value = frappe.get_attr(entry)
	return value() if callable(value) else value


def merge_matrices(matrices):
	"""One matrix from several. Rights of a later matrix win per (DocType, role); hidden groups
	are kept in order; report roles and profile roles are joined; the first setting value wins."""
	merged = {
		"roles": [],
		"profiles": {},
		"rights": {},
		"hidden": [],
		"reports": {},
		"settings": {},
		"modules": {},
		"cards": {},
	}
	for source, matrix in matrices:
		validate_matrix(matrix, source)
		merged["roles"] += [r for r in matrix.get("roles", []) if r not in merged["roles"]]
		for profile, roles in matrix.get("profiles", {}).items():
			current = merged["profiles"].setdefault(profile, [])
			current += [r for r in roles if r not in current]
		for doctype, by_role in matrix.get("rights", {}).items():
			if isinstance(by_role, str):
				by_role = dict.fromkeys(matrix.get("roles", []), by_role)
			merged["rights"].setdefault(doctype, {}).update(by_role)
		merged["hidden"] += matrix.get("hidden", [])
		for report, roles in matrix.get("reports", {}).items():
			current = merged["reports"].setdefault(report, [])
			current += [r for r in roles if r not in current]
		for doctype, values in matrix.get("settings", {}).items():
			for field, value in values.items():
				merged["settings"].setdefault(doctype, {}).setdefault(field, value)
		for profile, modules in matrix.get("modules", {}).items():
			current = merged["modules"].setdefault(profile, [])
			current += [m for m in modules if m not in current]
		_join_cards(merged["cards"], matrix.get("cards", {}))
	return merged


def _join_cards(merged, cards):
	for workspace, by_card in cards.items():
		for card, roles in by_card.items():
			current = merged.setdefault(workspace, {}).setdefault(card, [])
			current += [r for r in roles if r not in current]


def _fail(source, message):
	frappe.throw(_("Matrice des rôles {0} : {1}").format(source, message), title=_("Matrice invalide"))


def validate_matrix(matrix, source="matrix"):
	"""Mistakes in the data stop the run: a half-applied matrix is worse than none."""

	def fail(message):
		_fail(source, message)

	if not isinstance(matrix, dict):
		fail(_("un objet est attendu"))
	unknown = {key for key in matrix if not key.startswith("_")} - set(KEYS)
	if unknown:
		fail(_("clés inconnues {0}").format(", ".join(sorted(unknown))))
	roles = set(matrix.get("roles", []))
	for doctype, by_role in matrix.get("rights", {}).items():
		pairs = {None: by_role} if isinstance(by_role, str) else by_role
		for role, code in pairs.items():
			if role is not None and role not in roles:
				fail(_("{0} sur {1} n'est pas un rôle de la matrice").format(role, doctype))
			if not code or set(code) - set(CODES):
				fail(_("code « {0} » invalide sur {1}").format(code, doctype))
	for group in matrix.get("hidden", []):
		if cint(group.get("level")) < 1:
			fail(_("un groupe masqué doit avoir un niveau de 1 ou plus"))
		for role, code in group.get("readers", {}).items():
			if not code or set(code) - set(LEVEL_CODES):
				fail(_("code lecteur « {0} » invalide pour {1}").format(code, role))
		for doctype, specs in group.get("fields", {}).items():
			for spec in specs:
				if spec.startswith("*") and spec not in HELPERS:
					fail(_("assistant {0} inconnu sur {1}").format(spec, doctype))
		unknown = set(group.get("guard", {})) - set(GUARD_KEYS)
		if unknown:
			fail(_("clés de garde inconnues {0}").format(", ".join(sorted(unknown))))
	for role in sorted(roles & set(RESERVED_ROLES)):
		fail(_("{0} ne peut pas être un rôle de la matrice").format(role))
	for report, report_roles in matrix.get("reports", {}).items():
		if set(report_roles) - roles:
			fail(_("le rapport {0} cite des rôles hors matrice").format(report))
	for profile, modules in matrix.get("modules", {}).items():
		if not isinstance(modules, list) or not all(isinstance(m, str) and m for m in modules):
			fail(_("les modules du profil {0} doivent être une liste de noms").format(profile))
	validate_cards(matrix.get("cards", {}), source)


def validate_cards(cards, source="matrix"):
	def fail(message):
		_fail(source, message)

	if not isinstance(cards, dict):
		fail(_("« cards » doit associer un espace de travail à ses cartes"))
	for workspace, by_card in cards.items():
		if not isinstance(by_card, dict):
			fail(
				_("les cartes de l'espace de travail {0} doivent associer une carte à des rôles").format(
					workspace
				)
			)
		for card, card_roles in by_card.items():
			if (
				not card_roles
				or not isinstance(card_roles, list)
				or not all(isinstance(r, str) and r for r in card_roles)
			):
				fail(
					_("la carte {0} de {1} doit donner une liste de rôles non vide (trouvé : {2})").format(
						card, workspace, card_roles
					)
				)


def apply_matrices(matrices=None):
	"""Make the site match the matrices (all the installed apps' by default). Returns the summary.
	No commit here: migrate, app install and the background job each commit at their end, so a
	failure later in an install rolls this back too."""
	if matrices is None:
		matrices = load_matrices()
	if not matrices:
		return None
	run = _Run(merge_matrices(matrices), _load_state())
	run.apply()
	run.state["guards"] = run.guards
	_forget_guards()
	_save_state(run.state, run.summary)
	_clear_caches(run.touched)
	_log(run.summary)
	return run.summary


class _Run:
	def __init__(self, matrix, state):
		self.matrix = matrix
		self.state = state
		self.roles = set(matrix["roles"])
		self.rights = [
			df.fieldname
			for df in frappe.get_meta("Custom DocPerm").fields
			if df.fieldtype == "Check" and df.fieldname != "if_owner"
		]
		self.summary = defaultdict(int)
		self.summary["warnings"] = []
		self.summary["readers_without_level_0"] = []
		# (doctype, role, level) -> flags: matrix roles, and other roles that read a hidden level
		self.wanted = {}
		self.reader_rows = {}
		# (doctype, fieldname) -> level
		self.levels = {}
		# DocTypes whose setters or permissions changed: their cached meta goes at the end
		self.touched = set()
		# parent -> rules for the saves of users who cannot write a hidden level (see guard_rows)
		self.guards = {}

	def warn(self, message):
		self.summary["warnings"].append(message)

	def apply(self):
		self.apply_roles()
		# every user saved during the run (Role Profile syncs included) gets this matrix's modules
		frappe.flags.fcb_matrix_modules = self.module_context()
		try:
			self.apply_module_profiles()
			self.apply_profiles()
			self.apply_module_users()
		finally:
			frappe.flags.fcb_matrix_modules = None
		self.collect_rights()
		self.collect_hidden()
		self.apply_permissions()
		self.apply_property_setters()
		self.apply_reports()
		self.apply_settings()
		self.check_cards()

	def check_cards(self):
		"""Nothing to write (cards are hidden when a page loads), but a name that matches nothing is
		reported: a role that does not exist hides the card from everyone but Administrator and
		Workspace Managers, a workspace or card that does not exist hides nothing. So is another
		app's override of the page method, which would win over this app's or be skipped by it."""
		for workspace, cards in self.matrix["cards"].items():
			if not frappe.db.exists("Workspace", workspace):
				self.warn(f"cards of {workspace}: no such workspace")
				continue
			labels = set(
				frappe.get_all(
					"Workspace Link",
					filters={"parent": workspace, "parenttype": "Workspace", "type": "Card Break"},
					pluck="label",
				)
			)
			# the page sends labels translated and the desk matches cards by them: a card whose label
			# translates to the same text goes with the one listed
			language = frappe.db.get_single_value("System Settings", "language") or "en"
			by_text = defaultdict(set)
			for label in labels:
				by_text[html.unescape(_(label, lang=language))].add(label)
			for card, roles in cards.items():
				if card not in labels:
					self.warn(f"cards of {workspace}: no card {card}")
				unknown = sorted(role for role in roles if not frappe.db.exists("Role", role))
				if unknown:
					self.warn(f"card {card} of {workspace}: unknown roles {unknown}")
				same = sorted(by_text[html.unescape(_(card, lang=language))] - {card})
				if same:
					self.warn(
						f"card {card} of {workspace}: {same} read the same in {language}, hidden with it"
					)
		if self.matrix["cards"]:
			overrides = frappe.get_hooks("override_whitelisted_methods").get(DESKTOP_PAGE) or []
			if overrides[-1:] != [PAGE_OVERRIDE]:
				self.warn(f"cards: {DESKTOP_PAGE} is answered by {overrides[-1:]}, no card is hidden")
			elif len(overrides) > 1:
				self.warn(f"cards: the other overrides of {DESKTOP_PAGE} {overrides[:-1]} are skipped")

	# roles and profiles

	def apply_roles(self):
		for role in self.matrix["roles"]:
			# a matrix role owns all its Custom DocPerm rows: a role that a DocType grants as standard
			# (ERPNext's, HRMS's, an app's) would lose them
			if frappe.db.exists("DocPerm", {"role": role}):
				frappe.throw(
					_("Matrice des rôles : {0} est un rôle standard, il ne peut pas en faire partie.").format(
						role
					),
					title=_("Matrice invalide"),
				)
			if not frappe.db.exists("Role", role):
				frappe.get_doc(
					{"doctype": "Role", "role_name": role, "desk_access": 1, "is_custom": 1}
				).insert(ignore_permissions=True)
				self.summary["roles_created"] += 1

	def apply_profiles(self):
		for profile, roles in self.matrix["profiles"].items():
			missing = [r for r in roles if not frappe.db.exists("Role", r)]
			if missing:
				self.warn(f"profile {profile}: missing roles {missing} skipped")
			roles = [r for r in roles if r not in missing]
			if frappe.db.exists("Role Profile", profile):
				doc = frappe.get_doc("Role Profile", profile)
			else:
				doc = frappe.get_doc({"doctype": "Role Profile", "role_profile": profile})
			if doc.is_new() or [row.role for row in doc.roles] != roles:
				doc.set("roles", [{"role": r} for r in roles])
				doc.save(ignore_permissions=True)
				# Role Profile queues its user sync on the long worker and locks itself until the job
				# runs: sync here and unlock, so a migrate run again before the job does not fail
				doc.update_all_users()
				doc.unlock()
				self.summary["profiles_saved"] += 1

	# modules seen in the desk navigation

	def module_context(self):
		modules = self.matrix["modules"]
		return frappe._dict(
			modules=modules,
			known=set(get_blockable_module_names()),
			# Module Profiles and users the matrix manages, now or at the last run
			owned=set(modules) | set(self.state["module_profiles"]),
			managed=set(self.state["module_users"]),
		)

	def apply_module_profiles(self):
		context = frappe.flags.fcb_matrix_modules
		for profile, visible in context.modules.items():
			if profile not in self.matrix["profiles"]:
				self.warn(f"modules of {profile}: not a profile of the matrix")
			unknown = sorted(set(visible) - context.known)
			if unknown:
				self.warn(f"modules of {profile}: unknown modules {unknown} ignored")
			blocked = blocked_modules(context, profile)
			if frappe.db.exists("Module Profile", profile):
				doc = frappe.get_doc("Module Profile", profile)
			else:
				doc = frappe.get_doc({"doctype": "Module Profile", "module_profile_name": profile})
			if doc.is_new() or sorted(row.module for row in doc.block_modules) != blocked:
				doc.set("block_modules", [{"module": m} for m in blocked])
				# Module Profile queues its user sync and locks itself until the job runs. The matrix
				# syncs the users itself (below), so a lock left by an earlier run whose job has not
				# run (workers stopped, or the run rolled back) is lifted before the save, and the
				# one the save takes is lifted after it.
				if not doc.is_new():
					doc.unlock()
				doc.save(ignore_permissions=True)
				doc.unlock()
				self.summary["module_profiles_saved"] += 1

	def apply_module_users(self):
		context = frappe.flags.fcb_matrix_modules
		if not context.owned and not context.managed:
			return
		listed = set(
			frappe.get_all(
				"User Role Profile",
				filters={"parenttype": "User", "role_profile": ("in", list(context.modules) or [""])},
				pluck="parent",
			)
		)
		users = listed | context.managed
		users.update(
			frappe.get_all("User", filters={"module_profile": ("in", list(context.owned))}, pluck="name")
		)
		for name in sorted(users - {ADMINISTRATOR, "Guest"}):
			# one user that does not save (a legacy record failing a validation) is reported, and
			# does not stop the run
			frappe.db.savepoint("fcb_module_user")
			try:
				user = frappe.get_doc("User", name)
				if assign_user_modules(user, context):
					user.save(ignore_permissions=True)
					self.summary["users_modules_saved"] += 1
			except Exception:
				frappe.db.rollback(save_point="fcb_module_user")
				frappe.log_error(f"Role matrix: modules of user {name}")
				self.warn(f"modules of user {name}: not saved, see the Error Log")
		for profile in sorted(context.owned - set(context.modules)):
			# no longer listed: its users were given their modules back above
			if not frappe.db.exists("Module Profile", profile):
				continue
			if frappe.db.exists("User", {"module_profile": profile}):
				self.warn(f"module profile {profile}: still used, not deleted")
				continue
			frappe.delete_doc("Module Profile", profile, ignore_permissions=True)
			self.summary["module_profiles_deleted"] += 1
		self.state["module_profiles"] = sorted(context.modules)
		self.state["module_users"] = sorted(listed - {ADMINISTRATOR, "Guest"})

	# what the matrix asks for

	def collect_rights(self):
		for doctype, by_role in self.matrix["rights"].items():
			meta = self._meta(doctype)
			if not meta:
				continue
			if meta.istable:
				self.warn(f"rights on child table {doctype} ignored (its parent's rights apply)")
				continue
			for role, code in by_role.items():
				self.wanted[(doctype, role, 0)] = self._flags(code, meta)

	def collect_hidden(self):
		for group in self.matrix["hidden"]:
			level = cint(group["level"])
			parents = {}  # parent -> listed by name (True) or reached through a child table
			for doctype, specs in group.get("fields", {}).items():
				meta = self._meta(doctype)
				if not meta:
					continue
				fields = [f for f in self._resolve(meta, specs) if (doctype, f) not in self.levels]
				for fieldname in fields:
					self.levels[(doctype, fieldname)] = level
				if not fields:
					continue
				if meta.istable:
					for parent in child_table_parents(doctype):
						parents.setdefault(parent, False)
				else:
					parents[doctype] = True
			for parent, by_name in parents.items():
				self._check_level_free(parent, level, group.get("readers", {}))
				for role, code in group.get("readers", {}).items():
					self._add_reader(parent, role, level, code, by_name)
				self._collect_guard(parent, level, group.get("guard", {}))

	def _collect_guard(self, parent, level, guard):
		"""Compile the group's guard data for `parent`: its child tables with fields hidden at
		`level` (or a rule of their own), and its source lock."""
		tables = {}
		for df in frappe.get_meta(parent).get_table_fields():
			child = frappe.get_meta(df.options)
			# read-only ones too: some are fetched only when empty (a selling row's price_list_rate)
			hidden = [
				f.fieldname for f in child.fields if self.levels.get((child.name, f.fieldname)) == level
			]
			always = [f for f in guard.get("refetch_always", {}).get(child.name, []) if child.has_field(f)]
			required = guard.get("submit_requires", {}).get(child.name)
			existing = guard.get("require_existing", {}).get(child.name)
			source = _source_spec(guard.get("copy_from", {}).get(child.name))
			if source and not child.has_field(source["link"]):
				source = None
			if not (hidden or always or required or existing):
				continue
			keys = guard.get("row_keys", [])
			if isinstance(keys, dict):
				keys = keys.get(child.name, [])
			tables[df.fieldname] = {
				"fields": hidden,
				"row_keys": [k for k in keys if child.has_field(k)],
				"always": always,
				"copy_from": source,
				"copy_fields": guard.get("copy_fields", list(COPY_FIELDS)),
				"same_as_source": [f for f in guard.get("same_as_source", []) if child.has_field(f)],
				"submit_requires": required if required and child.has_field(required) else None,
				"require_existing": existing,
			}
		lock = guard.get("source_lock", {}).get(parent)
		if tables or lock:
			self.guards.setdefault(parent, []).append({"level": level, "tables": tables, "source_lock": lock})

	def _add_reader(self, parent, role, level, code, by_name):
		if not frappe.db.exists("Role", role):
			return
		flags = {right: 1 for letter in code for right in LEVEL_CODES[letter]}
		if role in self.roles:
			if not self.wanted.get((parent, role, 0), {}).get("read"):
				if by_name:
					# listed on purpose for another parent of the group, or a gap: shown, not warned
					self.summary["readers_without_level_0"].append(f"{role}: {parent} level {level}")
				return
			target = self.wanted
		else:
			if not _reads_level_zero(parent, role):
				return
			target = self.reader_rows
		row = target.setdefault((parent, role, level), dict.fromkeys(self.rights, 0))
		row.update(flags)

	def _resolve(self, meta, specs):
		names = []
		for spec in specs:
			if spec == "*currency":
				names += [
					df.fieldname
					for df in meta.fields
					if df.fieldtype == "Currency" and (meta.istable or df.read_only)
				]
			elif spec == "*valuation":
				names += [
					df.fieldname
					for df in meta.fields
					if df.fieldtype not in no_value_fields
					and any(marker in df.fieldname for marker in VALUATION_MARKERS)
					and (meta.istable or df.read_only)
				]
			else:
				df = meta.get_field(spec)
				if not df:
					self.warn(f"{meta.name}.{spec} not found, skipped")
				elif df.fieldtype in table_fields:
					self.warn(f"{meta.name}.{spec} is a table: never hidden (new documents would lose it)")
				else:
					names.append(spec)
		return list(dict.fromkeys(names))

	def _check_level_free(self, parent, level, readers):
		if frappe.db.exists("DocPerm", {"parent": parent, "permlevel": level}):
			self.warn(f"level {level} has standard rows on {parent}: their roles see the hidden fields")
		others = (
			set(
				frappe.get_all(
					"Custom DocPerm",
					filters={"parent": parent, "permlevel": level, "read": 1},
					pluck="role",
				)
			)
			- set(readers)
			- self.roles
		)
		if others:
			self.warn(f"level {level} on {parent} is also read by {sorted(others)}, not readers")

	# permissions

	def apply_permissions(self):
		managed = {doctype for doctype, _role, _level in [*self.wanted, *self.reader_rows]}
		for doctype in sorted(managed):
			setup_custom_perms(doctype)
			self._apply_doctype(doctype)
		self._delete_unwanted_matrix_rows()
		self._drop_old_reader_rows()

	def _apply_doctype(self, doctype):
		rows = frappe.get_all(
			"Custom DocPerm", filters={"parent": doctype}, fields=["*"], order_by="creation asc, name asc"
		)
		# matrix roles: exactly one row per (role, level)
		mine = defaultdict(list)
		for row in rows:
			if row.role in self.roles:
				mine[(row.role, row.permlevel)].append(row)
		for (dt, role, level), flags in self.wanted.items():
			if dt != doctype:
				continue
			existing = sorted(mine.get((role, level), []), key=lambda r: cint(r.if_owner))
			if existing:
				self._update_row(existing[0], {**flags, "if_owner": 0})
				for extra in existing[1:]:
					self._delete_row(extra.name, doctype)
			else:
				self._insert_row(doctype, role, level, flags)

		# other roles: the standard rows, OR-ed into the custom ones (never removed)
		others = [row for row in rows if row.role not in self.roles]
		for std in frappe.get_all("DocPerm", filters={"parent": doctype}, fields=["*"]):
			if std.role in self.roles:
				continue
			key = (std.role, cint(std.permlevel), cint(std.if_owner))
			match = next((row for row in others if _key(row) == key), None)
			flags = {right: cint(std.get(right)) for right in self.rights}
			if match:
				self._update_row(
					match, {right: cint(match.get(right)) or flags[right] for right in self.rights}
				)
			else:
				others.append(self._insert_row(doctype, std.role, key[1], flags, if_owner=key[2]))

		# readers that are not matrix roles: their hidden-level row, added or OR-ed
		granted = {tuple(entry) for entry in self.state["granted"]}
		for (dt, role, level), flags in self.reader_rows.items():
			if dt != doctype:
				continue
			match = next((row for row in others if _key(row) == (role, level, 0)), None)
			if match:
				self._update_row(match, {r: cint(match.get(r)) or flags[r] for r in self.rights})
			else:
				others.append(self._insert_row(doctype, role, level, flags))
				granted.add((doctype, role, level))
		self.state["granted"] = sorted([list(entry) for entry in granted])

	def _delete_unwanted_matrix_rows(self):
		if not self.roles:
			return
		for row in frappe.get_all(
			"Custom DocPerm",
			filters={"role": ("in", list(self.roles))},
			fields=["name", "parent", "role", "permlevel"],
		):
			if (row.parent, row.role, cint(row.permlevel)) not in self.wanted:
				self._delete_row(row.name, row.parent)

	def _drop_old_reader_rows(self):
		"""Rows this engine gave to a non-matrix reader that is no longer one go again, unless a
		standard row asks for them."""
		keep = []
		for parent, role, level in self.state["granted"]:
			if (parent, role, level) in self.reader_rows:
				keep.append([parent, role, level])
				continue
			if frappe.db.exists("DocPerm", {"parent": parent, "role": role, "permlevel": level}):
				continue
			for name in frappe.get_all(
				"Custom DocPerm",
				filters={"parent": parent, "role": role, "permlevel": level, "if_owner": 0},
				pluck="name",
			):
				self._delete_row(name, parent)
		self.state["granted"] = keep

	def _insert_row(self, doctype, role, level, flags, if_owner=0):
		doc = frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parent": doctype,
				"parenttype": "DocType",
				"parentfield": "permissions",
				"role": role,
				"permlevel": level,
				"if_owner": if_owner,
				**{right: cint(flags.get(right)) for right in self.rights},
			}
		).insert(ignore_permissions=True)
		self.summary["rows_inserted"] += 1
		self.touched.add(doctype)
		return frappe._dict(doc.as_dict())

	def _update_row(self, row, values):
		changed = {k: v for k, v in values.items() if cint(row.get(k)) != cint(v)}
		if not changed:
			return
		doc = frappe.get_doc("Custom DocPerm", row.name)
		doc.update(changed)
		doc.save(ignore_permissions=True)
		row.update(changed)
		self.summary["rows_updated"] += 1
		self.touched.add(row.parent)

	def _delete_row(self, name, doctype):
		frappe.delete_doc("Custom DocPerm", name, ignore_permissions=True, force=True)
		self.summary["rows_deleted"] += 1
		self.touched.add(doctype)

	# property setters

	def apply_property_setters(self):
		for (doctype, fieldname), level in self.levels.items():
			ps = frappe.db.get_value(
				"Property Setter",
				{
					"doc_type": doctype,
					"field_name": fieldname,
					"property": "permlevel",
					"doctype_or_field": "DocField",
				},
				["name", "value", "module"],
				as_dict=True,
			)
			if ps and ps.module == MODULE and cint(ps.value) == level:
				continue
			if ps and ps.module != MODULE:
				self.warn(f"permlevel setter {ps.name} taken over")
			if ps:
				doc = frappe.get_doc("Property Setter", ps.name)
				doc.update({"value": str(level), "module": MODULE})
			else:
				doc = frappe.get_doc(
					{
						"doctype": "Property Setter",
						"doctype_or_field": "DocField",
						"doc_type": doctype,
						"field_name": fieldname,
						"property": "permlevel",
						"property_type": "Int",
						"value": str(level),
						"module": MODULE,
						"is_system_generated": 1,
					}
				)
			doc.flags.validate_fields_for_doctype = False
			doc.save(ignore_permissions=True)
			self.summary["setters_saved"] += 1
			self.touched.add(doctype)

		for ps in frappe.get_all(
			"Property Setter",
			filters={"property": "permlevel", "module": MODULE, "doctype_or_field": "DocField"},
			fields=["name", "doc_type", "field_name"],
		):
			if (ps.doc_type, ps.field_name) not in self.levels:
				frappe.delete_doc("Property Setter", ps.name, ignore_permissions=True, force=True)
				self.summary["setters_deleted"] += 1
				self.touched.add(ps.doc_type)

	# reports

	def apply_reports(self):
		reports = self.matrix["reports"]
		for report, roles in reports.items():
			if not frappe.db.exists("Report", report):
				self.warn(f"report {report} not found, skipped")
				continue
			own = frappe.get_all(
				"Has Role", filters={"parenttype": "Report", "parent": report}, pluck="role", order_by="idx"
			)
			wanted = list(dict.fromkeys(own + [r for r in roles if frappe.db.exists("Role", r)]))
			names = frappe.get_all(
				"Custom Role", filters={"report": report}, pluck="name", order_by="creation asc, name asc"
			)
			for extra in names[1:]:
				frappe.delete_doc("Custom Role", extra, ignore_permissions=True, force=True)
				self.summary["custom_roles_deleted"] += 1
			if names:
				doc = frappe.get_doc("Custom Role", names[0])
			else:
				doc = frappe.get_doc({"doctype": "Custom Role", "report": report})
			if doc.is_new() or [row.role for row in doc.roles] != wanted:
				doc.set("roles", [{"role": r} for r in wanted])
				doc.save(ignore_permissions=True)
				self.summary["custom_roles_saved"] += 1

		if not self.roles:
			return
		for name in frappe.get_all(
			"Custom Role",
			filters=[["report", "is", "set"], ["report", "not in", list(reports) or [""]]],
			pluck="name",
		):
			doc = frappe.get_doc("Custom Role", name)
			kept = [row.role for row in doc.roles if row.role not in self.roles]
			if len(kept) == len(doc.roles):
				continue
			if kept:
				doc.set("roles", [{"role": r} for r in kept])
				doc.save(ignore_permissions=True)
				self.summary["custom_roles_saved"] += 1
			else:
				frappe.delete_doc("Custom Role", name, ignore_permissions=True, force=True)
				self.summary["custom_roles_deleted"] += 1

	# settings

	def apply_settings(self):
		applied = self.state["settings"]
		synced = _fixture_doctypes()
		for doctype, values in self.matrix["settings"].items():
			meta = self._meta(doctype)
			if not meta:
				continue
			if not meta.issingle:
				self.warn(f"settings: {doctype} is not a single DocType, skipped")
				continue
			changes = {}
			for fieldname, value in values.items():
				key = f"{doctype}.{fieldname}"
				# a single synced as a fixture is rewritten at each migrate, and the fields its file
				# does not carry come back empty: those are set again whenever they are empty
				if key in applied and doctype not in synced:
					continue
				df = meta.get_field(fieldname)
				if not df:
					self.summary["settings_pending"] += 1
					continue
				if df.fieldtype == "Link" and value and not frappe.db.exists(df.options, value):
					self.warn(f"settings: {key} = {value} not found, will try again")
					continue
				current = frappe.db.get_single_value(doctype, fieldname, cache=False)
				if _is_empty(current, df) and current != value:
					changes[fieldname] = value
				if key not in applied:
					applied.append(key)
			if changes:
				# through the document, so the settings' own validation and on_update run
				doc = frappe.get_single(doctype)
				doc.update(changes)
				doc.save(ignore_permissions=True)
				self.summary["settings_set"] += len(changes)

	# helpers

	def _meta(self, doctype):
		if not frappe.db.exists("DocType", doctype):
			self.warn(f"{doctype} not found, skipped")
			return None
		return frappe.get_meta(doctype)

	def _flags(self, code, meta):
		flags = dict.fromkeys(self.rights, 0)
		for letter in code:
			for right in CODES[letter]:
				if right in flags:
					flags[right] = 1
		if not meta.is_submittable:
			flags.update(dict.fromkeys(SUBMIT_RIGHTS, 0))
		return flags


def blocked_modules(context, profile):
	"""Sorted modules a profile blocks: every blockable module but the ones it lists."""
	return sorted(context.known - set(context.modules.get(profile) or []))


def assign_user_modules(user, context) -> bool:
	"""Give `user` the Module Profile and blocked modules of its listed Role Profiles (see 7. in
	the module notes); a user the matrix managed who holds none of them any more gets every module
	back. Returns whether anything changed."""
	if user.name in (ADMINISTRATOR, "Guest"):
		return False
	profiles = [
		row.role_profile for row in user.get("role_profiles") or [] if row.role_profile in context.modules
	]
	before = (user.module_profile or None, sorted(row.module for row in user.get("block_modules") or []))
	if profiles:
		blocked = set.intersection(*(set(blocked_modules(context, p)) for p in profiles))
		module_profile = profiles[0] if len(profiles) == 1 else None
	elif user.name in context.managed or user.module_profile in context.owned:
		blocked, module_profile = set(), None
	else:
		return False
	after = (module_profile, sorted(blocked))
	if after == before:
		return False
	user.module_profile = module_profile
	user.set("block_modules", [{"module": m} for m in after[1]])
	return True


def set_user_modules(doc, method=None):
	"""User, validate: the modules of the user's Role Profiles, as the matrices list them. Runs
	after Frappe's own copy of the Module Profile, so a module changed by hand is put back (and the
	user editing it is told)."""
	if not (doc.get("role_profiles") or doc.get("module_profile") or doc.get("block_modules")):
		return  # website users, signup: nothing to do, nothing loaded
	in_run = frappe.flags.fcb_matrix_modules
	context = in_run or _installed_module_context()
	if not (context.modules or context.owned or context.managed):
		return
	if assign_user_modules(doc, context) and not in_run and not doc.is_new():
		frappe.msgprint(
			_("Les modules visibles de {0} suivent ses profils de rôle (matrice des rôles).").format(
				frappe.bold(doc.name)
			),
			alert=True,
		)


@request_cache
def _installed_module_context():
	matrices = load_matrices()
	modules = merge_matrices(matrices)["modules"] if matrices else {}
	state = _load_state()
	return frappe._dict(
		modules=modules,
		known=set(get_blockable_module_names()),
		owned=set(modules) | set(state["module_profiles"]),
		managed=set(state["module_users"]),
	)


@frappe.whitelist()
@frappe.read_only()
def get_desktop_page(page: str):
	"""Frappe's workspace page (`frappe.desk.desktop.get_desktop_page`, overridden in hooks), less
	the cards that the matrices keep for roles the user does not hold (8. Cards)."""
	from frappe.desk.desktop import get_desktop_page as frappe_get_desktop_page

	data = frappe_get_desktop_page(page)
	cards = (data or {}).get("cards")
	if cards and cards.get("items"):
		hidden = hidden_cards(frappe.parse_json(page).get("name"))
		if hidden:
			cards["items"] = [
				card for card in cards["items"] if html.unescape(card.get("label") or "") not in hidden
			]
	return data


def hidden_cards(workspace: str) -> set[str]:
	"""Labels of the cards of `workspace` hidden from the user, translated and unescaped: the page
	sends a card's label translated, and the desk matches its blocks to the cards that way.
	Administrator and Workspace Managers see every card: a page saved by someone who does not see a
	card would lose that card for everyone."""
	user_roles = set(frappe.get_roles())
	if frappe.session.user == ADMINISTRATOR or WORKSPACE_MANAGER in user_roles:
		return set()
	return {
		html.unescape(_(card))
		for card, roles in (_card_roles().get(workspace) or {}).items()
		if not user_roles & set(roles)
	}


@site_cache(ttl=300)
def _card_roles():
	"""{workspace: {card: roles}} of the installed apps' matrices, kept five minutes per process
	(they change with a deploy). Only the cards are read and checked here. Wrong data hides
	nothing and is logged, rather than breaking every workspace page; the run at migrate refuses it
	and says why."""
	merged = {}
	try:
		for source, matrix in load_matrices():
			cards = matrix.get("cards", {})
			validate_cards(cards, source)
			_join_cards(merged, cards)
	except Exception as error:
		if isinstance(error, frappe.ValidationError):
			frappe.clear_last_message()  # the message of validate_cards' throw, not one of the request
		frappe.log_error(title=_("Matrice des rôles : cartes ignorées"), defer_insert=True)
		return {}
	return merged


def child_table_parents(child):
	"""Every DocType that holds `child` in a Table field, its own or a Custom Field."""
	parents = set(
		frappe.get_all(
			"DocField",
			filters={"fieldtype": ("in", table_fields), "options": child, "parenttype": "DocType"},
			pluck="parent",
		)
	)
	parents |= set(
		frappe.get_all(
			"Custom Field", filters={"fieldtype": ("in", table_fields), "options": child}, pluck="dt"
		)
	)
	return sorted(
		parent
		for parent in parents
		if frappe.db.exists("DocType", parent) and not frappe.get_meta(parent).istable
	)


def _fixture_doctypes():
	"""DocTypes that an installed app syncs as fixtures."""
	doctypes = set()
	for app in frappe.get_installed_apps():
		for fixture in frappe.get_hooks("fixtures", app_name=app) or []:
			doctypes.add(
				fixture.get("dt") or fixture.get("doctype") if isinstance(fixture, dict) else fixture
			)
	return doctypes


def _reads_level_zero(doctype, role):
	filters = {"parent": doctype, "role": role, "permlevel": 0, "read": 1}
	return bool(frappe.db.exists("Custom DocPerm", filters) or frappe.db.exists("DocPerm", filters))


def _key(row):
	return (row.role, cint(row.permlevel), cint(row.if_owner))


def _is_empty(value, df):
	if df.fieldtype in NUMBER_TYPES:
		return not cint(value) if df.fieldtype in ("Check", "Int") else not float(value or 0)
	return value in (None, "")


def _load_state():
	saved = frappe.db.get_single_value(STATE_DOCTYPE, "state", cache=False)
	state = {}
	if saved:
		try:
			state = json.loads(saved)
		except ValueError:
			frappe.throw(
				_("L'état enregistré de la matrice des rôles ({0}) est illisible.").format(_(STATE_DOCTYPE)),
				title=_("État illisible"),
			)
	return {
		"settings": list(state.get("settings") or []),
		"granted": list(state.get("granted") or []),
		"guards": dict(state.get("guards") or {}),
		"module_profiles": list(state.get("module_profiles") or []),
		"module_users": list(state.get("module_users") or []),
	}


def _save_state(state, summary):
	frappe.db.set_single_value(
		STATE_DOCTYPE,
		{"state": json.dumps(state, sort_keys=True), "summary": json.dumps(summary, sort_keys=True)},
		update_modified=False,
	)


def _log(summary):
	counts = {k: v for k, v in summary.items() if not isinstance(v, list)}
	message = f"Role matrix applied: {json.dumps(counts, sort_keys=True)}"
	frappe.logger("fake_company_brand").info(message)
	print(message)
	for warning in summary["warnings"]:
		frappe.logger("fake_company_brand").warning(f"Role matrix: {warning}")
		print(f"  - {warning}")


def _clear_caches(doctypes=()):
	"""Permissions and metadata now, and again once committed, so no request caches the old state.
	The DocTypes whose setters or rights changed are cleared one by one first: that also drops this worker's
	in-memory copy of their meta, which the site-wide clear leaves to the next invalidation."""
	for doctype in doctypes:
		frappe.clear_cache(doctype=doctype)
	frappe.clear_cache()
	frappe.db.after_commit.add(frappe.clear_cache)
	_card_roles.clear_cache()  # this process; the others within five minutes


def guard_rows(doc, method=None):
	"""before_validate of every DocType, with a cheap exit when the DocType has no rule.

	For a user who cannot write a hidden level, Frappe resets that level's fields of a saved
	document's child rows before validate: an existing row gets its saved values back, a new row
	the child DocType's defaults (a rate of 0). For such a user, the rules of the group's `guard`:

	- `row_keys` (a list, or {child DocType: list}): on a saved document, a new row, or a row
	  whose keys changed (item, unit, conversion factor), gets its hidden fields emptied so that
	  the application fetches them again (price list, valuation), except the `copy_fields`
	  (default: the price inputs of COPY_FIELDS) that are copied from its source line;
	- `copy_from` {child: {"link", "from", "parent_field"}} (or [link, from]): the source line,
	  read only when its document is submitted and, with `parent_field`, is the one the row names;
	- `same_as_source`: fields (unit, conversion factor) that must equal the source line's, or the
	  copied rate would apply to another unit;
	- `refetch_always` {child: [fields]}: emptied on every row, new documents included;
	- `submit_requires` {child: link}: a row without it cannot be submitted;
	- `require_existing` {child: {"doctype", "match": {field: row field}, "filters"}}: a row with no
	  such record is refused (a stock count line with no stock history: openings are the owner's);
	- `source_lock` {parent: {"rows": [table, link], "from", "fields", "tables", "unless"}}: the
	  parent `fields` and the `tables` rows must be those of the source documents the rows link to,
	  and empty when there is none (`unless` {field: other}: skip a field when the source sets the
	  other one, such as a discount amount computed from a percentage).

	Not covered: a document created in one call (REST, Data Import) by such a user keeps the hidden
	child values it was sent with, except the `refetch_always` fields.
	"""
	if doc.flags.ignore_permissions or frappe.flags.in_install or frappe.session.user == ADMINISTRATOR:
		return
	rules = _guards().get(doc.doctype)
	if not rules:
		return
	writable = doc.get_permlevel_access("write")
	before = None if doc.is_new() else doc.get_doc_before_save()
	for rule in rules:
		if rule["level"] in writable:
			continue
		for tablefield, table in rule["tables"].items():
			_guard_table(doc, before, tablefield, table)
		if rule.get("source_lock"):
			_check_source_lock(doc, rule["source_lock"])


def _guard_table(doc, before, tablefield, table):
	old_rows = {row.name: row for row in before.get(tablefield)} if before else {}
	for row in doc.get(tablefield):
		for fieldname in table["always"]:
			row.set(fieldname, None)
		source = _source_line(row, table["copy_from"]) if table["copy_from"] else None
		for fieldname in table["same_as_source"]:
			if source and _norm(row, fieldname, row.get(fieldname)) != _norm(
				row, fieldname, source.get(fieldname)
			):
				frappe.throw(
					_(
						"Ligne {0} : {1} doit rester celui de la ligne d'origine ({2}). Changez-le sur la "
						"commande, ou demandez à un utilisateur qui voit les montants."
					).format(row.idx, _(row.meta.get_label(fieldname)), source.get(fieldname)),
					frappe.PermissionError,
					title=_("Modification non autorisée"),
				)
		if table["require_existing"]:
			_check_existing(row, table["require_existing"])
		if before is None:
			continue
		old = old_rows.get(row.name)
		if old is None or any(
			_norm(row, key, old.get(key)) != _norm(row, key, row.get(key)) for key in table["row_keys"]
		):
			for fieldname in table["fields"]:
				copied = source and fieldname in table["copy_fields"] and fieldname in source
				row.set(fieldname, source.get(fieldname) if copied else None)
	required = table["submit_requires"]
	if required and doc._action == "submit":
		for row in doc.get(tablefield):
			if not row.get(required):
				frappe.throw(
					_(
						"Ligne {0} : {1} est obligatoire pour valider, car vous ne voyez pas les "
						"montants de cette ligne. Faites valider ce document par un utilisateur qui les voit."
					).format(row.idx, _(row.meta.get_label(required))),
					frappe.PermissionError,
					title=_("Validation non autorisée"),
				)


def _source_spec(spec):
	if not spec:
		return None
	if isinstance(spec, list | tuple):
		return {"link": spec[0], "from": spec[1], "parent_field": None}
	return {"link": spec["link"], "from": spec["from"], "parent_field": spec.get("parent_field")}


def _source_line(row, spec):
	"""The submitted line `row` was made from, as a dict, or None."""
	name = row.get(spec["link"])
	if not name:
		return None
	line = frappe.db.get_value(spec["from"], name, ["*"], as_dict=True)
	if not line or line.get("docstatus") != 1:
		return None
	if (
		spec["parent_field"]
		and row.get(spec["parent_field"])
		and line.parent != row.get(spec["parent_field"])
	):
		return None
	return line


def _check_existing(row, spec):
	filters = {target: row.get(field) for target, field in spec["match"].items()}
	filters.update(spec.get("filters") or {})
	if not frappe.db.exists(spec["doctype"], filters):
		frappe.throw(
			_(
				"Ligne {0} : rien n'existe encore pour cette ligne ({1}). Une ouverture se fait par un "
				"utilisateur qui voit les coûts."
			).format(row.idx, ", ".join(str(v) for v in filters.values() if v)),
			frappe.PermissionError,
			title=_("Ligne non autorisée"),
		)


def _check_source_lock(doc, lock):
	table, link = lock["rows"]
	names = sorted({row.get(link) for row in doc.get(table) if row.get(link)})
	unless = lock.get("unless") or {}

	def snapshot(source):
		# without a source document, the fields must keep their defaults (no discount, no tax)
		reference = source or frappe.new_doc(doc.doctype)
		header = {}
		for fieldname in lock.get("fields", []):
			other = unless.get(fieldname)
			if other and source and source.get(other):
				continue
			header[fieldname] = _norm(doc, fieldname, reference.get(fieldname))
		rows = {
			tablefield: sorted(
				tuple(_norm(row, f, (row.get(f) if source else None)) for f in fields)
				for row in (source.get(tablefield) if source else [])
			)
			for tablefield, fields in lock.get("tables", {}).items()
		}
		return header, rows

	def current(source):
		header = {}
		for fieldname in lock.get("fields", []):
			other = unless.get(fieldname)
			if other and source and source.get(other):
				continue
			header[fieldname] = _norm(doc, fieldname, doc.get(fieldname))
		rows = {
			tablefield: sorted(
				tuple(_norm(row, f, row.get(f)) for f in fields) for row in doc.get(tablefield)
			)
			for tablefield, fields in lock.get("tables", {}).items()
		}
		return header, rows

	sources = [frappe.get_doc(lock["from"], name) for name in names] or [None]
	for source in sources:
		if current(source) != snapshot(source):
			frappe.throw(
				_(
					"Les remises et les taxes de ce document doivent être celles de {0} {1}, que vous ne "
					"pouvez pas chiffrer. Faites-les changer par un utilisateur qui voit les coûts."
				).format(_(lock["from"]), ", ".join(names) or "-"),
				frappe.PermissionError,
				title=_("Modification non autorisée"),
			)


def _norm(doc, fieldname, value):
	"""A value as compared by the guard: None, "" and 0 alike where the type allows."""
	df = doc.meta.get_field(fieldname)
	fieldtype = df.fieldtype if df else "Data"
	if fieldtype in ("Check", "Int"):
		return cint(value)
	if fieldtype in ("Float", "Currency", "Percent"):
		return flt(value, 6)
	return cstr(value).strip()


def _guards():
	return _load_guards()


@request_cache
def _load_guards():
	"""The guard rules saved by the last run, read once per request. A state that cannot be read
	is logged and no rule applies, rather than blocking every save on the site."""
	try:
		saved = frappe.db.get_single_value(STATE_DOCTYPE, "state", cache=False)
	except frappe.DoesNotExistError:
		return {}  # before this app's migrate (no state DocType yet)
	try:
		state = json.loads(saved or "{}")
	except ValueError:
		state = None
	if not isinstance(state, dict):
		frappe.log_error(title="Role matrix: state unreadable, guard rules skipped")
		return {}
	return dict(state.get("guards") or {})


def _forget_guards():
	cache = getattr(frappe.local, "request_cache", None)
	if cache is not None:
		cache.pop(_load_guards.__wrapped__, None)
