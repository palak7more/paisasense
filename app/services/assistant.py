"""Talk to PaisaSense: answers money questions from the user's own records.

How an answer is made:
  1. snapshot() gathers the facts once, with every amount worked out by normal code.
  2. If the user turned on Claude (and the server has a key), Claude writes the
     answer from those facts only (see services/ai.py).
  3. Otherwise, or if Claude fails, the built-in rules below answer: they spot what
     the question is about (in English, Hinglish, Hindi or Marathi) and fill in a
     sentence with the real figures.

Nothing is ever made up: a question the facts cannot answer gets "I don't have that".

parse_spend_command() turns "Spent 250 on Swiggy" / "Swiggy pe 250 kharch" /
"राजू को 60 दिए" into a spend for the user to check and save.
"""

import re
from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlmodel import Session, select

from app.models import Budget, Category, FamilyGoal, FamilyGoalContribution, Goal, User
from app.services import insights, ledger
from app.services.goals import goal_plan
from app.services.money import MAX_PAISE, format_inr
from app.services.months import month_start, next_month_start, previous_month_start
from app.services.sms_parser import categorise

DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")


# ====================================================================== the facts

@dataclass
class Snapshot:
    today: date
    balance_paise: int
    balance_known: bool
    month_income_paise: int
    month_spent_paise: int
    by_category: dict[str, int]
    last_month_by_category: dict[str, int]     # same days last month
    last_month_spent_paise: int
    top_payees: list[tuple[str, int]]
    sts: object
    budgets: list[tuple[str, int, int]]         # (category, limit, spent)
    upcoming: list                              # ledger.DuePayment, next 30 days
    goals: list[tuple[str, int, int, object]]   # (name, saved, target, plan)
    forecast: object
    health: object
    family: dict = field(default_factory=dict)


def snapshot(session: Session, user: User, today: date) -> Snapshot:
    names = insights.category_names(session, user)
    month_end = next_month_start(today) - timedelta(days=1)
    this = ledger.spends_between(session, user.id, month_start(today), today)
    last_start = previous_month_start(today)
    last_end = min(month_start(today) - timedelta(days=1), last_start.replace(day=min(today.day, 28)))
    last = ledger.spends_between(session, user.id, last_start, last_end)

    payees: dict[str, list] = {}
    for s in this:
        key = s.payee.strip().lower()
        payees.setdefault(key, [s.payee.strip(), 0])[1] += s.amount_paise
    top = sorted(((p, v) for p, v in payees.values()), key=lambda kv: -kv[1])[:5]

    by_cat = insights.by_category(this, names)
    budgets = [(names.get(b.category_id, "?"), b.limit_paise, by_cat.get(names.get(b.category_id, "?"), 0))
               for b in session.exec(select(Budget).where(Budget.user_id == user.id)).all()]
    goals = [(g.name, g.saved_paise, g.target_paise, goal_plan(g.target_paise, g.saved_paise, g.target_date, today, g.start_date))
             for g in session.exec(select(Goal).where(Goal.user_id == user.id)).all()]

    family = {}
    family_id = ledger.family_id_of(session, user)
    if family_id:
        from app.routes.family import family_spends_between   # only Family-marked spends, never personal ones
        from app.models import FamilyMember
        ids = [m.user_id for m in session.exec(select(FamilyMember).where(FamilyMember.family_id == family_id)).all()]
        fam = family_spends_between(session, ids, month_start(today), today)
        cat_ids = {s.category_id for s in fam if s.category_id}
        cat_names = {c.id: c.name for c in session.exec(select(Category).where(Category.id.in_(cat_ids))).all()} if cat_ids else {}
        fam_goals = []
        for g in session.exec(select(FamilyGoal).where(FamilyGoal.family_id == family_id)).all():
            saved = sum(c.amount_paise for c in session.exec(select(FamilyGoalContribution).where(
                FamilyGoalContribution.goal_id == g.id)).all())
            fam_goals.append((g.name, saved, g.target_paise))
        family = {
            "spent_paise": ledger.total(fam),
            "by_category": insights.by_category(fam, cat_names),
            "my_unpaid_bills": [(d.name, d.due, d.amount_paise) for d in ledger.unpaid_family_shares(session, user)],
            "i_owe_paise": sum(s.share_paise for s, _ in ledger.owed_by_me(session, user)),
            "owed_to_me_paise": sum(s.share_paise for s, _ in ledger.owed_to_me(session, user)),
            "goals": fam_goals,
        }

    balance = ledger.balances(session, user)
    return Snapshot(
        today=today, balance_paise=balance.total_paise, balance_known=balance.known,
        month_income_paise=ledger.total(ledger.incomes_between(session, user.id, month_start(today), month_end)),
        month_spent_paise=ledger.total(this), by_category=by_cat,
        last_month_by_category=insights.by_category(last, names), last_month_spent_paise=ledger.total(last),
        top_payees=top, sts=ledger.current_safe_to_spend(session, user, today), budgets=budgets,
        upcoming=ledger.due_until(session, user, today + timedelta(days=30)), goals=goals,
        forecast=insights.forecast(session, user, today), health=insights.health(session, user, today), family=family,
    )


def to_facts(s: Snapshot) -> dict:
    """The snapshot as plain, already-formatted facts for Claude. No emails, ids or account numbers."""
    inr = format_inr
    sts = s.sts
    facts = {
        "today": s.today.strftime("%A %d %B %Y"),
        "available_balance": inr(s.balance_paise) if s.balance_known
        else "Unknown: no income or accounts recorded yet, only spends",
        "this_month": {"income": inr(s.month_income_paise), "spent": inr(s.month_spent_paise),
                       "spent_by_category": {k: inr(v) for k, v in sorted(s.by_category.items(), key=lambda kv: -kv[1])},
                       "top_payees": {p: inr(v) for p, v in s.top_payees}},
        "last_month_same_days": {"spent": inr(s.last_month_spent_paise),
                                 "spent_by_category": {k: inr(v) for k, v in s.last_month_by_category.items()}},
        "budget_limits": [{"category": c, "limit": inr(l), "spent": inr(sp), "over": sp > l} for c, l, sp in s.budgets],
        "upcoming_payments_next_30_days": [{"name": d.name, "due": d.due.strftime("%d %b"), "amount": inr(d.amount_paise),
                                            "overdue": d.due < s.today} for d in s.upcoming[:15]],
        "savings_goals": [{"name": n, "saved": inr(sv), "target": inr(t), "percent": p.percent, "state": p.state,
                           "save_per_day_to_reach": inr(p.per_day_paise) if p.per_day_paise else None} for n, sv, t, p in s.goals],
        "forecast_ESTIMATE_not_actual": {"predicted_month_spending": inr(s.forecast.predicted_total_paise),
                                         "possible_shortfall": inr(s.forecast.shortfall_paise),
                                         "rough": s.forecast.rough},
        "financial_health": {"score_out_of_100": s.health.score,
                             "savings_rate_percent_last_3_months": s.health.savings_rate,
                             "emergency_fund_target": inr(s.health.emergency_target_paise)},
    }
    if sts.status == "no_plan":
        facts["safe_to_spend"] = "Not set up: no monthly budget and no income recorded this period."
    else:
        facts["safe_to_spend"] = {"per_day": inr(sts.daily_paise), "left_today": inr(sts.left_today_paise),
                                  "remaining_this_period": inr(sts.remaining_paise), "days_left": sts.days_left,
                                  "status": sts.status, "plan": inr(sts.plan_paise), "plan_from": sts.plan_source,
                                  "bills_set_aside": inr(sts.commitments_paise),
                                  "savings_set_aside": inr(sts.savings_reserve_paise),
                                  "period": f"{sts.period_start:%d %b} to {sts.period_end:%d %b}"}
    if s.family:
        f = s.family
        facts["family_shared_only"] = {
            "family_spending_this_month": inr(f["spent_paise"]),
            "family_by_category": {k: inr(v) for k, v in f["by_category"].items()},
            "my_unpaid_family_bill_shares": [{"name": n, "due": d.strftime("%d %b"), "amount": inr(a)} for n, d, a in f["my_unpaid_bills"]],
            "i_owe_family_members": inr(f["i_owe_paise"]), "family_members_owe_me": inr(f["owed_to_me_paise"]),
            "family_goals": [{"name": n, "saved": inr(sv), "target": inr(t)} for n, sv, t in f["goals"]],
        }
    return facts


# ====================================================================== built-in answers

INTENTS = [
    # (intent, words; checked in order, first match wins)
    ("spend_command", r"^(spent|paid|pay|add (an )?expense|record)\b|\b(kharch(a|e)? (kiye|kiya|kiyе)|diye|diya)\b|खर्च (किए|किया|केले|केला)|दिए|दिया|दिले|दिला"),
    ("family", r"family|ghar|parivar|परिवार|कुटुंब|घर"),
    ("forecast", r"predict|forecast|month end|end of (the )?month|mahine ke (ant|end)|अंदाज|अनुमान|महिन्याच्या शेवटी"),
    ("bills", r"\bbills?\b|\bdue\b|\bemi\b|\brent\b|subscription|बिल|ईएमआई|भाडे|किराया|देय"),
    ("goals", r"goal|saving|\bsave\b|bachat|बचत|लक्ष्य|ध्येय"),
    ("income", r"income|salary|stipend|pocket money|aamdani|kamai|आय|आमदनी|पगार|वेतन|कमाई|उत्पन्न"),
    ("compare", r"last month|previous month|pichle mahine|पिछले महीने|मागील महिन्या|compare|तुलना"),
    ("overspend", r"overspend|too much|zyada|jyada|ज़्यादा|ज्यादा|जास्त|where.*(money|paisa)|kahan|कहाँ|कुठे|most"),
    ("safe", r"safe|daily|per day|today|\baaj\b|\broz\b|आज|रोज|दररोज|किती खर्च करू|कितना खर्च कर"),
    ("balance", r"balance|kitna paisa|kitne paise|बैलेंस|शेष|शिल्लक|पैसे किती|कितने पैसे"),
    ("tips", r"\btips?\b|advice|how (can|do) i save|kaise bacha|कैसे बचा|कसे वाचव|सल्ला|सुझाव"),
    ("spent", r"spent|spend|spending|kharch|खर्च"),
    ("health", r"health|score|emergency|आपातकाल|आरोग्य"),
]

T = {
    "en": {
        "balance": "Your available balance is {balance}. This month you received {income} and spent {spent}.",
        "no_balance": "I can't show a balance yet: you have recorded spends but no income or accounts. Add them on the Income or Accounts page. This month you spent {spent}.",
        "safe": "You can safely spend {daily} a day for the next {days} days. Left for today: {left}. That is after setting aside {bills} for bills and {savings} for savings.",
        "safe_over": "You are {over} over this period's plan after bills and savings, so there is nothing safe to spend right now. Try to hold off on non-essential spending.",
        "no_plan": "I can't work out a safe daily amount yet. Set a monthly budget in Settings or record your income, and I will.",
        "spent": "You have spent {spent} this month. Biggest: {top}.",
        "spent_cat": "You have spent {amount} on {cat} this month (last month by this day: {last}).",
        "nothing_spent": "No spends recorded this month yet.",
        "bills": "Coming up in the next 30 days: {list}.",
        "no_bills": "No bills due in the next 30 days. Add them on the Bills page so I can plan for them.",
        "goals": "Your goals: {list}.",
        "no_goals": "You have no savings goals yet. Add one on the Goals page.",
        "income": "Income recorded this month: {income}.",
        "no_income": "No income recorded this month. Add your salary, stipend or pocket money on the Income page.",
        "compare": "By this day last month you had spent {last}; this month it's {now}. {detail}",
        "compare_up": "{cat} is up the most: {now} vs {last}.",
        "compare_down": "{cat} went down the most: {now} vs {last}.",
        "overspend": "{list}",
        "over_cat": "{cat} is over its limit ({spent} of {limit})",
        "top_cat": "Most of your money this month went to {cat} ({amount}, {pct}% of spending).",
        "forecast": "Estimate: at your usual pace you may spend about {total} this period.{extra} This is a prediction, not a recorded amount.",
        "forecast_short": " That is {short} more than your plan allows.",
        "family": "Family spending this month (shared spends only): {spent}.{extra}",
        "family_owe": " You owe family members {owe}.",
        "family_owed": " Family members owe you {owed}.",
        "family_bills": " Your unpaid family bill shares: {list}.",
        "no_family": "You are not in a family yet. Create or join one on the Family page.",
        "health": "Your financial health score is {score}/100. {detail}",
        "tips_cat": "Your biggest spending is {cat} at {amount}. Cutting it by 10% would save about {save} a month.",
        "tips_general": "Set a monthly budget, keep aside savings at the start of the month, and add your bills so your Safe-to-Spend stays accurate.",
        "spend_confirm": "I understood: {amount} to {payee}. Check it and tap Save.",
        "spend_unclear": "I could not find an amount. Try: \"Spent 250 on Swiggy\".",
        "help": "I can tell you your balance, safe daily spend, spending by category, bills due, goals, income, family spending, and a forecast. You can also say \"Spent 250 on Swiggy\".",
    },
    "hi": {
        "balance": "आपका उपलब्ध बैलेंस {balance} है। इस महीने आपको {income} मिले और आपने {spent} खर्च किए।",
        "no_balance": "अभी बैलेंस नहीं दिखा सकता: आपने खर्च दर्ज किए हैं पर आय या खाते नहीं। Income या Accounts पेज पर जोड़ें। इस महीने आपने {spent} खर्च किए।",
        "safe": "आप अगले {days} दिनों तक रोज़ {daily} सुरक्षित रूप से खर्च कर सकते हैं। आज के लिए बचा: {left}। बिलों के लिए {bills} और बचत के लिए {savings} अलग रखने के बाद।",
        "safe_over": "बिल और बचत के बाद आप इस अवधि की योजना से {over} ऊपर हैं, इसलिए अभी कोई सुरक्षित खर्च नहीं बचा। गैर-ज़रूरी खर्च रोकें।",
        "no_plan": "अभी रोज़ का सुरक्षित खर्च नहीं निकाल सकता। Settings में मासिक बजट डालें या अपनी आय दर्ज करें।",
        "spent": "इस महीने आपने {spent} खर्च किए। सबसे ज़्यादा: {top}।",
        "spent_cat": "इस महीने {cat} पर {amount} खर्च हुए (पिछले महीने इस दिन तक: {last})।",
        "nothing_spent": "इस महीने अभी कोई खर्च दर्ज नहीं है।",
        "bills": "अगले 30 दिनों में: {list}।",
        "no_bills": "अगले 30 दिनों में कोई बिल नहीं। Bills पेज पर बिल जोड़ें।",
        "goals": "आपके लक्ष्य: {list}।",
        "no_goals": "अभी कोई बचत लक्ष्य नहीं है। Goals पेज पर जोड़ें।",
        "income": "इस महीने दर्ज आय: {income}।",
        "no_income": "इस महीने कोई आय दर्ज नहीं। Income पेज पर सैलरी, स्टाइपेंड या पॉकेट मनी जोड़ें।",
        "compare": "पिछले महीने इस दिन तक {last} खर्च हुए थे; इस महीने {now}। {detail}",
        "compare_up": "{cat} सबसे ज़्यादा बढ़ा: {now} बनाम {last}।",
        "compare_down": "{cat} सबसे ज़्यादा घटा: {now} बनाम {last}।",
        "overspend": "{list}",
        "over_cat": "{cat} अपनी सीमा से ऊपर है ({limit} में से {spent})",
        "top_cat": "इस महीने सबसे ज़्यादा पैसा {cat} पर गया ({amount}, खर्च का {pct}%)।",
        "forecast": "अनुमान: आपकी सामान्य रफ़्तार से इस अवधि में लगभग {total} खर्च हो सकते हैं।{extra} यह अनुमान है, दर्ज राशि नहीं।",
        "forecast_short": " यह आपकी योजना से {short} ज़्यादा है।",
        "family": "इस महीने परिवार का खर्च (सिर्फ़ साझा खर्च): {spent}।{extra}",
        "family_owe": " आपको परिवार के सदस्यों को {owe} देने हैं।",
        "family_owed": " परिवार के सदस्यों को आपको {owed} देने हैं।",
        "family_bills": " आपके बकाया परिवार बिल हिस्से: {list}।",
        "no_family": "आप अभी किसी परिवार में नहीं हैं। Family पेज पर बनाएँ या जुड़ें।",
        "health": "आपका वित्तीय स्वास्थ्य स्कोर {score}/100 है। {detail}",
        "tips_cat": "आपका सबसे बड़ा खर्च {cat} है: {amount}। इसे 10% घटाने से महीने में लगभग {save} बचेंगे।",
        "tips_general": "मासिक बजट तय करें, महीने की शुरुआत में बचत अलग रखें, और बिल जोड़ें ताकि Safe-to-Spend सही रहे।",
        "spend_confirm": "मैंने समझा: {payee} को {amount}। जाँचें और Save दबाएँ।",
        "spend_unclear": "राशि नहीं मिली। ऐसे कहें: \"स्विगी पर 250 खर्च किए\"।",
        "help": "मैं आपका बैलेंस, रोज़ का सुरक्षित खर्च, श्रेणी अनुसार खर्च, बिल, लक्ष्य, आय, परिवार का खर्च और अनुमान बता सकता हूँ। आप \"स्विगी पर 250 खर्च किए\" भी कह सकते हैं।",
    },
    "mr": {
        "balance": "तुमची उपलब्ध शिल्लक {balance} आहे. या महिन्यात तुम्हाला {income} मिळाले आणि तुम्ही {spent} खर्च केले.",
        "no_balance": "अजून शिल्लक दाखवता येत नाही: तुम्ही खर्च नोंदवले आहेत पण उत्पन्न किंवा खाती नाहीत. Income किंवा Accounts पानावर जोडा. या महिन्यात तुम्ही {spent} खर्च केले.",
        "safe": "पुढचे {days} दिवस तुम्ही रोज {daily} सुरक्षितपणे खर्च करू शकता. आजसाठी उरले: {left}. बिलांसाठी {bills} आणि बचतीसाठी {savings} बाजूला ठेवल्यानंतर.",
        "safe_over": "बिले आणि बचतीनंतर तुम्ही या कालावधीच्या नियोजनापेक्षा {over} जास्त खर्च केला आहे, त्यामुळे आत्ता सुरक्षित खर्च उरलेला नाही.",
        "no_plan": "अजून रोजचा सुरक्षित खर्च काढता येत नाही. Settings मध्ये मासिक बजेट टाका किंवा उत्पन्न नोंदवा.",
        "spent": "या महिन्यात तुम्ही {spent} खर्च केले. सर्वात जास्त: {top}.",
        "spent_cat": "या महिन्यात {cat} वर {amount} खर्च झाले (मागील महिन्यात या दिवसापर्यंत: {last}).",
        "nothing_spent": "या महिन्यात अजून कोणताही खर्च नोंदवलेला नाही.",
        "bills": "पुढच्या 30 दिवसांत: {list}.",
        "no_bills": "पुढच्या 30 दिवसांत कोणतेही बिल नाही. Bills पानावर बिले जोडा.",
        "goals": "तुमची ध्येये: {list}.",
        "no_goals": "अजून कोणतेही बचत ध्येय नाही. Goals पानावर जोडा.",
        "income": "या महिन्यात नोंदवलेले उत्पन्न: {income}.",
        "no_income": "या महिन्यात उत्पन्न नोंदवलेले नाही. Income पानावर पगार, स्टायपेंड किंवा पॉकेट मनी जोडा.",
        "compare": "मागील महिन्यात या दिवसापर्यंत {last} खर्च झाले होते; या महिन्यात {now}. {detail}",
        "compare_up": "{cat} सर्वात जास्त वाढले: {now} विरुद्ध {last}.",
        "compare_down": "{cat} सर्वात जास्त कमी झाले: {now} विरुद्ध {last}.",
        "overspend": "{list}",
        "over_cat": "{cat} मर्यादेपेक्षा जास्त आहे ({limit} पैकी {spent})",
        "top_cat": "या महिन्यात सर्वात जास्त पैसे {cat} वर गेले ({amount}, खर्चाच्या {pct}%).",
        "forecast": "अंदाज: तुमच्या नेहमीच्या वेगाने या कालावधीत सुमारे {total} खर्च होऊ शकतो.{extra} हा अंदाज आहे, नोंदवलेली रक्कम नाही.",
        "forecast_short": " हे तुमच्या नियोजनापेक्षा {short} जास्त आहे.",
        "family": "या महिन्यात कुटुंबाचा खर्च (फक्त सामायिक खर्च): {spent}.{extra}",
        "family_owe": " तुम्हाला कुटुंबातील सदस्यांना {owe} द्यायचे आहेत.",
        "family_owed": " कुटुंबातील सदस्यांनी तुम्हाला {owed} द्यायचे आहेत.",
        "family_bills": " तुमचे न भरलेले कुटुंब बिल हिस्से: {list}.",
        "no_family": "तुम्ही अजून कोणत्याही कुटुंबात नाही. Family पानावर तयार करा किंवा सामील व्हा.",
        "health": "तुमचा आर्थिक आरोग्य गुण {score}/100 आहे. {detail}",
        "tips_cat": "तुमचा सर्वात मोठा खर्च {cat}: {amount}. तो 10% कमी केल्यास महिन्याला सुमारे {save} वाचतील.",
        "tips_general": "मासिक बजेट ठरवा, महिन्याच्या सुरुवातीला बचत बाजूला ठेवा आणि बिले जोडा म्हणजे Safe-to-Spend अचूक राहील.",
        "spend_confirm": "मला समजले: {payee} ला {amount}. तपासा आणि Save दाबा.",
        "spend_unclear": "रक्कम सापडली नाही. असे म्हणा: \"स्विगीवर 250 खर्च केले\".",
        "help": "मी तुमची शिल्लक, रोजचा सुरक्षित खर्च, श्रेणीनुसार खर्च, बिले, ध्येये, उत्पन्न, कुटुंबाचा खर्च आणि अंदाज सांगू शकतो. तुम्ही \"स्विगीवर 250 खर्च केले\" असेही म्हणू शकता.",
    },
}


def detect_language(text: str, preferred: str) -> str:
    """Devanagari text: Marathi if it has typical Marathi words, else Hindi. Latin text: the user's setting."""
    if re.search(r"[ऀ-ॿ]", text):
        if re.search(r"आहे|किती|केले|केला|दिले|माझ|तुम्ही|शिल्लक|कुठे|मागील|वर\b|ला\b", text):
            return "mr"
        return "hi"
    return preferred if preferred in T else "en"


def find_intent(text: str) -> str:
    lower = text.lower()
    for intent, pattern in INTENTS:
        if re.search(pattern, lower):
            return intent
    return "help"


def mentioned_category(text: str, snap: Snapshot) -> str | None:
    lower = text.lower()
    for name in set(snap.by_category) | set(snap.last_month_by_category) | {b[0] for b in snap.budgets}:
        if name.lower() in lower:
            return name
    words = {"food": "Food", "khana": "Food", "खाना": "Food", "जेवण": "Food", "grocery": "Grocery", "kirana": "Grocery",
             "किराना": "Grocery", "travel": "Fare", "auto": "Fare", "cab": "Fare", "petrol": "Fare", "shopping": "Shopping",
             "medicine": "Health", "dawai": "Health", "दवा": "Health", "recharge": "Recharge"}
    for word, cat in words.items():
        if word in lower:
            return cat
    return None


def local_answer(question: str, snap: Snapshot, language: str) -> str:
    """The built-in answer: real figures in a fixed sentence. Never invents anything."""
    lang = detect_language(question, language)
    t, inr, sts = T[lang], format_inr, snap.sts
    intent = find_intent(question)

    if intent == "balance":
        if not snap.balance_known:
            return t["no_balance"].format(spent=inr(snap.month_spent_paise))
        return t["balance"].format(balance=inr(snap.balance_paise), income=inr(snap.month_income_paise),
                                   spent=inr(snap.month_spent_paise))
    if intent == "safe":
        if sts.status == "no_plan":
            return t["no_plan"]
        if sts.status == "over":
            return t["safe_over"].format(over=inr(-sts.remaining_paise))
        return t["safe"].format(daily=inr(sts.daily_paise), days=sts.days_left, left=inr(max(sts.left_today_paise, 0)),
                                bills=inr(sts.commitments_paise), savings=inr(sts.savings_reserve_paise))
    if intent == "spent":
        cat = mentioned_category(question, snap)
        if cat:
            return t["spent_cat"].format(amount=inr(snap.by_category.get(cat, 0)), cat=cat,
                                         last=inr(snap.last_month_by_category.get(cat, 0)))
        if not snap.month_spent_paise:
            return t["nothing_spent"]
        top = ", ".join(f"{c} {inr(v)}" for c, v in sorted(snap.by_category.items(), key=lambda kv: -kv[1])[:3])
        return t["spent"].format(spent=inr(snap.month_spent_paise), top=top)
    if intent == "bills":
        if not snap.upcoming:
            return t["no_bills"]
        items = ", ".join(f"{d.name} {inr(d.amount_paise)} ({d.due:%d %b})" for d in snap.upcoming[:5])
        return t["bills"].format(list=items)
    if intent == "goals":
        if not snap.goals:
            return t["no_goals"]
        items = ", ".join(f"{n} {inr(sv)}/{inr(tg)} ({p.percent}%)" for n, sv, tg, p in snap.goals[:4])
        return t["goals"].format(list=items)
    if intent == "income":
        return t["income"].format(income=inr(snap.month_income_paise)) if snap.month_income_paise else t["no_income"]
    if intent == "compare":
        changes = [(c, snap.by_category.get(c, 0), snap.last_month_by_category.get(c, 0))
                   for c in set(snap.by_category) | set(snap.last_month_by_category)]
        detail = ""
        if changes:
            up = max(changes, key=lambda r: r[1] - r[2])
            down = min(changes, key=lambda r: r[1] - r[2])
            if up[1] > up[2]:
                detail = t["compare_up"].format(cat=up[0], now=inr(up[1]), last=inr(up[2]))
            elif down[1] < down[2]:
                detail = t["compare_down"].format(cat=down[0], now=inr(down[1]), last=inr(down[2]))
        return t["compare"].format(last=inr(snap.last_month_spent_paise), now=inr(snap.month_spent_paise), detail=detail).strip()
    if intent == "overspend":
        over = [t["over_cat"].format(cat=c, spent=inr(sp), limit=inr(l)) for c, l, sp in snap.budgets if sp > l]
        if over:
            return "; ".join(over) + "."
        if not snap.month_spent_paise:
            return t["nothing_spent"]
        cat, amount = max(snap.by_category.items(), key=lambda kv: kv[1])
        return t["top_cat"].format(cat=cat, amount=inr(amount), pct=amount * 100 // snap.month_spent_paise)
    if intent == "forecast":
        f = snap.forecast
        extra = t["forecast_short"].format(short=inr(f.shortfall_paise)) if f.shortfall_paise else ""
        return t["forecast"].format(total=inr(f.predicted_total_paise), extra=extra)
    if intent == "family":
        if not snap.family:
            return t["no_family"]
        f, extra = snap.family, ""
        if f["i_owe_paise"]:
            extra += t["family_owe"].format(owe=inr(f["i_owe_paise"]))
        if f["owed_to_me_paise"]:
            extra += t["family_owed"].format(owed=inr(f["owed_to_me_paise"]))
        if f["my_unpaid_bills"]:
            extra += t["family_bills"].format(list=", ".join(f"{n} {inr(a)}" for n, _, a in f["my_unpaid_bills"][:3]))
        return t["family"].format(spent=inr(f["spent_paise"]), extra=extra)
    if intent == "health":
        weakest = min(snap.health.indicators, key=lambda i: i.points * 100 // i.max_points)
        return t["health"].format(score=snap.health.score, detail=weakest.advice)
    if intent == "tips":
        if snap.by_category:
            cat, amount = max(snap.by_category.items(), key=lambda kv: kv[1])
            return t["tips_cat"].format(cat=cat, amount=inr(amount), save=inr(amount // 10 // 100 * 100))
        return t["tips_general"]
    return t["help"]


# ====================================================================== "Spent 250 on Swiggy"

FILLER = (r"\b(i|have|has|just|spent|spend|paid|pay|add|an|expense|record|on|to|for|at|in|the|a|rs|inr|rupees?|rupaye|rupay|"
          r"rupe|kharch|kharcha|kharche|kiye|kiya|ki|ko|pe|par|diye|diya|de|aaj|today|ke|liye|lie)\b")
FILLER_DEVANAGARI = r"(खर्च|किए|किया|केले|केला|को|पर|ला|वर|दिए|दिया|दिले|दिला|रुपये|रुपए|रु|आज|मैंने|मी|ने|के|लिए|साठी)"
WORD_CATEGORY = {"lunch": "Food", "dinner": "Food", "breakfast": "Food", "khana": "Food", "chai": "Food", "tea": "Food",
                 "coffee": "Food", "snacks": "Food", "खाना": "Food", "जेवण": "Food", "चाय": "Food", "groceries": "Grocery",
                 "sabzi": "Grocery", "vegetables": "Grocery", "सब्ज़ी": "Grocery", "भाजी": "Grocery", "medicine": "Health",
                 "dawai": "Health", "दवाई": "Health", "औषध": "Health", "movie": "Entertainment", "books": "Education",
                 "fees": "Education", "rickshaw": "Fare", "bus": "Fare", "train": "Fare", "ऑटो": "Fare", "रिक्षा": "Fare"}


@dataclass
class SpendCommand:
    amount_paise: int
    payee: str
    category: str | None


def parse_spend_command(text: str) -> SpendCommand | None:
    """Find an amount and who was paid in a spoken or typed sentence. None if there is no amount."""
    clean = text.translate(DEVANAGARI_DIGITS).replace("₹", " ")
    match = re.search(r"(\d[\d,]*(?:\.\d{1,2})?)", clean)
    if not match:
        return None
    digits = match.group(1).replace(",", "")
    rupees, _, paise = digits.partition(".")
    amount = int(rupees) * 100 + int((paise or "0").ljust(2, "0"))
    if amount <= 0 or amount > MAX_PAISE:
        return None
    rest = clean[:match.start()] + " " + clean[match.end():]
    rest = re.sub(FILLER, " ", rest, flags=re.IGNORECASE)
    rest = re.sub(r"(?<!\S)" + FILLER_DEVANAGARI + r"(?!\S)", " ", rest)   # whole words only
    rest = re.sub(r"[^\w\u0900-\u097F\s&.'-]", " ", rest)                   # keep Devanagari vowel signs
    payee = " ".join(rest.split()).strip(" .-")[:100]
    category = categorise(payee, {}) if payee else None
    if category is None:
        for word, cat in WORD_CATEGORY.items():
            if word in text.lower():
                category = cat
                break
    return SpendCommand(amount, payee.title() if payee.isascii() else payee or "Unknown", category)
