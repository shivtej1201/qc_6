"""Pack docs/sitemap-qc/ (everything except archive/) into archive/SITEMAP_QC_DOCUMENTATION_PACKAGE.zip.
Entries are sorted and dated 26 December 2026 so the archive is the same on every machine. usage: python build_zip.py"""
import os
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
PKG = os.path.dirname(os.path.dirname(HERE))
OUT = os.path.join(PKG, "archive", "SITEMAP_QC_DOCUMENTATION_PACKAGE.zip")
STAMP = (2026, 12, 26, 0, 0, 0)


def main():
    files = []
    for root, dirs, names in os.walk(PKG):
        dirs[:] = sorted(d for d in dirs if d not in ("archive", "__pycache__", "benchfiles"))
        files += [os.path.join(root, n) for n in names if not n.endswith((".pyc", ".log")) and n != "MODE"]
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for p in sorted(files):
            info = zipfile.ZipInfo("sitemap-qc/" + os.path.relpath(p, PKG).replace(os.sep, "/"), STAMP)
            info.compress_type = zipfile.ZIP_DEFLATED
            with open(p, "rb") as f:
                z.writestr(info, f.read())
    print(OUT, len(files), "files", os.path.getsize(OUT), "bytes")


if __name__ == "__main__":
    main()
