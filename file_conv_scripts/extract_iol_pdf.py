"""
Extract text from IOL yearly booklet PDFs using PyMuPDF.

Mirrors raw_pdf/<lang>/*.pdf into dataset/raw_pdf_extracted/<lang>/<stem>/,
writing one .txt per page and a combined full_text.txt.
"""

from pathlib import Path

import pymupdf


RAW_PDF_DIR = Path(__file__).resolve().parent.parent / "raw_pdf"
OUTPUT_DIR = Path(__file__).resolve().parent.parent / "dataset" / "raw_pdf_extracted"

MAX_PAGES = 30


def extract_pdf(pdf_path: Path, out_dir: Path) -> None:
    page_dir = out_dir / pdf_path.stem


    doc = pymupdf.open(pdf_path)
    if len(doc) > MAX_PAGES:
        print(f"Skipped '{pdf_path.name}' — {len(doc)} pages (exceeds {MAX_PAGES})")
        return

    page_dir.mkdir(parents=True, exist_ok=True)

    print(f"Opened '{pdf_path.name}' — {len(doc)} pages")

    full_parts: list[str] = []

    for page_num, page in enumerate(doc, start=1):
        text = page.get_text("text")
        (page_dir / f"page_{page_num:03d}.txt").write_text(text, encoding="utf-8")
        full_parts.append(f"=== Page {page_num} ===\n{text}")
        print(f"  Page {page_num:3d}: {len(text):5d} chars")

    (page_dir / "full_text.txt").write_text("\n\n".join(full_parts), encoding="utf-8")
    print(f"  -> {page_dir}\n")


def main() -> None:
    for lang_dir in sorted(RAW_PDF_DIR.iterdir()):
        if not lang_dir.is_dir():
            continue
        pdfs = sorted(lang_dir.glob("*.pdf"))
        if not pdfs:
            continue
        print(f"\n[{lang_dir.name}] {len(pdfs)} PDF(s)")
        out_lang_dir = OUTPUT_DIR / lang_dir.name
        for pdf_path in pdfs:
            extract_pdf(pdf_path, out_lang_dir)


if __name__ == "__main__":
    main()
