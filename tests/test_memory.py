"""Memory: per-chat history, facts across chats, per user, durable."""
from pushkal_agent.agent import build_agent
from pushkal_agent.memory import facts
from pushkal_agent.persistence import open_state
from pushkal_agent.run import final_answer, thread
from pushkal_agent.user_context import DEMO_USERS

PUSHKAL, ALEX = DEMO_USERS["pushkal"], DEMO_USERS["alex"]


def say(agent, text, chat, user=PUSHKAL):
    return final_answer(agent, {"messages": [("user", text)]}, context=user,
                        config=thread(chat))


def test_a_fact_stated_in_one_chat_is_known_in_a_new_chat():
    agent = build_agent()
    say(agent, "I work on the Platform team and I prefer short answers", "A")
    answer = say(agent, "Which team am I on?", "B")          # a new chat
    assert "Platform team" in answer


def test_memory_is_per_user():
    agent = build_agent()
    say(agent, "I work on the Platform team", "A")
    assert facts(agent.store, "pushkal") and not facts(agent.store, "alex")
    assert "remember" not in say(agent, "Which team am I on?", "C", ALEX)


def test_questions_are_not_saved_as_facts():
    agent = build_agent()
    say(agent, "How many days of annual leave do I get?", "A")
    assert not facts(agent.store, "pushkal")


def test_chat_history_is_per_thread():
    agent = build_agent()
    say(agent, "hello", "A")
    say(agent, "again", "A")
    say(agent, "hello", "B")
    msgs = lambda t: agent.get_state(thread(t)).values["messages"]  # noqa: E731
    assert len(msgs("A")) == 4 and len(msgs("B")) == 2


def test_user_can_forget():
    agent = build_agent()
    say(agent, "I work on the Platform team", "A")
    say(agent, "forget Platform", "A")
    assert not facts(agent.store, "pushkal")


def test_chats_and_memories_survive_a_restart():
    first = open_state()
    agent = build_agent(checkpointer=first.checkpointer, store=first.store)
    say(agent, "I work on the Platform team", "A")
    again = open_state()                                     # "restart"
    agent = build_agent(checkpointer=again.checkpointer, store=again.store)
    assert agent.get_state(thread("A")).values["messages"]
    assert "Platform" in say(agent, "Which team am I on?", "B")


def test_card_numbers_never_reach_memory():
    agent = build_agent()
    say(agent, "My card is 4111 1111 1111 1111", "A")
    assert all("4111" not in f["fact"] for f in facts(agent.store, "pushkal"))


def test_questions_with_i_do_not_trigger_memory_extraction():
    agent = build_agent()
    say(agent, "When do I have to enrol MFA?", "q1")
    assert not facts(agent.store, "pushkal")
