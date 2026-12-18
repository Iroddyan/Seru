#!/usr/bin/env bash
# Build an unsigned noarch RPM from the committed files at HEAD.
# Commit first: only tracked, committed files go into the package, so local-only files
# (personal favorites, notes, the font source zip) can never end up in it.
set -euo pipefail
cd "$(dirname "$0")/.."

version=$(python3 - <<'PY'
import pathlib, re
text = pathlib.Path("seru/__init__.py").read_text()
print(re.search(r'__version__\s*=\s*"([^"]+)"', text).group(1))
PY
)
top="$PWD/dist/rpmbuild"
rm -rf "$top"
mkdir -p "$top/SOURCES"

git archive --format=tar.gz --prefix="seru-${version}/" \
    -o "$top/SOURCES/seru-${version}.tar.gz" HEAD

rpmbuild -ba \
    --define "_topdir $top" \
    --define "seru_version ${version}" \
    packaging/seru.spec

echo
echo "Built:"
ls "$top"/RPMS/noarch/*.rpm
echo "Install with: sudo dnf install --nogpgcheck <that file>"
