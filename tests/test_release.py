import unittest
from scripts.prepare_release import bump


class ReleaseVersionTests(unittest.TestCase):
    def test_patch(self):
        self.assertEqual(bump("1.2.3", "patch"), "1.2.4")

    def test_minor(self):
        self.assertEqual(bump("1.2.3", "minor"), "1.3.0")

    def test_major(self):
        self.assertEqual(bump("1.2.3", "major"), "2.0.0")
