"""The brand stylesheet, `/fcb_brand.css` (CHW-123). Built by `fake_company_brand.branding.build_css`.

Pages link it with `?v=<hash of the CSS>` (see `branding.update_website_context`), so the browser
may keep it: a change of the settings changes the link.
"""

import frappe

from fake_company_brand.branding import build_css, get_brand

base_template_path = "www/fcb_brand.css"
# rendered on each request, never from the page cache: the settings may have changed
no_cache = True
sitemap = 0


def get_context(context):
	context.css = build_css(get_brand())
	if frappe.form_dict.get("v"):
		frappe.local.response_headers.update({"Cache-Control": "public,max-age=31536000,immutable"})
	return context
