Fonts embedded in the PDF reports (qc6/pdf_style.py). Licence: SIL Open Font License 1.1 (OFL-*.txt; no Reserved
Font Name is declared).

- jetbrains-mono-latin[-ext]-400-normal.woff2: copies of web/src/styles/fonts (the app's self-hosted fonts).
- instrument-sans-latin[-ext]-{400,600}-normal.woff2: static instances (wght 400 and 600) of the app's variable
  Instrument Sans (web/src/styles/fonts/instrument-sans-latin[-ext]-wght-normal.woff2), made with fontTools 4.69.1
  (varLib.instancer). Chromium writes a variable font into a PDF as Type 3 glyphs; static instances embed as
  ordinary subset TrueType fonts (smaller, selectable, render the same in every viewer).
