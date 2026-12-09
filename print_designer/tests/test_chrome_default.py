from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from print_designer import chrome_default

CHROMIUM = "print_designer.chrome_default.get_chromium_path"


class TestChromeDefault(FrappeTestCase):
	def make_format(self, name, print_designer=1, pdf_generator="wkhtmltopdf"):
		# Insert with the hook off so the starting generator is what the test asks for.
		with patch(CHROMIUM, return_value=None):
			doc = frappe.get_doc(
				{
					"doctype": "Print Format",
					"name": name,
					"doc_type": "Sales Invoice",
					"standard": "No",
					"custom_format": 0 if print_designer else 1,
					"print_format_type": "Jinja",
					"html": "<div></div>",
					"print_designer": print_designer,
					"pdf_generator": pdf_generator,
				}
			).insert(ignore_permissions=True)
		return doc

	def generator(self, name):
		return frappe.db.get_value("Print Format", name, "pdf_generator")

	def test_migrate_switches_only_print_designer_formats(self):
		pd = self.make_format("_Test PD Wkhtml")
		jinja = self.make_format("_Test Jinja Wkhtml", print_designer=0)
		modified = frappe.db.get_value("Print Format", pd.name, "modified")

		with patch(CHROMIUM, return_value="/x/headless_shell"):
			chrome_default.set_chrome_for_print_designer_formats()

		self.assertEqual(self.generator(pd.name), "chrome")
		self.assertEqual(frappe.db.get_value("Print Format", pd.name, "modified"), modified)
		self.assertEqual(self.generator(jinja.name), "wkhtmltopdf")

	def test_migrate_skips_without_chromium(self):
		pd = self.make_format("_Test PD No Chromium")
		with patch(CHROMIUM, return_value=None):
			chrome_default.set_chrome_for_print_designer_formats()
		self.assertEqual(self.generator(pd.name), "wkhtmltopdf")

	def test_migrate_respects_skip_flag(self):
		pd = self.make_format("_Test PD Skip Flag")
		with patch(CHROMIUM, return_value="/x/headless_shell"), patch.dict(
			frappe.conf, {chrome_default.SKIP_FLAG: 1}
		):
			chrome_default.set_chrome_for_print_designer_formats()
		self.assertEqual(self.generator(pd.name), "wkhtmltopdf")

	def test_new_print_designer_format_starts_on_chrome(self):
		with patch(CHROMIUM, return_value="/x/headless_shell"):
			doc = frappe.get_doc(
				{
					"doctype": "Print Format",
					"name": "_Test PD New",
					"doc_type": "Sales Invoice",
					"standard": "No",
					"print_format_type": "Jinja",
					"html": "<div></div>",
					"print_designer": 1,
				}
			).insert(ignore_permissions=True)
		self.assertEqual(doc.pdf_generator, "chrome")
