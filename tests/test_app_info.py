"""Offline App Info collection and privacy checks."""
from subprocess import CompletedProcess, TimeoutExpired
import unittest
from unittest.mock import patch

from seru.app_info import AppInfo, InfoField, _QUERIES, _SEPARATOR, read_app_info


def package_result(**overrides):
    values = {
        "Name": "seru", "Version": "7.9", "Release": "1.fc44", "Architecture": "noarch",
        "Install Date": "installed privately", "Group": "Unspecified", "Size": "1234",
        "License": "GPL-3.0-or-later", "Source RPM": "seru-7.9.src.rpm",
        "Build Date": "build date", "Build Host": "private-host", "Project URL": "https://example.org",
        "Summary": "summary", "Description": "line one\nline two",
    }
    values.update(overrides)
    return _SEPARATOR.join(values.get(label, "(none)") for label, _, _ in _QUERIES)


class AppInfoTests(unittest.TestCase):
    @patch("seru.app_info.shutil.which", return_value=None)
    def test_no_rpm_is_available_offline(self, _which):
        info = read_app_info()
        self.assertEqual(info.ownership, "Not available")
        self.assertEqual(info.package, ())
        self.assertIn("not available", info.package_status)

    @patch("seru.app_info.shutil.which", return_value="/usr/bin/rpm")
    @patch("seru.app_info._run_rpm")
    def test_unowned_checkout_and_older_installed_package_are_distinct(self, run, _which):
        run.side_effect = [CompletedProcess([], 1, "file x is not owned by any package", ""),
                           CompletedProcess([], 0, package_result(), "")]
        with patch("seru.__version__", "8.9"):
            info = read_app_info()
        self.assertEqual(info.running_version, "8.9")
        self.assertEqual(info.ownership, "Not owned by the installed Seru RPM")
        self.assertIn("may differ", info.package_status)
        self.assertEqual(next(f.value for f in info.package if f.label == "Version"), "7.9")
        self.assertEqual(next(f.value for f in info.package if f.label == "Signature"), "None reported")
        self.assertEqual(next(f.value for f in info.package if f.label == "Size"), "1,234 bytes")
        self.assertIn("line one\nline two", info.report())
        self.assertNotIn("installed privately", info.report())
        self.assertNotIn("private-host", info.report())
        self.assertIn("installed privately", info.report(include_private=True))
        self.assertIn("private-host", info.report(include_private=True))

    @patch("seru.app_info.shutil.which", return_value="/usr/bin/rpm")
    @patch("seru.app_info._run_rpm")
    def test_installed_owner_and_signature(self, run, _which):
        run.side_effect = [CompletedProcess([], 0, "seru", ""),
                           CompletedProcess([], 0, package_result(**{"RSA Signature": "RSA/SHA256, key ID abc"}), "")]
        with patch("seru.__version__", "7.9"):
            info = read_app_info()
        self.assertEqual(info.ownership, "Installed Seru RPM")
        self.assertIn("versions match", info.package_status)
        self.assertEqual(next(f.value for f in info.package if f.label == "Signature"),
                         "RSA/SHA256, key ID abc")

    @patch("seru.app_info.shutil.which", return_value="/usr/bin/rpm")
    @patch("seru.app_info._run_rpm")
    def test_installed_file_with_running_version_mismatch_is_reported(self, run, _which):
        run.side_effect = [CompletedProcess([], 0, "seru", ""),
                           CompletedProcess([], 0, package_result(), "")]
        with patch("seru.__version__", "8.1"):
            info = read_app_info()
        self.assertIn("versions differ", info.package_status)

    @patch("seru.app_info.shutil.which", return_value="/usr/bin/rpm")
    @patch("seru.app_info._run_rpm")
    def test_missing_package(self, run, _which):
        run.side_effect = [CompletedProcess([], 1, "file x is not owned by any package", ""),
                           CompletedProcess([], 1, "package seru is not installed", "")]
        self.assertIn("not installed", read_app_info().package_status)

    @patch("seru.app_info.shutil.which", return_value="/usr/bin/rpm")
    @patch("seru.app_info._run_rpm")
    def test_unexpected_output_and_timeout_are_unavailable(self, run, _which):
        run.side_effect = [CompletedProcess([], 1, "", "database is inaccessible"),
                           CompletedProcess([], 0, "not enough fields", "")]
        info = read_app_info()
        self.assertEqual(info.ownership, "Not available")
        self.assertIn("not available", info.package_status)
        run.side_effect = TimeoutExpired("rpm", 5)
        self.assertIn("not available", read_app_info().package_status)

    def test_report_excludes_private_fields_unless_requested(self):
        info = AppInfo("1.0", "Not available", (InfoField("Public", "yes"),
                       InfoField("Build Host", "secret", True)), "status")
        self.assertNotIn("secret", info.report())
        self.assertIn("secret", info.report(True))


if __name__ == "__main__":
    unittest.main()
