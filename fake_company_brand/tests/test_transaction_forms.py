"""ERPNext's sales and purchase forms (CHW-109): public/js/transaction_forms.js.

The form script makes ERPNext's set_dynamic_labels run for every document by forgetting the `_last_*`
keys it checks. These tests read ERPNext's source so that an update changing that check fails here
instead of bringing the stale fields back without notice. The behaviour itself is checked in a browser.
"""

import re
import unittest
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase


def _erpnext_source(relative_path):
	if "erpnext" not in frappe.get_installed_apps():
		raise unittest.SkipTest("ERPNext is not installed")
	return Path(frappe.get_app_path("erpnext", relative_path)).read_text(encoding="utf-8")


def _method_body(source, name):
	match = re.search(rf"\n\t{name}\([^)]*\) {{\n(.*?)\n\t}}\n", source, re.DOTALL)
	if not match:
		raise AssertionError(f"{name} not found in ERPNext's TransactionController")
	return match.group(1)


class TestTransactionForms(IntegrationTestCase):
	def test_erpnext_checks_last_currencies_only(self):
		body = _method_body(_erpnext_source("public/js/controllers/transaction.js"), "set_dynamic_labels")
		self.assertIn("return;", body)
		compared = set(re.findall(r"this\.(_\w+)\s*===", body))
		self.assertTrue(compared)
		self.assertEqual({key for key in compared if not key.startswith("_last_")}, set())

	def test_the_form_script_is_in_the_desk_bundle(self):
		self.assertIn("fake_company_brand.bundle.js", frappe.get_hooks("app_include_js"))
		bundle = Path(frappe.get_app_path("fake_company_brand", "public/js/fake_company_brand.bundle.js"))
		self.assertIn('import "./transaction_forms.js";', bundle.read_text(encoding="utf-8"))
