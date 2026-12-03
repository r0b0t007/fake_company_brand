from frappe.model.document import Document


class FakeCompanyBrandSettings(Document):
	"""Single settings DocType for the white-label options of this app."""

	def validate(self):
		"""Brand values end up in CSS and HTML: refuse what could break out of them (CHW-123)."""
		from fake_company_brand.branding import validate_settings

		validate_settings(self)

	def on_update(self):
		"""Apply the Flow switch and the brand as soon as they are saved."""
		from fake_company_brand.branding import apply_branding
		from fake_company_brand.flow import apply_flow_visibility

		apply_flow_visibility(show=bool(self.afficher_flow))
		apply_branding(self)
