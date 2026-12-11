#!/usr/bin/env python3
"""Make the final investor memo .docx: Ian's memo word for word, with the
"Bohdan add financial info here" placeholder replaced by Bohdan's section.

Run:  python3 scripts/build_final_memo.py
"""
import re
import zipfile
from pathlib import Path
from xml.sax.saxutils import escape

P = Path(__file__).resolve().parent.parent / "portfolio"
SRC = P / "records" / "Terra-Investor-Memo-Ian-draft.docx"
OUT = P / "files" / "Terra-Investor-Memo.docx"
PLACEHOLDER = "Bohdan add financial info here"


def paragraphs():
    """Final memo text as a list of paragraphs (title first)."""
    xml = zipfile.ZipFile(SRC).read("word/document.xml").decode()
    out = []
    for p in re.findall(r"<w:p[ >].*?</w:p>", xml, flags=re.S):
        text = "".join(re.findall(r"<w:t[^>]*>([^<]*)</w:t>", p))
        text = text.replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">")
        if text.strip() == PLACEHOLDER:
            out += (P / "data" / "memo_financial_section.txt").read_text().strip().split("\n")
        elif text.strip():
            out.append(text)
    return out


def main():
    zin = zipfile.ZipFile(SRC)
    xml = zin.read("word/document.xml").decode()
    section = (P / "data" / "memo_financial_section.txt").read_text().strip().split("\n")
    new = "".join(f'<w:p><w:r><w:t xml:space="preserve">{escape(t)}</w:t></w:r></w:p>' for t in section)
    pattern = r"<w:p>(?:(?!</w:p>).)*?" + re.escape(PLACEHOLDER) + r".*?</w:p>"
    xml2, n = re.subn(pattern, lambda m: new, xml, count=1, flags=re.S)
    assert n == 1, "placeholder paragraph not found"
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as zout:
        for item in zin.infolist():
            data = xml2.encode() if item.filename == "word/document.xml" else zin.read(item.filename)
            zout.writestr(item, data)
    print("wrote", OUT)


if __name__ == "__main__":
    main()
