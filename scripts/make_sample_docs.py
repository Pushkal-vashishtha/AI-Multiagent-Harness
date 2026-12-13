"""Generate the sample PDF/DOCX documents used by the RAG demo and tests.

    uv run --with fpdf2 python scripts/make_sample_docs.py

data/docs/travel-policy.pdf      indexed at startup (part of the handbook)
data/samples/*.pdf, *.docx       for trying the upload button in the UI
"""
from __future__ import annotations

import pathlib

from docx import Document
from fpdf import FPDF

ROOT = pathlib.Path(__file__).parents[1]

TRAVEL = ("PV Labs Travel Policy", [
    ("Booking travel", "Book all flights and hotels through the company travel "
     "portal at least 14 days before departure. Economy class is standard for "
     "flights under 6 hours; premium economy is allowed for longer flights."),
    ("Per diem", "Employees travelling for work receive a per diem of $75 per "
     "day for meals and local transport. Receipts are not needed for the per diem."),
    ("Approvals", "International trips need approval from your manager and the "
     "finance team before booking. Domestic trips need manager approval only."),
])

ONBOARDING = ("PV Labs IT Onboarding Guide", [
    ("Your first day", "Collect your laptop from the IT desk on level 2. Sign in "
     "with your temporary password and change it within 24 hours."),
    ("Multi-factor authentication", "Install the authenticator app and enrol "
     "your phone before 5 pm on day one. Without MFA, VPN access is blocked."),
    ("Software requests", "Request extra software through the self-service "
     "portal. Approved requests are installed within 2 working days."),
])

BONUS = ("PV Labs Bonus Policy (HR only)", [
    ("Annual bonus pool", "The annual bonus pool is 8% of eligible salary. "
     "Payouts happen every March after performance reviews."),
    ("Eligibility", "Employees who joined before 1 October are eligible for a "
     "full bonus; later joiners receive a pro-rated amount."),
])

ESCALATION = ("Customer Escalation SOP", [
    ("Severity levels", "Severity 1 means a full outage for a paying customer "
     "and must be acknowledged within 15 minutes, 24/7."),
    ("Who to call", "Severity 1 and 2 escalations go to the on-call support "
     "lead, then to the engineering manager after 1 hour."),
    ("Closing the loop", "Send the customer a written incident summary within "
     "3 business days of resolution."),
])


def pdf(path: pathlib.Path, title: str, sections) -> None:
    doc = FPDF()
    doc.set_title(title)
    doc.set_author("PV Labs (sample data)")
    doc.add_page()
    doc.set_font("Helvetica", "B", 18)
    doc.multi_cell(0, 10, title, new_x="LMARGIN", new_y="NEXT")
    for heading, body in sections:
        doc.ln(4)
        doc.set_font("Helvetica", "B", 13)
        doc.multi_cell(0, 8, heading, new_x="LMARGIN", new_y="NEXT")
        doc.set_font("Helvetica", "", 11)
        doc.multi_cell(0, 6, body, new_x="LMARGIN", new_y="NEXT")
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.output(str(path))


def docx(path: pathlib.Path, title: str, sections) -> None:
    doc = Document()
    doc.core_properties.author = "PV Labs (sample data)"
    doc.add_heading(title, level=1)
    for heading, body in sections:
        doc.add_heading(heading, level=2)
        doc.add_paragraph(body)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))


if __name__ == "__main__":
    pdf(ROOT / "data" / "docs" / "travel-policy.pdf", *TRAVEL)
    pdf(ROOT / "data" / "samples" / "it-onboarding-guide.pdf", *ONBOARDING)
    pdf(ROOT / "data" / "samples" / "hr-bonus-policy.pdf", *BONUS)
    docx(ROOT / "data" / "samples" / "customer-escalation-sop.docx", *ESCALATION)
    print("sample documents written")
