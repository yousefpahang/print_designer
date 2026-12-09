import asyncio
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from print_designer.pdf_generator.cdp_connection import CDPSocketClient
from print_designer.pdf_generator.page import Page


def make_page(reply_delay):
	"""Page whose printToPDF reply arrives `reply_delay` seconds after the request is sent."""
	loop = asyncio.new_event_loop()
	session = SimpleNamespace(loop=loop)
	session.wait_for_event = lambda event, timeout=3: CDPSocketClient.wait_for_event(session, event, timeout)

	async def send():
		reply = loop.create_future()
		loop.call_later(reply_delay, reply.set_result, {"result": {"stream": "stream-1"}})
		return reply

	page = Page.__new__(Page)
	page.session = session
	page.wait_for_pdf = asyncio.ensure_future(send(), loop=loop)
	return page, loop


class TestPdfStreamWait(FrappeTestCase):
	def test_waits_for_slow_reply(self):
		# Before the fix this raised InvalidStateError: Result is not set.
		page, loop = make_page(reply_delay=0.3)
		try:
			self.assertEqual(page.get_pdf_stream_id(), "stream-1")
		finally:
			loop.close()

	def test_clear_error_when_reply_never_arrives(self):
		page, loop = make_page(reply_delay=60)
		try:
			with patch.object(frappe, "log_error"):
				with self.assertRaisesRegex(TimeoutError, "not ready within 0.5 seconds"):
					page.get_pdf_stream_id(timeout=0.5)
		finally:
			loop.close()
