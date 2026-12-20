# Built by scripts/build-rpm.sh, which passes the version from seru/__init__.py:
#   rpmbuild -ba --define "seru_version 4.3" packaging/seru.spec
Name:           seru
Version:        %{seru_version}
Release:        1%{?dist}
Summary:        Native GNOME application for local media libraries
# Application code is GPL-3.0-or-later; the bundled fonts keep their own licenses
# (Cantarell, Dosis, Comic Relief: OFL-1.1; Ubuntu: Ubuntu Font Licence 1.0).
License:        GPL-3.0-or-later AND OFL-1.1 AND Ubuntu-font-1.0
URL:            https://github.com/Iroddyan/Seru
Source0:        seru-%{version}.tar.gz
BuildArch:      noarch

BuildRequires:  desktop-file-utils
BuildRequires:  appstream

Requires:       python3-gobject
Requires:       gtk4 >= 4.12
Requires:       libadwaita
Requires:       pango >= 1.56
Requires:       sqlite-libs >= 3.35
Requires:       celluloid
Requires:       /usr/bin/ffprobe

%description
Seru indexes, browses, and organizes local Anime, TV Shows, Movies, and Cartoons,
with optional metadata and playback through Celluloid.

%prep
%autosetup -n seru-%{version}

%build
# Pure Python; nothing to compile.

%install
install -d %{buildroot}%{_datadir}/seru
cp -a seru assets seru-icon.png seru-icon.svg %{buildroot}%{_datadir}/seru/
find %{buildroot}%{_datadir}/seru -name '__pycache__' -type d -prune -exec rm -rf {} +
install -Dpm 0755 packaging/seru %{buildroot}%{_bindir}/seru
install -Dpm 0644 packaging/com.iroddyan.Seru.desktop \
    %{buildroot}%{_datadir}/applications/com.iroddyan.Seru.desktop
install -Dpm 0644 packaging/com.iroddyan.Seru.metainfo.xml \
    %{buildroot}%{_datadir}/metainfo/com.iroddyan.Seru.metainfo.xml
install -Dpm 0644 seru-icon.png \
    %{buildroot}%{_datadir}/icons/hicolor/512x512/apps/seru.png
install -Dpm 0644 seru-icon.svg \
    %{buildroot}%{_datadir}/icons/hicolor/scalable/apps/seru.svg

%check
desktop-file-validate %{buildroot}%{_datadir}/applications/com.iroddyan.Seru.desktop
appstreamcli validate --no-net %{buildroot}%{_datadir}/metainfo/com.iroddyan.Seru.metainfo.xml

%files
%license LICENSE
%doc README.md
%{_bindir}/seru
%{_datadir}/seru/
%{_datadir}/applications/com.iroddyan.Seru.desktop
%{_datadir}/metainfo/com.iroddyan.Seru.metainfo.xml
%{_datadir}/icons/hicolor/512x512/apps/seru.png
%{_datadir}/icons/hicolor/scalable/apps/seru.svg

%changelog
* Fri Dec 18 2026 Iroddyan - %{version}-1
- Build from the repository's packaging/ directory with scripts/build-rpm.sh
