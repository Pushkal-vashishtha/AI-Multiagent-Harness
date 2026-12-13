"""Look and feel for the Streamlit app: CSS and small HTML snippets.

Kept apart from app.py so the screen logic stays readable. Every value that
comes from data is escaped before it goes into HTML.
"""
from __future__ import annotations

from html import escape

BRAND = "Pushkal AI Assistant"
TAGLINE = "Your multi-agent workplace copilot: HR, IT helpdesk and customer support"

CSS = """
<style>
#MainMenu, footer {visibility: hidden;}
.block-container {padding-top: 2rem; max-width: 920px;}

/* hero header */
.pa-hero {
  padding: 1.4rem 1.6rem; border-radius: 18px; margin-bottom: 1.2rem;
  background: radial-gradient(1200px 200px at 0% 0%, rgba(139,92,246,.35), transparent),
              linear-gradient(135deg, #1E1B4B 0%, #312E81 50%, #4C1D95 100%);
  border: 1px solid rgba(139,92,246,.35);
  box-shadow: 0 10px 30px rgba(76,29,149,.25);
}
.pa-hero h1 {
  margin: 0; font-size: 1.9rem; font-weight: 800; letter-spacing: -.02em;
  background: linear-gradient(90deg, #E0E7FF, #C4B5FD 60%, #F0ABFC);
  -webkit-background-clip: text; background-clip: text; color: transparent;
}
.pa-hero p {margin: .35rem 0 .8rem; color: #C7D2FE; font-size: .95rem;}
.pa-chip {
  display: inline-block; padding: .18rem .65rem; margin-right: .4rem;
  border-radius: 999px; font-size: .78rem; font-weight: 600;
  background: rgba(255,255,255,.08); border: 1px solid rgba(255,255,255,.14);
  color: #E0E7FF;
}
.pa-chip.ok {background: rgba(16,185,129,.15); border-color: rgba(16,185,129,.4); color: #A7F3D0;}

/* chat bubbles */
[data-testid="stChatMessage"] {
  border-radius: 16px; padding: .8rem 1rem; margin-bottom: .6rem;
  background: #131A2E; border: 1px solid #1F2847;
}
[data-testid="stChatMessage"]:has([data-testid="stChatMessageAvatarUser"]) {
  background: linear-gradient(135deg, rgba(99,102,241,.18), rgba(139,92,246,.12));
  border-color: rgba(139,92,246,.35);
}
[data-testid="stChatInput"] textarea {font-size: 1rem;}

/* welcome cards */
.pa-card-title {font-weight: 700; color: #E0E7FF; margin: .2rem 0 .3rem;}
.pa-card-sub {color: #94A3B8; font-size: .82rem; margin-bottom: .4rem;}

/* sidebar */
[data-testid="stSidebar"] {border-right: 1px solid #1F2847;}
.pa-brand {display: flex; align-items: center; gap: .6rem; margin-bottom: .6rem;}
.pa-logo {
  width: 38px; height: 38px; border-radius: 11px; display: grid; place-items: center;
  font-weight: 800; color: white; background: linear-gradient(135deg, #6366F1, #A855F7);
  box-shadow: 0 4px 14px rgba(139,92,246,.45);
}
.pa-brand b {font-size: 1.02rem; color: #E6E9F2;}
.pa-brand span {display: block; font-size: .72rem; color: #94A3B8;}
.stButton > button {border-radius: 10px;}
</style>
"""

# (area, icon, one-line description, example questions)
STARTERS = [
    ("HR & policy", "🧑‍💼", "Leave, expenses, security rules",
     ["How many days of annual leave do I get?",
      "What is the expense limit for meals?"]),
    ("IT helpdesk", "🛠️", "VPN, passwords, laptops, tickets",
     ["My VPN is not connecting, what should I do?",
      "How do I reset my password?"]),
    ("Customer support", "🎧", "Refunds, escalation, response times",
     ["What is our refund policy?",
      "When should I hand a customer to a human?"]),
]


def hero(name: str, role: str, model: str, traced: bool) -> str:
    chips = [f'<span class="pa-chip">👤 {escape(name)} · {escape(role)}</span>',
             f'<span class="pa-chip">🧠 {escape(model)}</span>',
             '<span class="pa-chip ok">🛡️ Guardrails on</span>']
    if traced:
        chips.append('<span class="pa-chip ok">📈 Traced</span>')
    return (f'<div class="pa-hero"><h1>{escape(BRAND)}</h1>'
            f'<p>{escape(TAGLINE)}</p>{"".join(chips)}</div>')


def brand() -> str:
    return ('<div class="pa-brand"><div class="pa-logo">PA</div>'
            f'<div><b>{escape(BRAND)}</b><span>PV Labs workspace</span></div></div>')


def card(title: str, icon: str, sub: str) -> str:
    return (f'<div class="pa-card-title">{icon} {escape(title)}</div>'
            f'<div class="pa-card-sub">{escape(sub)}</div>')
