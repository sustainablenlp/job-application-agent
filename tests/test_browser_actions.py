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
