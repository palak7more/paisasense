"""Works out the numbers for the personal dashboard from a list of spends.

No database here: give it spends and category names, get numbers back.
"""

from dataclasses import dataclass, field

NEEDS_CATEGORY = "Needs a category"


@dataclass
class CategoryTotal:
    name: str
    paise: int
    bar_percent: int  # how wide the bar is, 0 to 100


@dataclass
class MonthSummary:
    total_paise: int = 0
    categories: list[CategoryTotal] = field(default_factory=list)  # biggest first
    top_category: CategoryTotal | None = None
    top_payee: str | None = None
    top_payee_paise: int = 0
    by_category: dict[str, int] = field(default_factory=dict)  # {category name: paise}


def summarise(spends, category_names: dict[int, str]) -> MonthSummary:
    """spends: objects with amount_paise, payee and category_id.
    category_names: {category id: name}.
    """
    summary = MonthSummary()
    by_category: dict[str, int] = {}
    by_payee: dict[str, int] = {}
    payee_label: dict[str, str] = {}  # "swiggy" -> "Swiggy", the first spelling we saw

    for spend in spends:
        summary.total_paise += spend.amount_paise

        name = category_names.get(spend.category_id, NEEDS_CATEGORY)
        by_category[name] = by_category.get(name, 0) + spend.amount_paise

        # "Swiggy" and "SWIGGY " count as the same payee.
        key = spend.payee.strip().lower()
        by_payee[key] = by_payee.get(key, 0) + spend.amount_paise
        payee_label.setdefault(key, spend.payee.strip())

    summary.by_category = by_category
    if not by_category:
        return summary

    biggest = max(by_category.values())
    summary.categories = sorted(
        (
            CategoryTotal(name, paise, bar_percent=paise * 100 // biggest)
            for name, paise in by_category.items()
        ),
        key=lambda c: (-c.paise, c.name),  # biggest first; ties in A-Z order
    )
    summary.top_category = summary.categories[0]

    top_key = min(by_payee, key=lambda k: (-by_payee[k], k))  # most money; ties in A-Z order
    summary.top_payee = payee_label[top_key]
    summary.top_payee_paise = by_payee[top_key]
    return summary
