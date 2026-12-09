"""Use Chrome as the PDF generator for Print Designer formats.

Print Format.pdf_generator defaults to "wkhtmltopdf", so Print Designer formats
created or imported without it render through wkhtmltopdf and print wrongly.

- after_migrate: switch every Print Designer format that is not on "chrome" to "chrome".
- Print Format before_insert: new Print Designer formats start on "chrome".

Nothing changes when Chromium is missing (switching would break printing), or when
site/common config sets `print_designer_keep_pdf_generator: 1`.
Non Print Designer (Jinja / standard) formats are never touched.
"""

import os
import platform
from pathlib import Path

import click
import frappe
from frappe.query_builder.functions import Coalesce

SKIP_FLAG = "print_designer_keep_pdf_generator"
CHROME = "chrome"


def get_chromium_path() -> str | None:
	"""Chromium executable the PDF generator will use, or None when it is missing.

	Same lookup as FrappePDFGenerator: config `chromium_binary_path` / `chromium_path`,
	else `<bench>/chromium/<platform executable>`.
	"""
	from print_designer.pdf_generator.generator import FrappePDFGenerator

	configured = frappe.conf.get("chromium_binary_path") or frappe.conf.get("chromium_path")
	if configured:
		path = Path(configured)
	else:
		parts = FrappePDFGenerator.EXECUTABLE_PATHS.get(platform.system().lower())
		if not parts:
			return None
		path = Path(frappe.utils.get_bench_path(), "chromium", *parts)

	if path.exists() and os.access(path, os.X_OK):
		return str(path)
	return None


def _chrome_option_exists() -> bool:
	field = frappe.get_meta("Print Format").get_field("pdf_generator")
	return bool(field and CHROME in (field.options or "").split("\n"))


def _can_switch() -> bool:
	return not frappe.conf.get(SKIP_FLAG) and bool(get_chromium_path())


def get_formats_to_switch() -> list[str]:
	pf = frappe.qb.DocType("Print Format")
	return (
		frappe.qb.from_(pf)
		.select(pf.name)
		.where(pf.print_designer == 1)
		.where(Coalesce(pf.pdf_generator, "") != CHROME)
		.run(pluck=True)
	)


def set_chrome_for_print_designer_formats():
	"""after_migrate: move Print Designer formats to the Chrome PDF generator."""
	if frappe.conf.get(SKIP_FLAG):
		return

	names = get_formats_to_switch()
	if not names:
		return

	if not get_chromium_path():
		click.secho(
			f"print_designer: Chromium not found, {len(names)} Print Designer format(s) left on "
			"wkhtmltopdf. Run: "
			f"bench --site {frappe.local.site} execute print_designer.install.setup_chromium",
			fg="yellow",
		)
		return

	from print_designer.install import set_pdf_generator_option

	set_pdf_generator_option()

	for name in names:
		# Keep `modified`: standard formats are re-imported from JSON only when the file
		# is newer, and this must not hide later layout updates.
		frappe.db.set_value("Print Format", name, "pdf_generator", CHROME, update_modified=False)

	click.echo(f"print_designer: switched {len(names)} Print Designer format(s) to Chrome PDF generator")


def set_chrome_on_new_format(doc, method=None):
	"""Print Format before_insert: new Print Designer formats start on Chrome."""
	if not doc.get("print_designer") or doc.get("pdf_generator") == CHROME:
		return
	if doc.get("pdf_generator") not in (None, "", "wkhtmltopdf"):
		return
	if _can_switch() and _chrome_option_exists():
		doc.pdf_generator = CHROME
