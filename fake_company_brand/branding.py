"""Per-tenant branding from Fake Company Brand Settings (CHW-123).

The product shows the tenant's name, logos, colours and font instead of "ERPNext" and "Frappe".
Every value lives in the "Marque" section of Fake Company Brand Settings; a tenant app ships them
as a fixture of that Single, and its images under its own `/assets/<tenant_app>/...`. A field left
empty keeps the stock look, and with no brand value at all nothing here changes anything.

Where each value goes, and how:

- Hooks, read on every request (nothing stored):
  - `extend_bootinfo`: the desk boot. The apps screen and the dock read `app_data`: the product's
    app (ERPNext, or Frappe on a site without it) takes the brand name and symbol; Frappe HR and
    the framework get a plain French name and a letter icon instead of the maker's logo
    (`STOCK_APP_TITLES`); any other app named after the maker loses the word. `app_logo_url` is
    the symbol. With "Masquer les mentions « Powered by »", the help menu drops the links to the
    maker's support (`MAKER_HOSTS`, filtered by the desk script since Frappe sets the navbar
    settings after this hook); "About" and the licence notices stay (CHW-82).
  - `update_website_context`: every page rendered by the website router, the desk shell and the
    login page included. Sets `app_name` (the desk's first tab title, the login page), the
    favicon, the splash image (the desk's loading screen), the login logo and tab title, and adds
    the generated stylesheet to `app_include_css` (desk) and `web_include_css` (website). On the
    login page a small inline script puts the brand title and subtitle in place of "Sign In" and
    its welcome line, which Frappe writes in its template. With the "Powered by" switch, the
    website footer shows the app name instead of "Built on Frappe".
  - `/fcb_brand.css` (`www/fcb_brand.py`, built by `build_css`): CSS variables of Frappe's desk and
    website (primary, buttons, links, page background, ink, font) and the brand font's stylesheet.
    The links carry `?v=<hash of the CSS>`, so a browser caches it until the settings change.
    Background and ink apply to the light theme only; the dark theme keeps its colours, so it
    stays readable, and gets the dark-ground logo on the loading screen.
  - The browser tab: `public/js/fake_company_brand.bundle.js` adds " · <app name>" to the desk's titles.
  - E-mails: `templates/emails/email_footer.html` shadows Frappe's footer template (apps installed
    later come first in the template loader) and renders Frappe's own with the brand footer in
    place of the apps' standard lines ("Sent via ERPNext"). Without a brand footer, or with the
    standard footer disabled in System Settings, it renders Frappe's unchanged.

- Stored settings, written by `apply_branding` on each save of the settings, after install and
  after every migrate, because Frappe reads them from the database and not from a hook:
  - System Settings `app_name` (desk title before the boot, login page, `frappe.get_system_settings`);
  - Website Settings `app_name`, `app_logo` (the logo; e-mail headers use it), `favicon`,
    `splash_image`, `footer_powered` (the app name, with the "Powered by" switch);
  - Navbar Settings `app_logo` (the symbol: the top-left mark of the apps screen);
  - Translation records, for the site language, English and the languages users chose, of every
    message of the installed apps whose text names the product ("ERPNext", "Frappe HR", see
    `MAKER_IN_TEXT`): field help, messages, labels. The text is the app's own translation (from
    its compiled catalog, or the English source) with the brand name in its place. Left alone
    (`CREDITED_NAMES`, `LEFT_ALONE`): the bare app names the About dialog credits (CHW-82),
    install and upgrade offers, other products of the maker, copyright and licence texts.
    Created in one batch, tracked in the state, refreshed at every migrate. A user who takes a
    language they don't cover yet gets them from a background job after the save
    (`on_user_language_change`); a change of the site language waits for the next migrate.
  Each write is remembered in the hidden Single "Fake Company Brand Branding State" with the value
  it replaced. A value the brand no longer sets gets that value back, unless someone changed it
  since: then it is left as it is and forgotten. A Translation the site already had for the same
  text is never touched.
"""

import hashlib
import json
import re
from io import BytesIO

import frappe
from frappe import _
from frappe.utils import cint, escape_html
from frappe.utils.html_utils import sanitize_html

SETTINGS = "Fake Company Brand Settings"
STATE_DOCTYPE = "Fake Company Brand Branding State"
CSS_ROUTE = "/fcb_brand.css"

URL_FIELDS = (
	"logo_fond_clair",
	"logo_fond_sombre",
	"symbole",
	"favicon",
	"image_chargement",
	"url_feuille_police",
)
COLOR_FIELDS = (
	"couleur_principale",
	"couleur_texte_principale",
	"couleur_fond",
	"couleur_encre",
	"couleur_encre_secondaire",
)
TEXT_FIELDS = ("nom_application", "police", "titre_connexion", "sous_titre_connexion", "pied_email")
BRAND_FIELDS = TEXT_FIELDS + URL_FIELDS + COLOR_FIELDS

COLOR_RE = re.compile(r"^#(?:[0-9a-fA-F]{3,4}|[0-9a-fA-F]{6}|[0-9a-fA-F]{8})$")
# a file of the site (/assets/..., /files/...) or an https address, with nothing that could leave
# a CSS url("") or an HTML attribute
URL_RE = re.compile(r"^(?:/assets/|/files/|https://)[^\s\"'()<>\\`]*$")
# plain text written into HTML (the login page title goes through `striptags`, which decodes
# entities): no tags and no entities
PLAIN_TEXT_RE = re.compile(r"[<>]|&(?:#\w+|[a-zA-Z]\w*);")
PLAIN_TEXT_FIELDS = ("nom_application", "titre_connexion", "sous_titre_connexion")
# font names, quoted or not, separated by commas: nothing that could leave the declaration
FONT_RE = re.compile(r"^[\w \-,\"'.]+$")

# The product the tenant buys: its tile and dock mark take the brand. ERPNext when installed.
PRODUCT_APPS = ("erpnext", "frappe")
# Stock apps whose tile names the maker: a plain French name and a letter icon instead.
STOCK_APP_TITLES = {"hrms": "Ressources humaines", "frappe": "Paramètres"}
MAKER_WORDS = re.compile(r"\b(?:ERPNext|Frappe)\b", re.IGNORECASE)
MAKER_ASSETS = ("/assets/frappe/", "/assets/erpnext/", "/assets/hrms/")
MAKER_HOSTS = ("frappe.io", "frappeframework.com", "erpnext.com", "frappe.cloud", "frappehr.com")

# The product's name in the apps' messages (field help, messages, labels): "ERPNext", and
# "Frappe HR" / "Frappe RH" since HR is part of the product the user works in. Bare "Frappe" is not
# replaced: it names the framework and the maker (Frappe Cloud, Frappe Mail, Frappe Technologies).
MAKER_IN_TEXT = re.compile(r"\bERPNext\b|\bFrappe (?:HR|RH)\b")
# Messages left as they are: the bare app names the About dialog credits (CHW-82), offers to
# install or upgrade a product, other products of the maker (Insights dashboards, CRM...),
# copyright and licence texts.
CREDITED_NAMES = frozenset(("ERPNext", "Frappe HR", "Frappe"))
LEFT_ALONE = re.compile(
	r"\binstall|\bupgrad|\bseparated from\b|\byarn\b|copyright|©|licen[cs]e|"
	r"\bInsights\b|\bFrappe (?:CRM|Cloud|Helpdesk|Mail|School|Support|Technologies|Framework)\b",
	re.IGNORECASE,
)

# separates language, source and context in the state keys of the translations (unit separator)
KEY_SEPARATOR = chr(0x1F)

# stored settings this module writes: (doctype, fieldname) -> the brand value it takes
STORED_FIELDS = (
	("System Settings", "app_name"),
	("Website Settings", "app_name"),
	("Website Settings", "app_logo"),
	("Website Settings", "favicon"),
	("Website Settings", "splash_image"),
	("Website Settings", "footer_powered"),
	("Navbar Settings", "app_logo"),
)


# reading the settings


def get_brand(doc=None):
	"""The brand values, stripped, with the derived ones the surfaces use. `active` is false when
	no brand value is set: then nothing is changed anywhere."""
	doc = doc or frappe.get_cached_doc(SETTINGS)
	brand = frappe._dict({field: (doc.get(field) or "").strip() for field in BRAND_FIELDS})
	# a value written past validation (set_single_value) that would not pass it is ignored
	for field in _invalid_fields(brand):
		brand[field] = ""
	brand.active = any(brand.values())
	brand.app_name = brand.nom_application
	brand.logo = brand.logo_fond_clair or brand.symbole
	brand.mark = brand.symbole or brand.logo_fond_clair
	brand.favicon_url = brand.favicon or brand.symbole
	brand.splash = brand.image_chargement or brand.logo
	# naming the product (tiles, "Powered by") needs a name: a colour alone changes only colours
	brand.hide_powered_by = bool(brand.app_name) and bool(cint(doc.get("masquer_powered_by")))
	return brand


def _invalid_fields(values):
	"""The brand fields whose value could break out of the CSS or the HTML it is written into."""
	invalid = []
	for field in URL_FIELDS:
		if values.get(field) and not URL_RE.match(values[field]):
			invalid.append(field)
	for field in COLOR_FIELDS:
		if values.get(field) and not COLOR_RE.match(values[field]):
			invalid.append(field)
	if values.get("police") and not FONT_RE.match(values["police"]):
		invalid.append("police")
	for field in PLAIN_TEXT_FIELDS:
		if values.get(field) and PLAIN_TEXT_RE.search(values[field]):
			invalid.append(field)
	return invalid


def validate_settings(doc):
	"""Refuse values that could break out of the CSS or the HTML they are written into."""
	values = {field: (doc.get(field) or "").strip() for field in BRAND_FIELDS}
	for field in _invalid_fields(values):
		label = _(doc.meta.get_label(field))
		if field in URL_FIELDS:
			message = _(
				"{0} : indiquez une adresse qui commence par /assets/, /files/ ou https://, sans espace ni guillemet."
			)
		elif field in COLOR_FIELDS:
			message = _("{0} : indiquez une couleur au format #RRGGBB.")
		elif field == "police":
			message = _(
				"{0} : indiquez des noms de polices séparés par des virgules, par exemple Inter, sans-serif."
			)
		else:
			message = _("{0} : texte simple, sans balise HTML ni entité (&amp;, &#60;...).")
		frappe.throw(message.format(label), title=_("Valeur invalide"))


# desk boot


def extend_bootinfo(bootinfo):
	"""extend_bootinfo hook: runs after the boot is built (and on a cached boot), so it sees the
	apps screen data and the logo Frappe resolved."""
	brand = get_brand()
	if not brand.active:
		return
	bootinfo.fake_company_brand = {
		"app_name": brand.app_name,
		"logo": brand.logo,
		"logo_dark": brand.logo_fond_sombre,
		"mark": brand.mark,
		# Frappe sets the boot's navbar settings after this hook: the desk script filters the
		# help menu (public/js/fake_company_brand.bundle.js)
		"hidden_help_hosts": list(MAKER_HOSTS) if brand.hide_powered_by else [],
	}
	if brand.mark:
		bootinfo.app_logo_url = brand.mark
	if brand.app_name or brand.mark:
		rename_apps(bootinfo.get("app_data") or [], brand)


def rename_apps(apps, brand):
	"""Rename and re-logo the app tiles that name or show the maker (the apps screen, the dock and
	the app switcher all read these entries)."""
	installed = {app.get("app_name") for app in apps}
	product = next((name for name in PRODUCT_APPS if name in installed), None)
	for app in apps:
		name = app.get("app_name")
		if name == product:
			if brand.app_name:
				app["app_title"] = brand.app_name
			if brand.mark:
				app["app_logo_url"] = brand.mark
			elif _is_maker_logo(app.get("app_logo_url")):
				app["app_logo_url"] = None
			continue
		if not brand.app_name:
			# the other tiles are renamed only once the product has a name of its own
			continue
		if name in STOCK_APP_TITLES:
			app["app_title"] = _(STOCK_APP_TITLES[name])
		elif MAKER_WORDS.search(app.get("app_title") or ""):
			title = " ".join(MAKER_WORDS.sub("", app["app_title"]).split())
			app["app_title"] = title or brand.app_name or app["app_title"]
		else:
			continue
		if _is_maker_logo(app.get("app_logo_url")):
			# the desk draws a letter icon from the title
			app["app_logo_url"] = None


def _is_maker_logo(url):
	urls = url if isinstance(url, list | tuple) else [url]
	return any(u and (u.startswith(MAKER_ASSETS) or "frappe" in u.lower()) for u in urls)


# pages rendered by the website router (desk shell, login, website)


def update_website_context(context):
	"""update_website_context hook: runs after the page's own get_context, so its values win."""
	brand = get_brand()
	if not brand.active:
		return None
	values = {}
	if brand.app_name:
		values["app_name"] = brand.app_name
	if brand.favicon_url:
		values["favicon"] = brand.favicon_url
	if brand.splash:
		values["splash_image"] = brand.splash

	css = stylesheet_url(brand)
	if css:
		# new lists: the context holds the hook lists themselves, shared by every request
		values["web_include_css"] = [*(context.get("web_include_css") or []), css]
		if context.get("app_include_css") is not None:
			values["app_include_css"] = [*context.get("app_include_css"), css]

	if brand.hide_powered_by:
		values["footer_powered"] = escape_html(brand.app_name) or "&nbsp;"

	if context.get("path") == "login" or context.get("for_test") == "login.html":
		if brand.logo:
			values["logo"] = brand.logo
		if brand.app_name or brand.titre_connexion:
			values["title"] = brand.titre_connexion or brand.app_name
		script = login_script(brand)
		if script:
			values["body_include"] = (context.get("body_include") or "") + script
	return values


def login_script(brand):
	"""Frappe writes the login title and subtitle in its template: put the brand's in their place
	as soon as the form is parsed (the script sits at the end of the body), in the three sign-in
	sections (password, the e-mail form of social login, e-mail link). Sign-up and forgotten
	password keep theirs."""
	texts = {"title": brand.titre_connexion, "subtitle": brand.sous_titre_connexion}
	if not any(texts.values()):
		return ""
	data = json.dumps(texts).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
	return (
		"<script>(function(){var b=" + data + ";"
		"document.querySelectorAll('.for-login,.for-email-login,.for-login-with-email-link')"
		".forEach(function(s){var head=s.querySelector('.page-card-head');if(!head)return;"
		"var h=head.querySelector('h4'),p=head.querySelector('.page-card-subtitle');"
		"if(b.title&&h)h.textContent=b.title;"
		"if(b.subtitle&&p)p.textContent=b.subtitle;});})();</script>"
	)


# generated stylesheet


def stylesheet_url(brand):
	css = build_css(brand)
	if not css:
		return None
	return f"{CSS_ROUTE}?v={hashlib.sha1(css.encode()).hexdigest()[:12]}"


def build_css(brand):
	"""The brand's CSS: variables of Frappe's desk and website, set on selectors more specific than
	Frappe's own (`html:root` beats `:root` and `[data-theme]`). Empty without colours, font or
	logos. Values were validated on save (`validate_settings`)."""
	if not brand.active:
		return ""
	out = []
	if brand.url_feuille_police:
		out.append(f'@import url("{brand.url_feuille_police}");')

	primary = brand.couleur_principale
	on_primary = brand.couleur_texte_principale or "#ffffff"
	if primary:
		hover = f"color-mix(in srgb, {primary} 86%, #000)"
		active = f"color-mix(in srgb, {primary} 74%, #000)"
		out.append(
			"html:root {"
			f" --fcb-primary: {primary}; --fcb-on-primary: {on_primary};"
			f" --primary: {primary}; --primary-color: {primary}; --brand-color: {primary};"
			f" --btn-primary: {primary}; }}"
		)
		out.append(
			"html:root .es-button {"
			f" --bt-solid-bg: {primary}; --bt-solid-bg-hover: {hover};"
			f" --bt-solid-bg-active: {active}; --bt-solid-fg: {on_primary}; }}"
		)
		out.append(
			"html:root .btn.btn-primary {"
			f" background-color: {primary}; border-color: {primary}; color: {on_primary};"
			f" --icon-stroke: currentColor; --icon-fill-bg: {primary}; }}"
		)
		out.append(
			"html:root .btn.btn-primary:hover, html:root .btn.btn-primary:focus {"
			f" background-color: {hover}; border-color: {hover}; color: {on_primary}; }}"
		)
		out.append(
			"html:root .btn.btn-primary:active, html:root .btn.btn-primary.active {"
			f" background-color: {active} !important; color: {on_primary} !important; }}"
		)
		# links: light theme only, a dark ground may not carry the colour
		out.append(f'html:not([data-theme="dark"]) {{ --ink-blue-link: {primary}; }}')

	light = []
	if brand.couleur_fond:
		light.append(f"--bg-color: {brand.couleur_fond}; --surface-base: {brand.couleur_fond};")
	if brand.couleur_encre:
		light.append(
			f"--text-color: {brand.couleur_encre}; --heading-color: {brand.couleur_encre};"
			f" --ink-gray-8: {brand.couleur_encre}; --ink-gray-9: {brand.couleur_encre};"
		)
	if brand.couleur_encre_secondaire:
		light.append(
			f"--text-muted: {brand.couleur_encre_secondaire}; --text-light: {brand.couleur_encre_secondaire};"
			f" --ink-gray-5: {brand.couleur_encre_secondaire}; --ink-gray-6: {brand.couleur_encre_secondaire};"
		)
	if light:
		out.append(f'html:not([data-theme="dark"]) {{ {" ".join(light)} }}')
	if brand.couleur_fond:
		out.append(f'html:not([data-theme="dark"]) body {{ background-color: {brand.couleur_fond}; }}')

	if brand.police:
		out.append(f"html:root {{ --font-stack: {brand.police}; }}")
		out.append(f"html:root body {{ font-family: {brand.police}; }}")

	if brand.app_name:
		# a brand name is often longer than "ERPNext": let the apps screen titles wrap, not cut
		out.append(
			"html:root .icon-caption .icon-title {"
			" white-space: normal; text-overflow: clip; text-align: center; line-height: 1.25; }"
		)
	if brand.logo:
		# the login card was drawn for a square mark: let a wide logo keep its proportions
		out.append(
			"html:root .page-card-head .app-logo {"
			" width: auto; height: auto; max-width: 240px; max-height: 72px; }"
		)
	if brand.logo_fond_sombre and not brand.image_chargement:
		out.append(f'html[data-theme="dark"] .splash img {{ content: url("{brand.logo_fond_sombre}"); }}')

	return "/* Fake Company Brand Settings (CHW-123) */\n" + "\n".join(out) + "\n"


# e-mails


def fcb_brand_email_footer():
	"""Jinja method for `templates/emails/email_footer.html`: the brand footer, or None."""
	brand = get_brand()
	if not brand.pied_email:
		return None
	return sanitize_html(brand.pied_email)


# stored settings and translations


def apply_branding(doc=None):
	"""Make Frappe's stored settings and the brand translations match the brand. Idempotent; runs
	on each save of the settings, after install and after every migrate."""
	_apply(get_brand(doc or frappe.get_doc(SETTINGS)))


def after_app_install(app_name):
	"""after_app_install: a new app may bring tiles or strings to rename."""
	apply_branding()


def remove_branding():
	"""before_uninstall: give every stored value and translation back."""
	_apply(get_brand(frappe._dict(dict.fromkeys(BRAND_FIELDS, ""), masquer_powered_by=0)))


def _apply(brand, stored_fields=True):
	if not frappe.db.exists("DocType", STATE_DOCTYPE):
		# code updated, site not migrated yet: the next migrate applies the brand
		return
	state = load_state(for_update=True)
	if state is None:
		# what was replaced is unknown: writing now would lose it for good
		return
	if stored_fields:
		_apply_stored_fields(brand, state)
	_apply_translations(brand, state)
	save_state(state)
	_clear_caches()


def desired_stored_values(brand):
	"""What each stored setting should hold; None means "not the brand's business"."""
	return {
		("System Settings", "app_name"): brand.app_name or None,
		("Website Settings", "app_name"): brand.app_name or None,
		("Website Settings", "app_logo"): brand.logo or None,
		("Website Settings", "favicon"): brand.favicon_url or None,
		("Website Settings", "splash_image"): brand.splash or None,
		("Website Settings", "footer_powered"): (escape_html(brand.app_name) or None)
		if brand.hide_powered_by
		else None,
		("Navbar Settings", "app_logo"): brand.mark or None,
	}


def _apply_stored_fields(brand, state):
	written = state["fields"]
	for (doctype, fieldname), value in desired_stored_values(brand).items():
		key = f"{doctype}.{fieldname}"
		current = frappe.db.get_single_value(doctype, fieldname, cache=False)
		mine = written.get(key)
		if value:
			if current != value:
				if mine is None:
					written[key] = {"original": current, "written": value}
				else:
					mine["written"] = value
				frappe.db.set_single_value(doctype, fieldname, value, update_modified=False)
			elif mine is None:
				# already the brand's value (set by hand): nothing to give back later
				continue
		elif mine is not None:
			if current == mine["written"]:
				frappe.db.set_single_value(doctype, fieldname, mine["original"], update_modified=False)
			# changed by someone since: theirs now
			del written[key]


def translation_languages():
	"""The site language, English, and every language a user has chosen for themselves. A user who
	picks another language later gets the brand texts right after (`on_user_language_change`)."""
	languages = [frappe.db.get_single_value("System Settings", "language", cache=False) or "en", "en"]
	languages += frappe.get_all("User", filters={"language": ["is", "set"]}, pluck="language", distinct=True)
	return list(dict.fromkeys(languages))


def on_user_language_change(doc, method=None):
	"""User on_update: a user who takes a language the brand texts don't cover yet gets them right
	after the save, not at the next migrate. Users made after the brand was applied (a new site's
	demo or first users) would otherwise read the product's name in its help texts until then.

	Only cheap checks here; the texts are written by a background job once the user is saved, in a
	transaction of its own, so nothing about the brand can make the user's save fail. The stored
	settings are left alone: only the translations depend on the language."""
	language = doc.get("language")
	if not language or not doc.has_value_changed("language"):
		return
	if not get_brand().app_name or not frappe.db.exists("DocType", STATE_DOCTYPE):
		return
	state = load_state()
	if state is None or language in covered_languages(state):
		# an unreadable state is logged by load_state and stops every write until it is fixed
		return
	frappe.enqueue(
		"fake_company_brand.branding.apply_brand_translations",
		queue="short",
		job_id="fake_company_brand_translations",
		deduplicate=True,
		enqueue_after_commit=True,
		now=bool(frappe.flags.in_test),
	)


def apply_brand_translations():
	"""Background job: the brand translations only, for the languages in use now."""
	_apply(get_brand(frappe.get_doc(SETTINGS)), stored_fields=False)


def covered_languages(state):
	"""The languages the brand texts were last written for."""
	return {key.split(KEY_SEPARATOR, 1)[0] for key in state["translations"]}


def branded_text(text, app_name):
	return MAKER_IN_TEXT.sub(app_name, text)


def _catalog_messages(apps, language):
	"""{(source, context): text} of the apps' compiled catalogs for one language (no dialect
	resolution: the caller adds the base language first)."""
	from babel.messages.mofile import read_mo
	from frappe.gettext.translate import get_mo_path

	out = {}
	for app in apps:
		path = get_mo_path(app, language.replace("-", "_"))
		if not path.exists():
			continue
		# the path is built from an installed app's folder and a language code, never from input
		for message in read_mo(BytesIO(path.read_bytes())):
			if not message.id or not isinstance(message.id, str) or not message.string:
				continue
			context = message.context.decode() if isinstance(message.context, bytes) else message.context
			out[(message.id, context or "")] = message.string
	return out


def _source_messages(apps):
	"""(source, context) of the apps' messages that name the product, from their templates
	(main.pot): what an English user reads, and the messages a catalog left untranslated."""
	from babel.messages.pofile import read_po
	from frappe.gettext.translate import get_pot_path

	out = set()
	for app in apps:
		path = get_pot_path(app)
		if not path.exists():
			continue
		for message in read_po(BytesIO(path.read_bytes())):
			if message.id and isinstance(message.id, str) and MAKER_IN_TEXT.search(message.id):
				out.add((message.id, message.context or ""))
	return out


def desired_translations(brand):
	"""{(language, source, context): text} for every message of the installed apps whose text, in
	a covered language, names the product: that text with the brand name in its place."""
	if not brand.app_name:
		return {}
	from frappe.translate import get_parent_language

	apps = frappe.get_installed_apps()
	sources = _source_messages(apps)
	out = {}
	for language in translation_languages():
		catalog = {}
		if language != "en":
			if parent := get_parent_language(language):
				catalog.update(_catalog_messages(apps, parent))
			catalog.update(_catalog_messages(apps, language))
		keys = sources | {key for key, text in catalog.items() if MAKER_IN_TEXT.search(text)}
		for source, context in keys:
			if source in CREDITED_NAMES or LEFT_ALONE.search(source):
				continue
			text = catalog.get((source, context)) or source
			if MAKER_IN_TEXT.search(text):
				# the app's own text (what _() returns) with the brand name, itself plain text:
				# not sanitized, so quotes and entities stay as the app wrote them
				out[(language, source, context)] = branded_text(text, brand.app_name)
	return out


def _apply_translations(brand, state):
	"""Create, refresh or remove the Translation records of `desired_translations`, in a few
	queries. Records are tracked in the state by (language, source, context); a record someone
	edited since becomes theirs, and the site's own records are never touched."""
	from frappe.translate import clear_cache as clear_translation_cache

	mine = state["translations"]
	desired = desired_translations(brand)
	languages = {language for language, _source, _context in desired} | {
		key.split(KEY_SEPARATOR, 1)[0] for key in mine
	}
	existing = {}
	for row in frappe.get_all(
		"Translation",
		filters={"language": ["in", list(languages) or [""]]},
		fields=["name", "language", "source_text", "context", "translated_text"],
	):
		existing[_translation_key(row.language, row.source_text, row.context)] = row

	to_insert, to_delete = [], []
	for (language, source, context), text in desired.items():
		key = _translation_key(language, source, context)
		row, record = existing.get(key), mine.get(key)
		if record and row and row.name == record["name"]:
			if row.translated_text != record["text"]:
				del mine[key]  # edited by someone since: theirs now
			elif row.translated_text != text:
				frappe.db.set_value("Translation", row.name, "translated_text", text, update_modified=False)
				record["text"] = text
			continue
		mine.pop(key, None)
		if row:
			continue  # the site's own translation of that message
		name = frappe.generate_hash(length=10)
		to_insert.append((name, language, source, context or None, text))
		mine[key] = {"name": name, "text": text}

	for key in [key for key in mine if _key_tuple(key) not in desired]:
		record = mine.pop(key)
		row = existing.get(key)
		if row and row.name == record["name"] and row.translated_text == record["text"]:
			to_delete.append(row.name)

	if to_insert:
		now, user = frappe.utils.now(), frappe.session.user
		frappe.db.bulk_insert(
			"Translation",
			[
				"name",
				"language",
				"source_text",
				"context",
				"translated_text",
				"creation",
				"modified",
				"owner",
				"modified_by",
			],
			[(*row, now, now, user, user) for row in to_insert],
		)
	if to_delete:
		frappe.db.delete("Translation", {"name": ["in", to_delete]})
	if to_insert or to_delete:
		clear_translation_cache()


def _translation_key(language, source, context):
	return KEY_SEPARATOR.join((language, source, context or ""))


def _key_tuple(key):
	language, source, context = key.split(KEY_SEPARATOR, 2)
	return (language, source, context)


def load_state(for_update=False):
	"""The saved state, an empty one when nothing is saved, or None (logged) when it cannot be
	read: then nothing is applied until it is fixed or emptied."""
	saved = frappe.db.get_single_value(STATE_DOCTYPE, "state", cache=False, for_update=for_update)
	try:
		state = json.loads(saved) if saved else {}
		if not isinstance(state, dict):
			raise ValueError("not an object")
	except ValueError:
		frappe.log_error(
			title=_("Marque : état illisible"),
			message=_(
				"L'état enregistré de la marque ({0}) est illisible : la marque n'est plus appliquée "
				"aux paramètres de Frappe. Corrigez-le ou videz-le."
			).format(STATE_DOCTYPE),
		)
		return None
	translations = {
		# keys saved before the context was part of them: (language, source) without a context
		(key if key.count(KEY_SEPARATOR) >= 2 else key + KEY_SEPARATOR): record
		for key, record in (state.get("translations") or {}).items()
	}
	return {"fields": dict(state.get("fields") or {}), "translations": translations}


def save_state(state):
	frappe.db.set_single_value(STATE_DOCTYPE, "state", json.dumps(state), update_modified=False)


def _clear_caches():
	"""Boot, website pages, settings and translations, now and once committed."""
	from frappe.translate import clear_cache as clear_translation_cache

	frappe.clear_cache()
	clear_translation_cache()
	frappe.db.after_commit.add(frappe.clear_cache)
