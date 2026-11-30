from frappe.model.document import Document


class FakeCompanyBrandSettings(Document):
	"""Single settings DocType for the white-label options of this app."""

	def on_update(self):
		"""Apply the Flow switch as soon as it is saved."""
		from fake_company_brand.flow import apply_flow_visibility

		apply_flow_visibility(show=bool(self.afficher_flow))
