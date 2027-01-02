#!/usr/bin/env bash
# Builds word/*.docx (pandoc) and pdf/*.pdf (pandoc HTML printed by Chromium / Playwright) from the Markdown in this
# folder, plus one combined QC_V6_Handbook. Needs pandoc and Node with Playwright. Run: docs/handbook/build.sh
set -euo pipefail
export LC_ALL=C.UTF-8 LANG=C.UTF-8   # pandoc reads its arguments in the locale's encoding
cd "$(dirname "$0")"
DOCS=(README.md 01_USER_GUIDE.md 02_SOP.md 03_DATA_WORKBOOK_GUIDE.md 04_IMAGE_QC_GUIDE.md 05_ADMIN_SETUP_GUIDE.md
      06_TROUBLESHOOTING_FAQ.md 07_RELEASE_NOTES.md 08_QUICK_REFERENCE.md)
mkdir -p word pdf
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
name_of() { local n="${1%.md}"; [ "$n" = README ] && n="00_INDEX"; echo "QC_V6_$n"; }
# links between the documents point at the .md files; in Word / PDF they point at the .docx / .pdf of the same name
relink() { sed -E 's/\]\(README\.md\)/](QC_V6_00_INDEX.EXT)/g; s/\]\((0[0-9]_[A-Z_]+)\.md\)/](QC_V6_\1.EXT)/g' "$1" | sed "s/\.EXT)/.$2)/g"; }
for f in "${DOCS[@]}"; do
  n=$(name_of "$f")
  relink "$f" docx > "$tmp/$n.md"
  pandoc "$tmp/$n.md" -f gfm -t docx --lua-filter tools/widths.lua -o "word/$n.docx"
  relink "$f" pdf > "$tmp/$n.pdf.md"
  pandoc "$tmp/$n.pdf.md" -f gfm -t html5 -s --lua-filter tools/widths.lua --css "$PWD/tools/handbook.css" \
    --metadata pagetitle="$(head -1 "$f" | sed 's/^# //')" -o "$tmp/$n.html"
  node tools/print.js "$tmp/$n.html" "pdf/$n.pdf"
done
# one combined document, each part on a new page, with a contents list; links between parts jump inside it
{ for f in "${DOCS[@]}"; do
    echo '<div class="doc">'; echo
    sed -E 's/\]\(README\.md\)/](#qc-v6-handbook)/g; s/\]\((0[0-9]_[A-Z_]+)\.md\)/](#)/g' "$f"
    echo; echo '</div>'; echo
  done; } > "$tmp/all.md"
pandoc "$tmp/all.md" -f gfm -t html5 -s --toc --toc-depth=2 --lua-filter tools/widths.lua --css "$PWD/tools/handbook.css" \
  --metadata title="QC V6 Handbook" --metadata subtitle="User Guide · SOP · Data Workbook · Image QC · Admin · FAQ · Release Notes" \
  -o "$tmp/all.html"
node tools/print.js "$tmp/all.html" pdf/QC_V6_Handbook.pdf
pandoc "$tmp/all.md" -f gfm -t docx --lua-filter tools/widths.lua --toc --toc-depth=1 \
  --metadata title="QC V6 Handbook" -o word/QC_V6_Handbook.docx
ls -1 word pdf
