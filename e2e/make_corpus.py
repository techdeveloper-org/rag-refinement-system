"""Generate the deterministic E2E corpus PDF (a small employee handbook).

The document is intentionally structured: a real table of contents, numbered
chapters, and distinctive facts per section so routing, retrieval and answer
grounding can all be asserted against known ground truth.

Usage:
    python e2e/make_corpus.py     # writes e2e/fixtures/employee_handbook.pdf
"""

from __future__ import annotations

from pathlib import Path

import fitz  # PyMuPDF

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "e2e" / "fixtures" / "employee_handbook.pdf"

TITLE = "Acme Employee Handbook"
SUBJECT = "Policies, Benefits and Security"

# (chapter number, title, [ (page paragraph blocks) ])
CHAPTERS: list[tuple[str, str, list[str]]] = [
    (
        "1",
        "Introduction and Company Overview",
        [
            "Acme Robotics was founded in 2011 and designs collaborative warehouse "
            "robots. The company operates three offices: Pune, Berlin, and Austin.",
            "This handbook is the authoritative source for employment policies. Where "
            "a local law conflicts with this handbook, the local law prevails.",
        ],
    ),
    (
        "2",
        "Expense Reimbursement Policy",
        [
            "Employees must submit expense claims within 30 calendar days of the "
            "expense date. Claims submitted after 30 days require director approval.",
            "The standard mileage reimbursement rate is 0.42 USD per kilometre for "
            "approved business travel. Receipts are mandatory above 25 USD.",
            "Hotel expenses are capped at 180 USD per night in tier-one cities and "
            "120 USD per night elsewhere. Alcohol is never reimbursable.",
        ],
    ),
    (
        "3",
        "Information Security and Data Protection",
        [
            "All laptops must use full-disk encryption and a screen lock that engages "
            "after 5 minutes of inactivity.",
            "Customer personal data must never be copied to removable media. Access to "
            "production databases requires a named ticket approved by the data owner.",
            "Security incidents must be reported to security@acme.example within 1 "
            "hour of discovery; the on-call engineer acknowledges within 15 minutes.",
        ],
    ),
    (
        "4",
        "Leave and Working Hours",
        [
            "Full-time employees receive 24 days of paid annual leave each calendar "
            "year, accruing 2 days per completed month of service.",
            "Core collaboration hours are 10:00 to 16:00 local time. Outside those "
            "hours, work is asynchronous and no response is expected.",
            "Sick leave is uncapped but requires a medical certificate for absences "
            "longer than 3 consecutive working days.",
        ],
    ),
    (
        "5",
        "Remote Work and Equipment",
        [
            "Employees may work remotely up to 3 days per week with manager approval. "
            "Fully remote arrangements require a director-level exception.",
            "The company provides a 1200 USD home-office stipend, refreshed every 3 "
            "years. Purchases above 400 USD need prior approval.",
            "Remote workers must attend at least one in-office week per quarter for "
            "team planning.",
        ],
    ),
    (
        "6",
        "Procurement and Vendor Management",
        [
            "Any vendor handling customer data must complete a security questionnaire "
            "and sign a data processing agreement before onboarding.",
            "Purchase orders above 25000 USD require three competitive quotes and "
            "finance committee approval.",
        ],
    ),
]


def build() -> Path:
    """Render the handbook PDF with a TOC page and one chapter per page.

    Returns:
        The path of the written PDF.
    """
    OUT.parent.mkdir(parents=True, exist_ok=True)
    doc = fitz.open()

    # Page 1: title page + table of contents.
    page = doc.new_page()
    page.insert_text((72, 90), TITLE, fontsize=24, fontname="hebo")
    page.insert_text((72, 120), SUBJECT, fontsize=13, fontname="helv")
    page.insert_text((72, 165), "Table of Contents", fontsize=15, fontname="hebo")
    toc_lines = [
        ("Introduction and Company Overview", 2),
        ("Expense Reimbursement Policy", 3),
        ("Information Security and Data Protection", 4),
        ("Leave and Working Hours", 5),
        ("Remote Work and Equipment", 6),
        ("Procurement and Vendor Management", 7),
    ]
    y = 195
    for index, (name, page_no) in enumerate(toc_lines, start=1):
        page.insert_text((80, y), f"{index}.  {name}", fontsize=11, fontname="helv")
        page.insert_text((470, y), str(page_no), fontsize=11, fontname="helv")
        y += 22

    # One page per chapter.
    for chapter_no, chapter_title, paragraphs in CHAPTERS:
        page = doc.new_page()
        page.insert_text(
            (72, 90), f"{chapter_no}. {chapter_title}", fontsize=17, fontname="hebo"
        )
        y = 130
        for paragraph in paragraphs:
            rect = fitz.Rect(72, y, 523, y + 150)
            page.insert_textbox(rect, paragraph, fontsize=11, fontname="helv", lineheight=1.5)
            y += 96

    # Bookmark outline so the structure is machine-verifiable too.
    doc.set_toc(
        [[1, "Table of Contents", 1]]
        + [
            [1, f"{number}. {title}", index]
            for index, (number, title, _) in enumerate(CHAPTERS, start=2)
        ]
    )
    doc.set_metadata({"title": TITLE, "author": "Acme Robotics", "subject": SUBJECT})
    doc.save(OUT, garbage=4, deflate=True)
    doc.close()
    return OUT


if __name__ == "__main__":
    path = build()
    print(f"wrote {path} ({path.stat().st_size} bytes)")
