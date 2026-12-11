import frappe
from frappe.utils.data import cint

from print_designer.pdf import measure_time
from print_designer.pdf_generator.browser import Browser
from print_designer.pdf_generator.generator import FrappePDFGenerator
from print_designer.pdf_generator.pdf_merge import PDFTransformer

DOWNLOAD_PDF_PATH = "/api/method/frappe.utils.print_format.download_pdf"
# Requests that can render with chrome; chromium is closed after them.
PDF_REQUEST_PATHS = (
	DOWNLOAD_PDF_PATH,
	"/api/method/frappe.utils.print_format.download_multi_pdf",
	"/api/method/frappe.utils.print_format.download_multi_pdf_async",
	"/api/method/frappe.utils.print_format.report_to_pdf",
)


def before_request():
	if frappe.request.path == DOWNLOAD_PDF_PATH or frappe.request.path == "/printview":
		frappe.local.form_dict.pdf_generator = (
			frappe.request.args.get(
				"pdf_generator",
				frappe.get_cached_value("Print Format", frappe.request.args.get("format"), "pdf_generator"),
			)
			or "wkhtmltopdf"
		)
	if frappe.request.path == DOWNLOAD_PDF_PATH and frappe.local.form_dict.pdf_generator == "chrome":
		# Initialize the browser
		FrappePDFGenerator()
		return


def after_request():
	if frappe.request.path in PDF_REQUEST_PATHS:
		close_chromium()


def after_job(*args, **kwargs):
	# PDFs rendered in background jobs (email attachments, prepared reports).
	close_chromium()


def close_chromium():
	"""
	Stop and reap this worker's chromium unless it is persistent or still in use.
	Uses the existing instance: calling FrappePDFGenerator() here would start a new
	chromium when the old one has died, only to stop it again.
	"""
	generator = FrappePDFGenerator._instance
	if generator is None:
		return
	if getattr(generator, "USE_PERSISTENT_CHROMIUM", False):
		return
	generator._close_browser()


@measure_time
def get_pdf(print_format, html, options, output, pdf_generator=None):
	if pdf_generator != "chrome":
		# Use the default pdf generator
		return
	# scrubbing url to expand url is not required as we have set url.
	# also, planning to remove network requests anyway 🤞
	# lease keeps chromium running for this render even if another thread
	# finishes its request and tries to close it.
	generator, lease = FrappePDFGenerator.acquire()
	try:
		browser = Browser(generator, print_format, html, options)
		transformer = PDFTransformer(browser)
		# transforms and merges header, footer into body pdf and returns merged pdf
		return transformer.transform_pdf(output=output)
	finally:
		generator.release(lease)
