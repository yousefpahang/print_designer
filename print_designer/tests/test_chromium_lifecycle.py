import os
import shutil
import subprocess
import sys
import time
from unittest.mock import patch

from frappe.tests.utils import FrappeTestCase

from print_designer.pdf_generator.cdp_connection import CDPSocketClient
from print_designer.pdf_generator.generator import FrappePDFGenerator


def proc_state(pid):
	"""Single-letter process state from /proc, or None when the pid is gone."""
	try:
		with open(f"/proc/{pid}/stat") as f:
			return f.read().rsplit(")", 1)[1].split()[0]
	except FileNotFoundError:
		return None


def bare_generator(process):
	"""Generator that manages `process`, without starting chromium."""
	generator = object.__new__(FrappePDFGenerator)
	generator._chromium_process = process
	generator._owner_pid = os.getpid()
	generator._devtools_url = "ws://test"
	generator.CHROMIUM_WEBSOCKET_URL = ""
	generator.USE_PERSISTENT_CHROMIUM = False
	return generator


class TestStopProcess(FrappeTestCase):
	def test_terminate_reaps_child(self):
		process = subprocess.Popen(["sleep", "60"], stderr=subprocess.PIPE)
		pid = process.pid
		generator = bare_generator(process)

		generator._stop_process()

		self.assertIsNotNone(process.returncode)
		self.assertIsNone(proc_state(pid), "child must be reaped, not left <defunct>")
		self.assertIsNone(generator._chromium_process)
		self.assertIsNone(generator._devtools_url)
		self.assertTrue(process.stderr.closed)

	def test_kill_when_sigterm_is_ignored(self):
		process = subprocess.Popen(["sh", "-c", "trap '' TERM; sleep 60 & wait"])
		time.sleep(0.2)
		generator = bare_generator(process)

		generator._stop_process(timeout=1)

		self.assertEqual(process.returncode, -9)
		self.assertIsNone(proc_state(process.pid))

	def test_already_exited_process_is_reaped(self):
		process = subprocess.Popen(["true"])
		time.sleep(0.2)
		self.assertEqual(proc_state(process.pid), "Z")
		generator = bare_generator(process)

		generator._stop_process()

		self.assertIsNone(proc_state(process.pid))

	def test_inherited_process_is_not_touched(self):
		process = subprocess.Popen(["sleep", "60"])
		generator = bare_generator(process)
		generator._owner_pid = -1  # as if inherited through fork
		try:
			generator._stop_process()
			self.assertIsNone(process.poll(), "must not signal a process we can not wait on")
		finally:
			process.kill()
			process.wait()


class TestCloseBrowser(FrappeTestCase):
	def setUp(self):
		self._saved = (FrappePDFGenerator._instance, list(FrappePDFGenerator._browsers))
		FrappePDFGenerator._browsers.clear()

	def tearDown(self):
		FrappePDFGenerator._instance, browsers = self._saved
		FrappePDFGenerator._browsers[:] = browsers

	def test_close_waits_for_leases(self):
		process = subprocess.Popen(["sleep", "60"])
		generator = bare_generator(process)
		FrappePDFGenerator._instance = generator
		generator.add_browser("lease-1")
		try:
			generator._close_browser()
			self.assertIsNone(process.poll(), "must not close while a render holds a lease")

			generator.release("lease-1")
			generator._close_browser()
			self.assertIsNone(proc_state(process.pid))
			self.assertIsNone(FrappePDFGenerator._instance)
		finally:
			if process.poll() is None:
				process.kill()
				process.wait()

	def test_after_request_does_not_start_chromium(self):
		from print_designer.pdf_generator.pdf import close_chromium

		FrappePDFGenerator._instance = None
		with patch.object(FrappePDFGenerator, "_initialize_chromium") as initialize:
			close_chromium()
		initialize.assert_not_called()

	def test_dead_chromium_is_reaped_when_rebuilt(self):
		dead = subprocess.Popen(["true"])
		time.sleep(0.2)
		FrappePDFGenerator._instance = bare_generator(dead)
		with patch.object(FrappePDFGenerator, "_initialize_chromium"):
			generator = FrappePDFGenerator()
		self.assertIsNot(generator, self._saved[0])
		self.assertIsNone(proc_state(dead.pid))


class TestParentDeathSignal(FrappeTestCase):
	def test_command_is_wrapped_with_setpriv(self):
		if not shutil.which("setpriv"):
			self.skipTest("setpriv not installed")
		generator = bare_generator(None)
		command = generator._with_parent_death_signal(["/bin/chromium", "--headless"])
		self.assertEqual(command[1:4], ["--pdeathsig", "KILL", "/bin/chromium"])

	def test_child_dies_with_killed_parent(self):
		"""A worker killed with SIGKILL (gunicorn timeout) must not leave chromium running."""
		if not shutil.which("setpriv"):
			self.skipTest("setpriv not installed")
		parent = subprocess.Popen(
			[
				sys.executable,
				"-c",
				"import subprocess, sys, time;"
				"p = subprocess.Popen(['setpriv', '--pdeathsig', 'KILL', 'sleep', '60']);"
				"print(p.pid, flush=True); time.sleep(60)",
			],
			stdout=subprocess.PIPE,
			text=True,
		)
		child_pid = int(parent.stdout.readline())
		# wait until setpriv has set the signal and exec'd the command.
		for _ in range(50):
			with open(f"/proc/{child_pid}/comm") as f:
				if f.read().strip() == "sleep":
					break
			time.sleep(0.1)
		self.assertIsNotNone(proc_state(child_pid))

		parent.kill()
		parent.wait()

		for _ in range(50):
			if proc_state(child_pid) in (None, "Z"):
				break
			time.sleep(0.1)
		self.assertIn(proc_state(child_pid), (None, "Z"), "child kept running after its parent died")


class SilentConnection:
	"""WebSocket stand-in that accepts commands and never answers."""

	async def send(self, message):
		pass

	async def close(self):
		pass


class TestCDPTimeout(FrappeTestCase):
	def test_unanswered_command_times_out(self):
		client = CDPSocketClient("ws://unused")
		client.connection = SilentConnection()
		client.timeout = 0.3
		try:
			with self.assertRaises(TimeoutError):
				client.send("Page.printToPDF")
			self.assertEqual(client.pending_messages, {}, "timed-out command must be forgotten")
		finally:
			client.disconnect()
		self.assertTrue(client.loop.is_closed())

	def test_closed_socket_fails_pending_commands(self):
		client = CDPSocketClient("ws://unused")
		future = client.loop.create_future()
		client.pending_messages[1] = future
		client.pending_messages[("Page.navigate", None, None, None)] = future

		client._fail_pending(ConnectionError("closed"))

		self.assertIsInstance(future.exception(), ConnectionError)
		self.assertEqual(client.pending_messages, {})
		client.loop.close()


class TestWaitForEvent(FrappeTestCase):
	def test_timeout_does_not_cancel_event(self):
		"""A late CDP event must still resolve; cancelling it made .result() raise CancelledError."""
		client = CDPSocketClient("ws://unused")
		future = client.loop.create_future()
		try:
			client.wait_for_event(future, timeout=0.1)
			self.assertFalse(future.cancelled())
			future.set_result("late")
			self.assertEqual(future.result(), "late")
		finally:
			client.loop.close()


class RecordingSession:
	"""CDPSocketClient stand-in that records commands."""

	def __init__(self):
		self.sent = []

	def send(self, method, params=None, session_id=None, return_future=False):
		self.sent.append((method, session_id))
		return {}, None

	def start_listener(self, method, callback, session_id=None, target_id=None, frame_id=None):
		return (callback, None, {})


class TestFetchIsPageScoped(FrappeTestCase):
	def test_fetch_commands_use_page_session(self):
		"""
		Fetch sent without a sessionId intercepts requests of every page in the shared
		chromium: concurrent renders then pause each other's requests and hang.
		"""
		from print_designer.pdf_generator.page import Page

		page = Page.__new__(Page)
		page.session = RecordingSession()
		page.session_id = "PAGE-SESSION"
		page.target_id = "T1"
		page.frame_id = "F1"

		page.intercept_request_and_fulfill("http://example.test/")
		page.intercept_request_for_local_resources()

		fetch = [sent for sent in page.session.sent if sent[0].startswith("Fetch.")]
		self.assertTrue(fetch)
		for method, session_id in fetch:
			self.assertEqual(session_id, "PAGE-SESSION", f"{method} must be sent on the page session")
