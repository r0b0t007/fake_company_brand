// ERPNext's sales and purchase forms (CHW-109).
//
// ERPNext shows the exchange rates and the amounts in company currency only when the document or its
// price list is in another currency, the net amounts only with a discount or taxes included in the
// price, and puts the currencies in the labels (TransactionController.set_dynamic_labels). It skips
// that work when the currencies match the last ones it saw, kept in `_last_*` keys on the form's
// controller. The controller is per form, but each document gets its own copy of the fields: the
// second document opened in the same currencies keeps the defaults (amounts in company currency shown,
// generic labels), and a discount entered does not show the net amounts until the next save.
// Forgetting those keys makes ERPNext do the work again. test_transaction_forms checks that its check
// still uses `_last_*` keys only. To drop once ERPNext keeps them per document.
function forget_last_currencies(frm) {
	const controller = frm.cscript;
	if (!controller || typeof controller.set_dynamic_labels !== "function") return false;
	Object.keys(controller)
		.filter((key) => key.startsWith("_last_"))
		.forEach((key) => delete controller[key]);
	return true;
}

frappe.ui.form.on("*", {
	// Runs before ERPNext's own refresh.
	refresh(frm) {
		forget_last_currencies(frm);
	},
	// ERPNext's handlers for these run first and stop at the same check, so the work is done here.
	discount_amount(frm, cdt) {
		if (cdt === frm.doctype && forget_last_currencies(frm)) frm.cscript.set_dynamic_labels();
	},
	included_in_print_rate(frm, cdt) {
		if (cdt === frm.cscript?.tax_table && forget_last_currencies(frm)) {
			frm.cscript.set_dynamic_labels();
		}
	},
});

// ERPNext shows a quote's customer name on refresh only, once it is filled in (it compares it with
// `customer`, a field quotes do not have). Once a new quote is given a customer, the name stayed hidden
// until the quote was saved; it shows here as soon as it is filled in, as after a save.
frappe.ui.form.on("Quotation", {
	customer_name(frm) {
		frm.toggle_display("customer_name", Boolean(frm.doc.customer_name));
	},
});
