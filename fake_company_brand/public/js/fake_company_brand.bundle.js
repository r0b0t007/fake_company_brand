import "./transaction_forms.js";

// Fake Company Brand (CHW-123), from Fake Company Brand Settings, sent in the boot by
// fake_company_brand.branding.extend_bootinfo:
// - the desk's tab titles end with the brand's app name;
// - with "Masquer les mentions « Powered by »", the help menu drops the links to the maker's
//   support. Frappe sets the boot's navbar settings after the boot hooks, so it is done here,
//   before the desk draws the menu. "About" and the licence notices stay.
(function () {
	const brand = (window.frappe && frappe.boot && frappe.boot.fake_company_brand) || null;
	if (!brand) return;

	const hosts = brand.hidden_help_hosts || [];
	const navbar = frappe.boot.navbar_settings;
	if (hosts.length && navbar && Array.isArray(navbar.help_dropdown)) {
		navbar.help_dropdown = navbar.help_dropdown.filter(
			(item) => !hosts.some((host) => (item.route || "").toLowerCase().includes(host))
		);
	}

	if (!brand.app_name || !frappe.utils || !frappe.utils.set_title) return;
	const suffix = ` · ${brand.app_name}`;
	const set_title = frappe.utils.set_title;
	frappe.utils.set_title = function (title) {
		set_title.call(this, title);
		if (document.title && !document.title.endsWith(suffix)) {
			document.title = document.title + suffix;
		}
	};
	if (!document.title || document.title.startsWith("Loading")) {
		document.title = brand.app_name;
	}
})();
