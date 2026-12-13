"""RAG: document formats, uploads, chunking, hybrid search and its fallbacks.
All offline: hash embeddings and the in-memory vector store."""
import pathlib
import shutil
from types import SimpleNamespace

import pytest

from pushkal_agent import docs_source, rag
from pushkal_agent.config import Settings
from pushkal_agent.docs_source import (
    UploadError,
    extract_text,
    load_docs,
    safe_name,
    save_upload,
    validate_upload,
)
from pushkal_agent.tools import search_docs
from pushkal_agent.user_context import DEMO_USERS

ROOT = pathlib.Path(__file__).parents[1]
SAMPLES = ROOT / "data" / "samples"


@pytest.fixture
def kb(tmp_path, monkeypatch):
    """A private copy of the knowledge base, so uploads don't touch data/."""
    folder = tmp_path / "docs"
    shutil.copytree(ROOT / "data" / "docs", folder)
    monkeypatch.setenv("DOCS_DIR", str(folder))
    cfg = Settings(docs_dir=folder)
    monkeypatch.setattr(rag, "settings", lambda: cfg)
    monkeypatch.setattr(rag, "_index", None)
    return cfg


def ask(cfg, query, user="pushkal"):
    return " ".join(c.text for c in rag.search(query, DEMO_USERS[user].role, cfg))


# ---------------------------------------------------------------- formats
def test_pdf_and_docx_become_headed_text():
    pdf = extract_text("it-onboarding-guide.pdf",
                       (SAMPLES / "it-onboarding-guide.pdf").read_bytes())
    assert pdf.startswith("# PV Labs IT Onboarding Guide") and "## Page 1" in pdf
    assert "authenticator app" in pdf
    docx = extract_text("customer-escalation-sop.docx",
                        (SAMPLES / "customer-escalation-sop.docx").read_bytes())
    assert docx.startswith("# Customer Escalation SOP")
    assert "## Severity levels" in docx and "15 minutes" in docx


def test_the_handbook_includes_the_pdf():
    names = [n for n, _ in load_docs(Settings())]
    assert "travel-policy.pdf" in names and "leave-policy.md" in names


def test_long_sections_are_split_with_overlap():
    text = "## Big\n" + "\n".join(f"line {i} " + "x" * 80 for i in range(60))
    chunks = rag.chunk_docs([("big.md", text)], "hash-256")
    assert len(chunks) > 1
    assert all(len(c.text) <= rag.MAX_CHUNK for c in chunks)
    assert chunks[0].text[-50:].split()[-1] in chunks[1].text   # overlap


# ---------------------------------------------------------------- search
def test_answers_come_from_a_pdf(kb):
    assert "$75 per day" in ask(kb, "What is the per diem when travelling?")


def test_search_docs_tool_cites_the_document(kb):
    run = SimpleNamespace(context=DEMO_USERS["pushkal"])
    out = search_docs.func("travel per diem", run)
    assert "[travel-policy.pdf ·" in out


def test_hr_only_documents_stay_hidden_from_employees(kb):
    assert "$95k" not in ask(kb, "salary bands", "pushkal")
    assert "$95k" in ask(kb, "salary bands", "alex")


def test_falls_back_to_keywords_when_embeddings_fail(kb, monkeypatch):
    class Down:
        name = "down"

        def embed(self, texts):
            raise ConnectionError("embedding API unreachable")
    index = rag.Index(rag.MemoryStore(), Down())
    monkeypatch.setattr(rag, "get_index", lambda cfg=None: index)
    assert "24 days" in ask(kb, "annual leave days")


def test_changed_documents_are_re_embedded(kb):
    rag.search("leave", "employee", kb)
    index = rag.get_index(kb)
    before = set(index.store.ids())
    leave = kb.docs_dir / "leave-policy.md"
    leave.write_text(leave.read_text().replace("24 days", "26 days"))
    assert "26 days" in ask(kb, "annual leave days")
    after = set(index.store.ids())
    assert after != before and len(after) == len(before)   # old chunk removed


# ---------------------------------------------------------------- uploads
def test_uploaded_pdf_is_searchable(kb):
    data = (SAMPLES / "it-onboarding-guide.pdf").read_bytes()
    name = save_upload("IT Onboarding Guide.pdf", data, cfg=kb)
    assert name == "IT-Onboarding-Guide.pdf"
    assert "authenticator app" in ask(kb, "how do I set up multi-factor authentication")


def test_hr_upload_is_hidden_from_employees(kb):
    data = (SAMPLES / "hr-bonus-policy.pdf").read_bytes()
    save_upload("hr-bonus-policy.pdf", data, hr_only=True, cfg=kb)
    assert (kb.docs_dir / "uploads" / "hr" / "hr-bonus-policy.pdf").exists()
    assert "8%" not in ask(kb, "annual bonus pool", "pushkal")
    assert "8%" in ask(kb, "annual bonus pool", "alex")


@pytest.mark.parametrize(("name", "data", "error"), [
    ("virus.exe", b"MZ...", "supported"),
    ("fake.pdf", b"<html>not a pdf</html>", "not a valid PDF"),
    ("fake.docx", b"plain text", "not a valid Word"),
    ("empty.txt", b"   ", "No text found"),
])
def test_bad_uploads_are_rejected(name, data, error):
    with pytest.raises(UploadError, match=error):
        validate_upload(name, data, Settings())


def test_oversized_upload_is_rejected():
    with pytest.raises(UploadError, match="larger than 1 MB"):
        validate_upload("big.txt", b"a" * (1024 * 1024 + 1), Settings(max_upload_mb=1))


def test_file_names_cannot_escape_the_upload_folder():
    assert safe_name("../../etc/passwd") == "passwd"
    assert safe_name("..\\..\\boot.ini") == "boot.ini"
    assert safe_name("my report (final).pdf") == "my-report-final-.pdf"


def test_uploads_go_to_s3_when_configured():
    class Stub:
        def put_object(self, **kw):
            self.kw = kw
    stub = Stub()
    cfg = Settings(docs_s3_uri="s3://kb/docs")
    data = (SAMPLES / "it-onboarding-guide.pdf").read_bytes()
    save_upload("guide.pdf", data, hr_only=True, cfg=cfg, client=stub)
    assert stub.kw["Bucket"] == "kb" and stub.kw["Key"] == "docs/uploads/hr/guide.pdf"
    assert stub.kw["ContentType"] == "application/pdf"
    docs_source.clear_cache()


def test_repeated_questions_reuse_the_query_embedding(kb, monkeypatch):
    calls = []

    class Counting(rag.HashEmbedder):
        def embed(self, texts):
            calls.append(len(texts))
            return super().embed(texts)
    index = rag.Index(rag.MemoryStore(), Counting())
    monkeypatch.setattr(rag, "get_index", lambda cfg=None: index)
    ask(kb, "annual leave days")
    after_first = len(calls)
    ask(kb, "Annual  leave days")                       # same question
    assert len(calls) == after_first                    # no new embedding call


def test_a_failing_embeddings_api_is_paused_not_hammered(kb):
    calls = []

    class Down(rag.HashEmbedder):
        def embed(self, texts):
            calls.append(len(texts))
            raise RuntimeError("429 Too Many Requests")
    index = rag.Index(rag.MemoryStore(), Down())
    index.sync(load_docs(kb))
    first = len(calls)
    assert first == 1                                    # tried once, then paused
    for _ in range(3):
        index.sync(load_docs(kb))
        assert index.search("annual leave days", "employee")   # keywords still answer
    assert len(calls) == first                           # no calls while paused
    index._paused_until = 0                              # pause over
    index.sync(load_docs(kb))
    assert len(calls) == first + 1                       # tried again
