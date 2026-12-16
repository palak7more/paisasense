"""Talk to PaisaSense: questions about your own money, by typing or by voice."""

from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse
from sqlmodel import Session, delete, select

from app.auth import current_user
from app.clock import today_ist
from app.csrf import verify_csrf
from app.database import get_session
from app.models import ChatMessage, User
from app.rate_limit import assistant_limiter
from app.routes.categories import user_categories
from app.services import ai, assistant, ledger
from app.services.money import MAX_PAISE, format_inr, paise_to_input
from app.templating import render

router = APIRouter()

MAX_QUESTION = 500
SHOWN_MESSAGES = 30

SUGGESTIONS = {
    "en": ["What is my balance?", "How much can I spend today?", "Where am I spending the most?",
           "Which bills are due?", "Compare with last month", "Spent 250 on Swiggy"],
    "hi": ["मेरा बैलेंस कितना है?", "आज मैं कितना खर्च कर सकता हूँ?", "मैं सबसे ज़्यादा कहाँ खर्च कर रहा हूँ?",
           "कौन से बिल बाकी हैं?", "पिछले महीने से तुलना", "स्विगी पर 250 खर्च किए"],
    "mr": ["माझी शिल्लक किती आहे?", "आज मी किती खर्च करू शकतो?", "मी सर्वात जास्त कुठे खर्च करतो?",
           "कोणती बिले बाकी आहेत?", "मागील महिन्याशी तुलना", "स्विगीवर 250 खर्च केले"],
}
SPEECH_LANG = {"en": "en-IN", "hi": "hi-IN", "mr": "mr-IN"}


def history(session: Session, user: User, limit: int) -> list[ChatMessage]:
    rows = session.exec(select(ChatMessage).where(ChatMessage.user_id == user.id)
                        .order_by(ChatMessage.id.desc()).limit(limit)).all()
    return list(reversed(rows))


@router.get("/assistant")
def assistant_page(request: Request, amount: str = "", payee: str = "", category: str = "",
                   user: User = Depends(current_user), session: Session = Depends(get_session)):
    settings = ledger.get_settings(session, user)
    lang = settings.language if settings.language in SUGGESTIONS else "en"
    confirm = None
    if amount.isdigit() and 0 < int(amount) <= MAX_PAISE:
        confirm = {"amount_paise": int(amount), "amount": format_inr(int(amount)), "amount_input": paise_to_input(int(amount)),
                   "payee": payee[:100], "category": category[:40],
                   "edit_link": "/spends/new?" + urlencode({"amount": paise_to_input(int(amount)), "payee": payee[:100],
                                                            "category": category[:40]})}
    return render(request, "assistant.html", user=user, messages=history(session, user, SHOWN_MESSAGES),
                  suggestions=SUGGESTIONS[lang], speech_lang=SPEECH_LANG[lang], confirm=confirm,
                  ai_on=ai.ai_allowed(settings), today=today_ist().isoformat(),
                  category_ids={c.name: c.id for c in user_categories(session, user)})


@router.post("/assistant", dependencies=[Depends(verify_csrf)])
def ask(question: str = Form(""), user: User = Depends(current_user), session: Session = Depends(get_session)):
    question = " ".join(question.split())[:MAX_QUESTION]
    if not question:
        return RedirectResponse("/assistant", status_code=303)
    settings = ledger.get_settings(session, user)
    today = today_ist()

    if not assistant_limiter.allow(f"user:{user.id}"):
        reply, extra = "You are asking very quickly. Please wait a minute and try again.", {}
    elif assistant.find_intent(question) == "spend_command":
        command = assistant.parse_spend_command(question)
        lang = assistant.detect_language(question, settings.language)
        if command is None:
            reply, extra = assistant.T[lang]["spend_unclear"], {}
        else:
            # Nothing is saved here: the user checks the spend and taps Save.
            reply = assistant.T[lang]["spend_confirm"].format(amount=format_inr(command.amount_paise), payee=command.payee)
            extra = {"amount": command.amount_paise, "payee": command.payee, "category": command.category or ""}
    else:
        snap = assistant.snapshot(session, user, today)
        reply, extra = None, {}
        if ai.ai_allowed(settings):
            past = [(m.role, m.text) for m in history(session, user, 6)]
            while past and past[0][0] != "user":       # Claude's history must start with the user
                past.pop(0)
            reply = ai.answer(question, assistant.to_facts(snap), past, settings.language)
        if not reply:
            reply = assistant.local_answer(question, snap, settings.language)

    session.add(ChatMessage(user_id=user.id, role="user", text=question))
    session.add(ChatMessage(user_id=user.id, role="assistant", text=reply[:4000]))
    session.commit()
    return RedirectResponse("/assistant" + ("?" + urlencode(extra) if extra else "") + "#latest", status_code=303)


@router.post("/assistant/clear", dependencies=[Depends(verify_csrf)])
def clear(user: User = Depends(current_user), session: Session = Depends(get_session)):
    session.exec(delete(ChatMessage).where(ChatMessage.user_id == user.id))
    session.commit()
    return RedirectResponse("/assistant", status_code=303)
