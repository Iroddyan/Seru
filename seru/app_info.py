"""Offline, read-only information about the running app and installed RPM."""
from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import subprocess

import seru


@dataclass(frozen=True)
class InfoField:
    label: str
    value: str
    private: bool = False


@dataclass(frozen=True)
class AppInfo:
    running_version: str
    ownership: str
    package: tuple[InfoField, ...]
    package_status: str

    def report(self, include_private: bool = False) -> str:
        """Format only the facts the user has explicitly chosen to copy."""
        lines = ["Seru — App Info", "", "Running app",
                 f"Version: {self.running_version}", f"Installation: {self.ownership}",
                 "", "Installed RPM", self.package_status]
        lines.extend(f"{field.label}: {field.value}" for field in self.package
                     if include_private or not field.private)
        return "\n".join(lines)


_QUERIES = (
    ("Name", "%{NAME}", False),
    ("Version", "%{VERSION}", False),
    ("Release", "%{RELEASE}", False),
    ("Architecture", "%{ARCH}", False),
    ("Install Date", "%{INSTALLTIME:date}", True),
    ("Group", "%{GROUP}", False),
    ("Size", "%{SIZE}", False),
    ("License", "%{LICENSE}", False),
    ("RSA Signature", "%{RSAHEADER:pgpsig}", False),
    ("DSA Signature", "%{DSAHEADER:pgpsig}", False),
    ("PGP Signature", "%{SIGPGP:pgpsig}", False),
    ("GPG Signature", "%{SIGGPG:pgpsig}", False),
    ("Source RPM", "%{SOURCERPM}", False),
    ("Build Date", "%{BUILDTIME:date}", False),
    ("Build Host", "%{BUILDHOST}", True),
    ("Project URL", "%{URL}", False),
    ("Summary", "%{SUMMARY}", False),
    ("Description", "%{DESCRIPTION}", False),
)
_SEPARATOR = "\x1f"


def _run_rpm(binary: str, *args: str) -> subprocess.CompletedProcess[str]:
    # A fixed locale makes the RPM ownership/not-installed diagnostics recognizable.
    env = os.environ.copy()
    env["LC_ALL"] = "C"
    return subprocess.run([binary, *args], capture_output=True, text=True,
                          errors="replace", timeout=5, check=False, env=env)


def _clean(value: str, label: str) -> str:
    value = value.strip()
    if value in ("", "(none)", "(not set)"):
        return "Not available"
    if label == "Size" and value.isdigit():
        return f"{int(value):,} bytes"
    return value


def read_app_info() -> AppInfo:
    """Read local RPM metadata without requiring RPM or contacting a network."""
    version = seru.__version__
    binary = shutil.which("rpm")
    if not binary:
        return AppInfo(version, "Not available", (), "RPM information is not available on this system.")

    ownership = "Not available"
    try:
        running_file = str(Path(seru.__file__).resolve())
        owner = _run_rpm(binary, "-qf", "--queryformat", "%{NAME}", "--", running_file)
        if owner.returncode == 0:
            ownership = ("Installed Seru RPM" if owner.stdout.strip() == "seru"
                         else "Not owned by the installed Seru RPM")
        elif "is not owned by any package" in (owner.stdout + owner.stderr):
            ownership = "Not owned by the installed Seru RPM"

        query = _SEPARATOR.join(item[1] for item in _QUERIES)
        result = _run_rpm(binary, "-q", "--queryformat", query, "--", "seru")
        if result.returncode != 0:
            if "package seru is not installed" in (result.stdout + result.stderr):
                status = "Seru is not installed as an RPM."
            else:
                status = "RPM package information is not available."
            return AppInfo(version, ownership, (), status)
        values = result.stdout.split(_SEPARATOR)
        if len(values) != len(_QUERIES):
            return AppInfo(version, ownership, (), "RPM package information is not available.")
        fields = tuple(InfoField(label, _clean(value, label), private)
                       for (label, _, private), value in zip(_QUERIES, values))
        signatures = [f.value for f in fields if f.label.endswith(" Signature")
                      and f.value != "Not available"]
        first_signature = next(i for i, f in enumerate(fields) if f.label == "RSA Signature")
        fields = (fields[:first_signature] +
                  (InfoField("Signature", "; ".join(signatures) if signatures else "None reported"),) +
                  tuple(f for f in fields[first_signature:] if not f.label.endswith(" Signature")))
        if ownership == "Installed Seru RPM":
            package_version = next(f.value for f in fields if f.label == "Version")
            status = ("The running file is owned by this RPM; the running and package versions match."
                      if package_version == version else
                      "The running file is owned by this RPM, but the running and package versions differ.")
        else:
            status = "These details describe the installed RPM, which may differ from the running app."
        return AppInfo(version, ownership, fields, status)
    except (OSError, subprocess.SubprocessError):
        return AppInfo(version, ownership, (), "RPM package information is not available.")
