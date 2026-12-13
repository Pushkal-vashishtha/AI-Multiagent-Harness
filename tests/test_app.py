"""Drive the Streamlit screen headlessly (fake model)."""
import pathlib

from streamlit.testing.v1 import AppTest

APP = str(pathlib.Path(__file__).parents[1] / "app.py")


def start() -> AppTest:
    return AppTest.from_file(APP, default_timeout=60).run()


def answers(at) -> str:
    return " ".join(md.value for m in at.chat_message for md in m.markdown)


def test_chat_replies():
    at = start()
    at.chat_input[0].set_value("hello").run()
    assert not at.exception and "hello" in answers(at)


def test_agent_answers_from_docs_and_shows_steps():
    at = start()
    at.chat_input[0].set_value("How many days of annual leave?").run()
    assert not at.exception and "24 days" in answers(at)
    assert any("ask_docs_agent" in c.value for c in at.caption)  # steps shown


def test_memory_crosses_chats_in_the_app():
    at = start()
    at.chat_input[0].set_value("I work on the Platform team").run()
    next(b for b in at.sidebar.button if "New chat" in b.label).click().run()
    at.chat_input[0].set_value("Which team am I on?").run()
    assert not at.exception and "Platform team" in answers(at)


def test_approve_and_edit_flow():
    at = start()
    at.chat_input[0].set_value("send an email to hr@pvlabs.example").run()
    labels = [b.label for b in at.button]
    assert "✅ Approve" in labels and "✏️ Send edited" in labels
    next(b for b in at.button if b.label == "✅ Approve").click().run()
    assert not at.exception and "Email sent" in answers(at)


def test_a_paused_approval_survives_a_page_refresh():
    at = start()
    at.chat_input[0].set_value("send an email to hr@pvlabs.example").run()
    fresh = start()                          # a new page, same chat
    fresh.session_state["thread"] = at.session_state["thread"]
    fresh.session_state["user"] = "pushkal"
    fresh.run()
    at = fresh
    assert any(b.label == "✅ Approve" for b in at.button)


def test_starter_question_sends_a_message():
    at = start()
    starter = next(b for b in at.button
                   if b.label == "How many days of annual leave do I get?")
    starter.click().run()
    assert not at.exception and "24 days" in answers(at)


def test_knowledge_base_panel_shows_the_index():
    at = start()
    assert not at.exception
    assert any("documents ·" in c.value and "chunks" in c.value for c in at.sidebar.caption)


def test_with_google_configured_nobody_gets_in_without_signing_in():
    at = AppTest.from_file(APP, default_timeout=60)
    at.secrets["auth"] = {"redirect_uri": "https://x/oauth2callback",
                          "cookie_secret": "s", "google": {"client_id": "id"}}
    at.run()
    assert not at.exception
    assert any(b.label == "🔐 Sign in with Google" for b in at.button)
    assert not at.chat_input                      # no chat until signed in
    assert not at.sidebar.selectbox               # no demo user picker
