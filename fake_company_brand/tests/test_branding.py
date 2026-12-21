from unittest.mock import patch

import frappe
from frappe.gettext.translate import get_mo_path
from frappe.tests import IntegrationTestCase
from frappe.utils.jinja import get_email_from_template

from fake_company_brand import branding
from fake_company_brand.www import fcb_brand

SETTINGS = "Fake Company Brand Settings"
NAME = "Produit Test"
LOGO = "/assets/fake_company_brand/test/logo.svg"
LOGO_DARK = "/assets/fake_company_brand/test/logo-dark.svg"
MARK = "/assets/fake_company_brand/test/mark.svg"
FAVICON = "/assets/fake_company_brand/test/favicon.png"
# A small known catalog, so the tests do not depend on the site's compiled translations (a CI
# site has none): a field help whose French text names the product, a message that names it only
# in French, a bare app name the About dialog credits, and an offer of another product.
MAINTAIN_STOCK = (
	"ERPNext will make a stock ledger entry for each transaction of this item. "
	"Keep unchecked for non-stock or service items."
)
INSIGHTS_OFFER = "ERPNext and Frappe HR dashboards have new versions built with Insights."
FAKE_SOURCES = {
	(MAINTAIN_STOCK, ""),
	("ERPNext Settings", ""),
	("Get to know ERPNext", ""),
	("ERPNext", ""),
	("Frappe HR", ""),
	(INSIGHTS_OFFER, ""),
}
FAKE_FRENCH = {
	(MAINTAIN_STOCK, ""): "ERPNext créera une écriture du grand livre de stock pour chaque transaction.",
	("ERPNext Settings", ""): "Paramètres ERPNext",
	("Dock layer", "Brand Test"): "Couche du dock ERPNext",
	("ERPNext", ""): "ERPNext",
	(INSIGHTS_OFFER, ""): "Les tableaux de bord ERPNext ont une version Insights.",
}
REAL_CATALOG_MESSAGES = branding._catalog_messages
REAL_SOURCE_MESSAGES = branding._source_messages


def _fake_catalog(apps, language):
	return dict(FAKE_FRENCH) if language == "fr" else {}


STORED = [(doctype, fieldname) for doctype, fieldname in branding.STORED_FIELDS]


def _set_brand(**values):
	"""Save the settings the way the form does, every brand field cleared but the ones given."""
	settings = frappe.get_single(SETTINGS)
	for field in branding.BRAND_FIELDS:
		settings.set(field, values.get(field, ""))
	settings.masquer_powered_by = values.get("masquer_powered_by", 1)
	settings.save(ignore_permissions=True)
	return settings


def _stored():
	return {
		f"{doctype}.{fieldname}": frappe.db.get_single_value(doctype, fieldname, cache=False)
		for doctype, fieldname in STORED
	}


def _our_translations():
	return frappe.get_all(
		"Translation",
		fields=["language", "source_text", "context", "translated_text"],
		order_by="language, source_text, context",
	)


def _boot():
	return frappe._dict(
		app_logo_url="/assets/frappe/images/frappe-framework-logo.svg",
		app_data=[
			{
				"app_name": "frappe",
				"app_title": "Framework",
				"app_logo_url": "/assets/frappe/images/frappe-framework-logo.svg",
			},
			{
				"app_name": "erpnext",
				"app_title": "ERPNext",
				"app_logo_url": "/assets/erpnext/images/erpnext-logo.svg",
			},
			{
				"app_name": "hrms",
				"app_title": "Frappe HR",
				"app_logo_url": "/assets/hrms/images/frappe-hr-logo.svg",
			},
			{"app_name": "crm", "app_title": "Frappe CRM", "app_logo_url": "/assets/crm/logo.svg"},
			{"app_name": "other", "app_title": "Other App", "app_logo_url": "/assets/other/logo.svg"},
		],
	)


class TestBranding(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		# registered first so it runs last, after the rollback: no cache keeps the test state
		cls.addClassCleanup(frappe.clear_cache)
		super().setUpClass()

	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		for name, fake in (
			("_catalog_messages", _fake_catalog),
			("_source_messages", lambda apps: set(FAKE_SOURCES)),
		):
			patcher = patch.object(branding, name, fake)
			patcher.start()
			self.addCleanup(patcher.stop)
		settings = frappe.get_single(SETTINGS)
		self.saved = {field: settings.get(field) for field in branding.BRAND_FIELDS}
		self.saved["masquer_powered_by"] = settings.masquer_powered_by
		# every test starts from no brand at all
		_set_brand()
		self.stock = _stored()
		self.stock_translations = _our_translations()

	def tearDown(self):
		_set_brand(**{k: v or "" for k, v in self.saved.items()})
		super().tearDown()

	def test_empty_settings_change_nothing(self):
		_set_brand()
		self.assertEqual(_stored(), self.stock)
		self.assertEqual(_our_translations(), self.stock_translations)
		boot = _boot()
		branding.extend_bootinfo(boot)
		self.assertEqual(boot, _boot())
		self.assertIsNone(branding.update_website_context(frappe._dict(path="login")))
		self.assertEqual(branding.build_css(branding.get_brand()), "")
		self.assertIsNone(branding.fcb_brand_email_footer())

	def test_saved_brand_updates_stored_settings_and_clearing_gives_them_back(self):
		_set_brand(nom_application=NAME, logo_fond_clair=LOGO, symbole=MARK, favicon=FAVICON)
		self.assertEqual(
			_stored(),
			{
				"System Settings.app_name": NAME,
				"Website Settings.app_name": NAME,
				"Website Settings.app_logo": LOGO,
				"Website Settings.favicon": FAVICON,
				"Website Settings.splash_image": LOGO,
				"Website Settings.footer_powered": NAME,
				"Navbar Settings.app_logo": MARK,
			},
		)
		self.assertEqual(frappe.get_system_settings("app_name"), NAME)

		# a second save changes nothing
		state = branding.load_state()
		_set_brand(nom_application=NAME, logo_fond_clair=LOGO, symbole=MARK, favicon=FAVICON)
		self.assertEqual(branding.load_state(), state)

		_set_brand()
		self.assertEqual(_stored(), self.stock)

	def test_a_value_changed_by_hand_is_kept(self):
		_set_brand(nom_application=NAME)
		frappe.db.set_single_value("System Settings", "app_name", "Nom du site")
		_set_brand()
		self.assertEqual(
			frappe.db.get_single_value("System Settings", "app_name", cache=False), "Nom du site"
		)
		self.assertNotIn("System Settings.app_name", branding.load_state()["fields"])
		frappe.db.set_single_value("System Settings", "app_name", self.stock["System Settings.app_name"])

	def test_powered_by_switch(self):
		_set_brand(nom_application=NAME, masquer_powered_by=0)
		self.assertEqual(
			frappe.db.get_single_value("Website Settings", "footer_powered", cache=False),
			self.stock["Website Settings.footer_powered"],
		)
		boot = _boot()
		branding.extend_bootinfo(boot)
		self.assertEqual(boot.fake_company_brand["hidden_help_hosts"], [])

	def test_boot_carries_the_brand_and_renames_the_apps(self):
		_set_brand(nom_application=NAME, logo_fond_clair=LOGO, logo_fond_sombre=LOGO_DARK, symbole=MARK)
		boot = _boot()
		branding.extend_bootinfo(boot)

		self.assertEqual(
			boot.fake_company_brand,
			{
				"app_name": NAME,
				"logo": LOGO,
				"logo_dark": LOGO_DARK,
				"mark": MARK,
				"hidden_help_hosts": list(branding.MAKER_HOSTS),
			},
		)
		self.assertEqual(boot.app_logo_url, MARK)
		apps = {app["app_name"]: app for app in boot.app_data}
		# the product takes the brand
		self.assertEqual((apps["erpnext"]["app_title"], apps["erpnext"]["app_logo_url"]), (NAME, MARK))
		# the maker's other apps: a French name and a letter icon
		self.assertEqual(
			(apps["hrms"]["app_title"], apps["hrms"]["app_logo_url"]), ("Ressources humaines", None)
		)
		self.assertEqual((apps["frappe"]["app_title"], apps["frappe"]["app_logo_url"]), ("Paramètres", None))
		# an app named after the maker loses the word, keeps its own logo
		self.assertEqual(
			(apps["crm"]["app_title"], apps["crm"]["app_logo_url"]), ("CRM", "/assets/crm/logo.svg")
		)
		self.assertEqual(apps["other"]["app_title"], "Other App")
		# the desk script drops the help links to these hosts ("About" has no route: it stays)
		self.assertIn("frappe.io", boot.fake_company_brand["hidden_help_hosts"])

	def test_framework_is_the_product_without_erpnext(self):
		_set_brand(nom_application=NAME, symbole=MARK)
		apps = [
			{
				"app_name": "frappe",
				"app_title": "Framework",
				"app_logo_url": "/assets/frappe/images/frappe-framework-logo.svg",
			}
		]
		branding.rename_apps(apps, branding.get_brand())
		self.assertEqual((apps[0]["app_title"], apps[0]["app_logo_url"]), (NAME, MARK))

	def test_translations_created_then_removed(self):
		# the site language, French here: its catalog text with the brand name
		site_language = frappe.db.get_single_value("System Settings", "language")
		frappe.db.set_single_value("System Settings", "language", "fr")
		self.addCleanup(frappe.db.set_single_value, "System Settings", "language", site_language)
		_set_brand(nom_application=NAME)
		translations = {
			(t.language, t.source_text, t.context or ""): t.translated_text for t in _our_translations()
		}
		self.assertEqual(
			translations[("fr", MAINTAIN_STOCK, "")],
			f"{NAME} créera une écriture du grand livre de stock pour chaque transaction.",
		)
		self.assertTrue(translations[("en", MAINTAIN_STOCK, "")].startswith(f"{NAME} will make a stock"))
		self.assertEqual(translations[("fr", "ERPNext Settings", "")], f"Paramètres {NAME}")
		self.assertEqual(translations[("en", "Get to know ERPNext", "")], f"Get to know {NAME}")
		# untranslated in French: the English source with the brand name
		self.assertEqual(translations[("fr", "Get to know ERPNext", "")], f"Get to know {NAME}")
		# named only in the French text, with its context
		self.assertEqual(translations[("fr", "Dock layer", "Brand Test")], f"Couche du dock {NAME}")
		# the bare app names keep their own (the About dialog credits them), offers stay as they are
		for source in ("ERPNext", "Frappe HR", INSIGHTS_OFFER):
			for language in ("fr", "en"):
				self.assertNotIn((language, source, ""), translations)
		self.assertTrue(frappe._(MAINTAIN_STOCK, lang="fr").startswith(f"{NAME} créera"))

		# a second apply changes nothing
		before = _our_translations()
		branding.apply_branding()
		self.assertEqual(_our_translations(), before)

		# a new name replaces the texts
		_set_brand(nom_application="Autre Produit")
		self.assertEqual(
			frappe.db.get_value(
				"Translation", {"language": "fr", "source_text": "ERPNext Settings"}, "translated_text"
			),
			"Paramètres Autre Produit",
		)

		# cleared: every record goes
		_set_brand()
		self.assertEqual(_our_translations(), self.stock_translations)

	def test_a_user_taking_a_new_language_gets_the_brand_texts(self):
		"""Users made after the brand was applied (a new site's first users) read the brand name
		at once, not after the next migrate."""
		_set_brand(nom_application=NAME)
		# a language nobody on the site uses yet
		taken = set(branding.translation_languages())
		language = next(
			(code for code in frappe.get_all("Language", pluck="name", order_by="name") if code not in taken),
			None,
		)
		if not language:
			self.skipTest("every language of the site is in use")
		self.assertNotIn(language, branding.covered_languages(branding.load_state()))
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": "_test_brand_language@example.com",
				"first_name": "_Test",
				"language": language,
				"send_welcome_email": 0,
			}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.delete_doc, "User", user.name, force=True, ignore_permissions=True)
		self.assertEqual(
			frappe.db.get_value(
				"Translation", {"language": language, "source_text": "Get to know ERPNext"}, "translated_text"
			),
			f"Get to know {NAME}",
		)
		self.assertIn(language, branding.covered_languages(branding.load_state()))

		# a save that leaves the language alone, or a covered language, writes nothing
		with patch.object(branding, "_apply") as apply:
			user.reload()
			user.last_name = "Langue"
			user.save(ignore_permissions=True)
			user.language = "en"
			user.save(ignore_permissions=True)
		apply.assert_not_called()

	def test_an_unreadable_state_does_not_stop_a_user_save(self):
		_set_brand(nom_application=NAME)
		saved = frappe.db.get_single_value(branding.STATE_DOCTYPE, "state")
		frappe.db.set_single_value(branding.STATE_DOCTYPE, "state", "{not json")
		# put back here, before tearDown applies the brand again (a cleanup would run after it and
		# leave a state that no longer matches the translations)
		try:
			with patch.object(branding, "_apply") as apply:
				user = frappe.get_doc(
					{
						"doctype": "User",
						"email": "_test_brand_state@example.com",
						"first_name": "_Test",
						"language": "fr",
						"send_welcome_email": 0,
					}
				).insert(ignore_permissions=True)
			self.addCleanup(frappe.delete_doc, "User", user.name, force=True, ignore_permissions=True)
			apply.assert_not_called()
		finally:
			frappe.db.set_single_value(branding.STATE_DOCTYPE, "state", saved)

	def test_real_catalogs_brand_the_maintain_stock_help(self):
		"""On a site with compiled French catalogs (a CI site has none): Item "Maintain Stock"."""
		if "erpnext" not in frappe.get_installed_apps() or not get_mo_path("erpnext", "fr").exists():
			self.skipTest("no compiled French catalog for erpnext on this site")
		site_language = frappe.db.get_single_value("System Settings", "language")
		frappe.db.set_single_value("System Settings", "language", "fr")
		self.addCleanup(frappe.db.set_single_value, "System Settings", "language", site_language)
		real = (
			patch.object(branding, "_catalog_messages", REAL_CATALOG_MESSAGES),
			patch.object(branding, "_source_messages", REAL_SOURCE_MESSAGES),
		)
		with real[0], real[1]:
			_set_brand(nom_application=NAME)
			self.assertTrue(frappe._(MAINTAIN_STOCK, lang="fr").startswith(f"{NAME} créera une écriture"))
			_set_brand()

	def test_a_translation_of_the_site_is_left_alone(self):
		site = frappe.get_doc(
			{
				"doctype": "Translation",
				"language": "en",
				"source_text": "Get to know ERPNext",
				"translated_text": "Découvrir le logiciel",
			}
		).insert(ignore_permissions=True)
		_set_brand(nom_application=NAME)
		_set_brand()
		self.assertEqual(
			frappe.db.get_value("Translation", site.name, "translated_text"), "Découvrir le logiciel"
		)
		site.delete(ignore_permissions=True)

	def test_css_route_and_variables(self):
		_set_brand(
			couleur_principale="#123456",
			couleur_texte_principale="#ffffff",
			couleur_fond="#fafafa",
			couleur_encre="#111111",
			police='Test Sans, "Other Font", sans-serif',
			url_feuille_police="https://fonts.example.com/css2?family=Test+Sans",
		)
		brand = branding.get_brand()
		css = branding.build_css(brand)
		self.assertTrue(css.splitlines()[1].startswith('@import url("https://fonts.example.com/'))
		self.assertIn("--primary: #123456", css)
		self.assertIn("--bt-solid-bg: #123456", css)
		self.assertIn("--bt-solid-fg: #ffffff", css)
		self.assertIn('html:not([data-theme="dark"]) { --bg-color: #fafafa', css)
		self.assertIn("--ink-gray-9: #111111", css)
		self.assertIn('--font-stack: Test Sans, "Other Font", sans-serif', css)
		# the dark theme keeps its own ground and ink
		self.assertNotIn('[data-theme="dark"] { --bg-color', css)

		context = fcb_brand.get_context(frappe._dict())
		self.assertEqual(context.css, css)

		url = branding.stylesheet_url(brand)
		self.assertTrue(url.startswith("/fcb_brand.css?v="))
		_set_brand(couleur_principale="#654321")
		self.assertNotEqual(branding.stylesheet_url(branding.get_brand()), url)

	def test_website_context_of_the_desk_and_login(self):
		_set_brand(
			nom_application=NAME,
			logo_fond_clair=LOGO,
			symbole=MARK,
			couleur_principale="#123456",
			titre_connexion="Bienvenue",
			sous_titre_connexion="Connectez-vous & bienvenue",
		)
		hook_css = ["desk.bundle.css"]
		desk = branding.update_website_context(frappe._dict(path="desk", app_include_css=hook_css))
		self.assertEqual(desk["app_name"], NAME)
		self.assertEqual(desk["favicon"], MARK)
		self.assertEqual(desk["splash_image"], LOGO)
		self.assertEqual(desk["app_include_css"][0], "desk.bundle.css")
		self.assertTrue(desk["app_include_css"][1].startswith("/fcb_brand.css?v="))
		# the hook list itself is not changed
		self.assertEqual(hook_css, ["desk.bundle.css"])

		login = branding.update_website_context(frappe._dict(path="login", title="Login"))
		self.assertEqual(login["logo"], LOGO)
		self.assertEqual(login["title"], "Bienvenue")
		self.assertIn('"title": "Bienvenue"', login["body_include"])
		# escaped for the script, and all three sign-in sections get it
		self.assertIn(r"\u0026 bienvenue", login["body_include"])
		self.assertIn(".for-email-login", login["body_include"])
		self.assertEqual(login["body_include"].count("</script>"), 1)
		self.assertEqual(login["footer_powered"], NAME)

	def test_invalid_values_are_refused(self):
		for field, value in (
			("logo_fond_clair", 'x" onerror="alert(1)'),
			("favicon", "//evil.example.com/x.png"),
			("url_feuille_police", "http://fonts.example.com/x.css"),
			("couleur_principale", "red; } body { display: none"),
			("police", "Inter; } body { display: none"),
			("favicon", "/api/method/logout"),
			# the login tab title goes through striptags, which decodes entities
			("titre_connexion", "&lt;/title&gt;&lt;script&gt;alert(1)&lt;/script&gt;"),
			("nom_application", "<b>Produit</b>"),
			("sous_titre_connexion", "Bienvenue &#60;script&#62;"),
		):
			with self.subTest(field=field), self.assertRaises(frappe.ValidationError):
				_set_brand(**{field: value})

	def test_email_footer_replaces_the_standard_lines(self):
		args = {"default_mail_footer": ["Sent via the stock product"]}
		stock = get_email_from_template("email_footer", args)[0]
		self.assertIn("Sent via the stock product", stock)

		_set_brand(pied_email='<b>Produit Test</b> · <a href="https://example.com">example.com</a>')
		branded = get_email_from_template("email_footer", args)[0]
		self.assertNotIn("Sent via", branded)
		self.assertIn("<b>Produit Test</b>", branded)
		self.assertIn("default-mail-footer", branded)

		# the standard footer disabled in System Settings: nothing added
		self.assertNotIn("Produit Test", get_email_from_template("email_footer", {})[0])

	def test_a_value_written_past_validation_is_ignored(self):
		frappe.db.set_single_value(SETTINGS, "titre_connexion", "&lt;script&gt;x")
		frappe.db.set_single_value(SETTINGS, "couleur_principale", "red;}")
		brand = branding.get_brand(frappe.get_doc(SETTINGS))
		self.assertEqual((brand.titre_connexion, brand.couleur_principale), ("", ""))
		self.assertFalse(brand.active)

	def test_a_colour_alone_changes_only_colours(self):
		_set_brand(couleur_principale="#123456")
		self.assertEqual(_stored(), self.stock)
		boot = _boot()
		branding.extend_bootinfo(boot)
		self.assertEqual(boot.app_data, _boot().app_data)
		self.assertEqual(boot.fake_company_brand["hidden_help_hosts"], [])
		context = branding.update_website_context(frappe._dict(path="desk", app_include_css=[]))
		self.assertNotIn("footer_powered", context)
		self.assertNotIn("icon-title", branding.build_css(branding.get_brand()))

	def test_uninstall_gives_everything_back(self):
		_set_brand(nom_application=NAME, logo_fond_clair=LOGO)
		branding.remove_branding()
		self.assertEqual(_stored(), self.stock)
		self.assertEqual(_our_translations(), self.stock_translations)
		self.assertEqual(branding.load_state(), {"fields": {}, "translations": {}})

	def test_unreadable_state_stops_applying(self):
		_set_brand(nom_application=NAME)
		saved = frappe.db.get_single_value(branding.STATE_DOCTYPE, "state")
		frappe.db.set_single_value(branding.STATE_DOCTYPE, "state", "{not json")
		self.addCleanup(frappe.db.set_single_value, branding.STATE_DOCTYPE, "state", saved)
		self.assertIsNone(branding.load_state())
		_set_brand()
		# nothing was given back, nothing forgotten: the brand values are still there
		self.assertEqual(frappe.db.get_single_value("System Settings", "app_name"), NAME)
		self.assertEqual(frappe.db.get_single_value(branding.STATE_DOCTYPE, "state"), "{not json")
		frappe.db.set_single_value(branding.STATE_DOCTYPE, "state", saved)

	def test_patch_writes_the_default_once(self):
		from fake_company_brand.patches import set_hide_powered_by_default

		frappe.db.delete("Singles", {"doctype": SETTINGS, "field": "masquer_powered_by"})
		set_hide_powered_by_default.execute()
		self.assertEqual(frappe.db.get_single_value(SETTINGS, "masquer_powered_by", cache=False), 1)
		frappe.db.set_single_value(SETTINGS, "masquer_powered_by", 0)
		set_hide_powered_by_default.execute()
		self.assertEqual(frappe.db.get_single_value(SETTINGS, "masquer_powered_by", cache=False), 0)

	def test_css_route_over_http(self):
		from frappe.website.serve import get_response

		_set_brand(couleur_principale="#123456")
		frappe.local.form_dict = frappe._dict()
		response = get_response("fcb_brand.css")
		self.assertEqual(response.status_code, 200)
		self.assertEqual(response.mimetype, "text/css")
		self.assertIn("--primary: #123456", response.get_data(as_text=True))
