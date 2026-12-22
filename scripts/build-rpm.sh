#!/usr/bin/env bash
# Build an unsigned noarch RPM from the committed files at HEAD.
# Commit first: only tracked, committed files go into the package, so local-only files
# (personal favorites, notes, the font source zip) can never end up in it.
set -euo pipefail
cd "$(dirname "$0")/.."

candidate=$(git rev-parse HEAD)
python3 -B scripts/benchmark_pages.py --candidate "$candidate"

version=$(git show "$candidate:seru/__init__.py" | python3 -c 'import re, sys
print(re.search(r"^__version__\s*=\s*\"([^\"]+)\"", sys.stdin.read(), re.M).group(1))')
top="$PWD/dist/rpmbuild"
rm -rf "$top"
mkdir -p "$top/SOURCES"

git archive --format=tar.gz --prefix="seru-${version}/" \
    -o "$top/SOURCES/seru-${version}.tar.gz" "$candidate"

git show "$candidate:packaging/seru.spec" > "$top/seru.spec"
rpmbuild -ba \
    --define "_topdir $top" \
    --define "seru_version ${version}" \
    "$top/seru.spec"

echo
echo "Built:"
ls "$top"/RPMS/noarch/*.rpm
printf '%s\n' "$candidate" > dist/last-rpm.tmp
mv dist/last-rpm.tmp dist/last-rpm
echo "Install with: sudo dnf install --nogpgcheck <that file>"
