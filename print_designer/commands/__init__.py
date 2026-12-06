import click
import frappe
from frappe.commands import pass_context


@click.command("setup-chrome", help="setup chrome (server-side) for pdf generation")
@pass_context
def setup_chorme(context):
	from print_designer.install import find_or_download_chromium_executable, setup_chromium

	# Without frappe.init, frappe.local.sites_path is None and reading
	# common_site_config.json fails with "expected str ... not NoneType".
	if not context.sites:
		# No site: download Chromium at bench level only. The "chrome" PDF
		# generator option needs a site database, so it is skipped here.
		frappe.init("")
		try:
			find_or_download_chromium_executable()
		finally:
			frappe.destroy()
		return

	for site in context.sites:
		frappe.init(site)
		frappe.connect()
		try:
			setup_chromium()
			frappe.db.commit()
		finally:
			frappe.destroy()


commands = [setup_chorme]
