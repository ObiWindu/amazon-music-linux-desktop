"""Packaging metadata must stay in sync across pyproject, RPM, Arch, Debian.

These are plain file checks (no build tools needed) so metadata drift is
caught by the unit CI job instead of at release time. The release
workflow derives the version from the tag and rewrites every location
below, so all of them must be present and parseable.
"""

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _read(rel: str) -> str:
    return (ROOT / rel).read_text(encoding="utf-8")


def test_versions_in_sync():
    pyproject = tomllib.loads(_read("pyproject.toml"))
    version = pyproject["project"]["version"]
    assert re.search(rf'(?m)^__version__ = "{re.escape(version)}"$', _read("src/amazon_music_desktop/__init__.py"))
    assert re.search(rf"(?m)^Version:\s*{re.escape(version)}$", _read("packaging/rpm/amazon-music-desktop.spec"))
    assert re.search(rf"(?m)^pkgver={re.escape(version)}$", _read("packaging/arch/PKGBUILD"))
    for flavour in ("debian", "ubuntu"):
        changelog = _read(f"packaging/{flavour}/changelog")
        assert changelog.startswith(f"amazon-music-desktop ({version}-1)"), flavour


def test_rpm_spec_build_requirements():
    spec = _read("packaging/rpm/amazon-music-desktop.spec")
    # %{python3_sitelib} is provided by python3-rpm-macros (via python3-devel);
    # without the BuildRequires the spec does not expand on a clean host.
    assert "BuildRequires:" in spec and "python3-devel" in spec
    assert "Source0:" in spec and "%{name}-%{version}.tar.gz" in spec
    assert "python3-pyside6" in spec  # Fedora runtime package name
    assert "qt6-qtwebengine" in spec


def test_arch_pkgbuild():
    pkgbuild = _read("packaging/arch/PKGBUILD")
    # The Arch PySide6 package is named "pyside6", not "python-pyside6".
    assert "depends=(" in pkgbuild and "'pyside6'" in pkgbuild
    assert "python-pyside6" not in pkgbuild.split("depends=")[1].split(")")[0]
    assert "qt6-webengine" in pkgbuild
    assert '"$pkgname-$pkgver.tar.gz"' in pkgbuild or "$pkgname-$pkgver.tar.gz" in pkgbuild


def test_debian_control_and_rules():
    for flavour in ("debian", "ubuntu"):
        control = _read(f"packaging/{flavour}/control")
        # Split PySide6 packages on modern Debian/Ubuntu, monolith as
        # alternative for older releases.
        assert "python3-pyside6.qtwebenginewidgets | python3-pyside6" in control
        assert "libqt6webenginecore6 | qt6-webengine-dev" in control
        rules = _read(f"packaging/{flavour}/rules")
        assert "cp -r src/amazon_music_desktop" in rules
        # Restrictive checkout modes must not leak into the package.
        assert "chmod 755" in rules and "chmod 644" in rules
        assert (ROOT / f"packaging/{flavour}/changelog").is_file()


def test_release_workflow_exists():
    workflow = _read(".github/workflows/release.yml")
    assert "tags:" in workflow
    assert "workflow_call" in workflow
    assert "sha256sum" in workflow
    assert "action-gh-release" in workflow
    assert "makepkg" in workflow
    assert "rpmbuild" in workflow
    assert "dpkg-buildpackage" in workflow
