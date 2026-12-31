"""The offline click API is narrow, explicit and fail closed."""
import unittest
from unittest.mock import Mock, patch
from job_application_agent.browser_actions import click_next_offline
from job_application_agent.managed import ManagedError
from test_multi_page import form


class BrowserActionsTests(unittest.TestCase):
    def setUp(self):
        self.schema = form("First")
        self.page = Mock(url=self.schema.url)
        self.page.is_closed.return_value = False
        self.context = Mock(pages=[self.page])
        self.button = Mock()
        self.button.inner_text.return_value = "Next"
        self.button.evaluate.return_value = True
        self.handle = self.button.element_handle.return_value
        self.handle.evaluate.return_value = True
        self.page.locator.return_value.count.return_value = 1
        self.page.locator.return_value.all.return_value = [self.button]

    def call(self, snapshots, decision):
        with patch("job_application_agent.browser_actions.inspect_page", side_effect=snapshots):
            return click_next_offline(self.context, self.page, "jobs.example.com",
                                      self.schema, ask=Mock(return_value=decision), show=Mock())

    def test_click_single_approved_next_offline(self):
        self.assertTrue(self.call([self.schema, self.schema, form("Second")], "CLICK NEXT"))
        self.context.set_offline.assert_called_once_with(True)
        self.handle.click.assert_called_once_with(timeout=3000)
        self.page.locator.assert_called_with('button[type="button"]')

    def test_cancel_no_click(self):
        self.assertFalse(self.call([self.schema], "CANCEL"))
        self.handle.click.assert_not_called()

    def test_changed_snapshot_and_ambiguous_button(self):
        with self.assertRaisesRegex(ManagedError, "changed"):
            self.call([self.schema, form("Second")], "CLICK NEXT")
        self.handle.click.assert_not_called()
        self.page.locator.return_value.all.return_value = [self.button, self.button]
        with self.assertRaisesRegex(ManagedError, "unique"):
            self.call([self.schema], "CLICK NEXT")
        self.handle.click.assert_not_called()


class OnlineNextTests(unittest.TestCase):
    def setUp(self):
        BrowserActionsTests.setUp(self)
        self.page.locator.return_value.all.return_value = [self.button]
        self.handle.evaluate.side_effect = lambda expression, *args: (
            {"label": "Save and Continue", "type": "button", "automation_id": "", "id": "next", "name": ""}
            if "describe" in expression else True)

    def online_call(self, snapshots, decision="CLICK ONLINE NEXT", **kwargs):
        from job_application_agent.browser_actions import click_next_online
        with patch("job_application_agent.browser_actions.inspect_page", side_effect=snapshots):
            return click_next_online(self.context, self.page, "jobs.example.com", self.schema,
                                     ask=Mock(return_value=decision), show=Mock(), **kwargs)

    def test_online_click_requires_consent(self):
        result = self.online_call([self.schema], "CANCEL")
        self.assertEqual(result.status, "cancelled")
        self.assertFalse(result.click_attempted)
        self.context.set_offline.assert_called_once_with(True)
        self.handle.click.assert_not_called()

    def test_online_click_once_and_reisolates_before_return(self):
        from unittest.mock import call
        from dataclasses import replace
        second = form("Second")
        second = replace(second, fields=(replace(second.fields[0], locator=replace(second.fields[0].locator, selector="#second")),))
        result = self.online_call([self.schema, self.schema, self.schema, second, second, second, second])
        self.assertEqual(result.status, "advanced")
        self.assertTrue(result.click_attempted)
        self.handle.click.assert_called_once_with(timeout=3000)
        self.assertEqual(self.context.set_offline.call_args_list, [call(True), call(False), call(True)])

    def test_online_click_rejects_changed_snapshot_before_reconnecting(self):
        with self.assertRaisesRegex(ManagedError, "changed"):
            self.online_call([self.schema, form("Second")])
        self.context.set_offline.assert_called_once_with(True)
        self.handle.click.assert_not_called()

    def test_online_click_reisolates_on_cancel_after_permission(self):
        from unittest.mock import call
        decisions = iter([False, False, True])
        result = self.online_call([self.schema, self.schema, self.schema], cancelled=lambda: next(decisions))
        self.assertEqual(result.status, "cancelled")
        self.assertEqual(self.context.set_offline.call_args_list, [call(True), call(False), call(True)])
        self.handle.click.assert_called_once_with(timeout=3000)


    def test_unavailable_or_ambiguous_next_never_requests_consent(self):
        for controls in ([], [self.button, self.button]):
            with self.subTest(controls=len(controls)):
                self.context.reset_mock()
                self.page.locator.return_value.all.return_value = controls
                result = self.online_call([self.schema])
                self.assertEqual(result.status, "unavailable")
                self.assertFalse(result.network_authorized)
                self.context.set_offline.assert_called_once_with(True)
                self.handle.click.assert_not_called()

    def test_click_error_restores_isolation_without_retry(self):
        from playwright.sync_api import Error
        from unittest.mock import call
        self.handle.click.side_effect = Error("mock browser error")
        with self.assertRaisesRegex(ManagedError, "may have been attempted"):
            self.online_call([self.schema, self.schema, self.schema])
        self.handle.click.assert_called_once_with(timeout=3000)
        self.assertEqual(self.context.set_offline.call_args_list, [call(True), call(False), call(True)])
