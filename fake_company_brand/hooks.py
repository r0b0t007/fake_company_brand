app_name = "fake_company_brand"
app_title = "Fake Company Brand"
app_publisher = "Fake Company SARL"
app_description = (
	"White-label branding from settings: theme, logos, app name, login page, email and letter head templates"
)
app_email = "ahmedchioua@gmail.com"
app_license = "gpl-3.0"

# Apps
# ------------------

required_apps = []

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "fake_company_brand",
# 		"logo": "/assets/fake_company_brand/logo.png",
# 		"title": "Fake Company Brand",
# 		"route": "/fake_company_brand",
# 		"has_permission": "fake_company_brand.api.permission.has_app_permission",
# 	}
# ]

# The dock, the rail down the left of the desk, is a document rather than a hook. Author it in
# Manage Dock on a developer-mode site and press Export to App, and it is written to
# `fake_company_brand/dock/fake_company_brand/fake_company_brand.json` for git to carry. An app that ships none has no
# rail: its sidebar gets a switcher in the header instead.
#
# A companion app, one that extends a host app rather than standing on its own, says so with
# `mount_on` on that same record, and its entries are appended to the host's rail. Mounting keeps
# the companion off the apps screen, so it takes precedence over any add_to_apps_screen above.

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/fake_company_brand/css/fake_company_brand.css"
# CHW-123: the brand's app name at the end of the desk's tab titles. The brand stylesheet is added
# per request (fake_company_brand.branding.update_website_context), with its version in the link.
app_include_js = "fake_company_brand.bundle.js"

# include js, css files in header of web template
# web_include_css = "/assets/fake_company_brand/css/fake_company_brand.css"
# web_include_js = "/assets/fake_company_brand/js/fake_company_brand.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "fake_company_brand/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_kanban_js = {"doctype" : "public/js/doctype_kanban.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "fake_company_brand/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# automatically load and sync documents of this doctype from downstream apps
# importable_doctypes = [doctype_1]

# Jinja
# ----------

# CHW-123: the brand e-mail footer, read by templates/emails/email_footer.html
jinja = {"methods": ["fake_company_brand.branding.fcb_brand_email_footer"]}

# CHW-123: per-tenant branding from Fake Company Brand Settings (fake_company_brand.branding).
# The desk boot (app tiles, dock mark, help menu) and the pages of the website router (desk shell,
# login, website: app name, favicon, splash, login logo and texts, brand stylesheet).
extend_bootinfo = "fake_company_brand.branding.extend_bootinfo"
update_website_context = "fake_company_brand.branding.update_website_context"

# Installation
# ------------

# before_install = "fake_company_brand.install.before_install"
# CHW-386: Flow is shown or hidden from Fake Company Brand Settings (fake_company_brand.flow).
# CHW-110: the role matrices that apps declare in a `role_matrix` hook (fake_company_brand.role_matrix).
# CHW-123: Frappe's stored settings and the translations that carry the brand (fake_company_brand.branding).
after_install = [
	"fake_company_brand.flow.apply_flow_visibility",
	"fake_company_brand.branding.apply_branding",
]
after_migrate = [
	"fake_company_brand.flow.apply_flow_visibility",
	"fake_company_brand.role_matrix.after_migrate",
	"fake_company_brand.branding.apply_branding",
]

# Uninstallation
# ------------

before_uninstall = [
	"fake_company_brand.flow.show_flow",
	"fake_company_brand.branding.remove_branding",
]
# after_uninstall = "fake_company_brand.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "fake_company_brand.utils.before_app_install"
after_app_install = [
	"fake_company_brand.flow.after_app_install",
	"fake_company_brand.role_matrix.after_app_install",
	"fake_company_brand.branding.after_app_install",
]

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "fake_company_brand.utils.before_app_uninstall"
# after_app_uninstall = "fake_company_brand.utils.after_app_uninstall"

# Build
# ------------------
# To hook into the build process

# after_build = "fake_company_brand.build.after_build"

# To hook into the build process of other apps
# The list of apps being built is passed as an argument

# after_app_build = "fake_company_brand.build.after_app_build"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "fake_company_brand.notifications.get_notification_config"

# Awesome Bar
# -----------
# Extra search results: list of dicts with label, description, route, index.
# route: ["List", "ToDo"], "/desk/docs/some/page", or "https://example.com"
# awesomebar_search = ["fake_company_brand.search.awesomebar_results"]

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# Document Events
# ---------------
# Hook on document methods and events

# CHW-110: saves by users who cannot write a hidden level (fake_company_brand.role_matrix.guard_rows).
doc_events = {
	"*": {
		"before_validate": "fake_company_brand.role_matrix.guard_rows",
	},
	# CHW-110: the modules a user sees follow the user's Role Profiles (role matrix "modules").
	"User": {
		"validate": "fake_company_brand.role_matrix.set_user_modules",
		# CHW-123: the brand texts follow a language a user takes (fake_company_brand.branding).
		"on_update": "fake_company_brand.branding.on_user_language_change",
	},
}

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"fake_company_brand.tasks.all"
# 	],
# 	"daily": [
# 		"fake_company_brand.tasks.daily"
# 	],
# 	"hourly": [
# 		"fake_company_brand.tasks.hourly"
# 	],
# 	"weekly": [
# 		"fake_company_brand.tasks.weekly"
# 	],
# 	"monthly": [
# 		"fake_company_brand.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "fake_company_brand.install.before_tests"

# Extend DocType Class
# ------------------------------
#
# Specify custom mixins to extend the standard doctype controller.
# extend_doctype_class = {
# 	"Task": "fake_company_brand.custom.task.CustomTaskMixin"
# }

# Overriding Methods
# ------------------------------
#
# CHW-110: workspace cards that the role matrices keep for some roles (role_matrix, 8. Cards).
override_whitelisted_methods = {
	"frappe.desk.desktop.get_desktop_page": "fake_company_brand.role_matrix.get_desktop_page",
}
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "fake_company_brand.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["fake_company_brand.utils.before_request"]
# after_request = ["fake_company_brand.utils.after_request"]

# Job Events
# ----------
# before_job = ["fake_company_brand.utils.before_job"]
# after_job = ["fake_company_brand.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"fake_company_brand.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []

# Fixtures
# --------

# fixtures = []
