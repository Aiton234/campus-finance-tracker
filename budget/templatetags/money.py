from decimal import Decimal

from django import template

from budget.services import from_kzt

register = template.Library()


@register.simple_tag(takes_context=True)
def money(context, amount_kzt):
    """Render a KZT amount in the user's chosen display currency."""
    cur = context.get("display_currency", "KZT")
    rate = context.get("usd_rate", Decimal("1"))
    value = from_kzt(amount_kzt, cur, rate)
    if cur == "USD":
        return f"${value:,.2f}"
    return f"{value:,.0f} ₸".replace(",", "\u00a0")


@register.filter
def cat_color(category_or_id):
    """Stable colour class (c0..c7) for a category, shared by list dots, bars and the chart."""
    pk = getattr(category_or_id, "pk", category_or_id) or 0
    return f"c{int(pk) % 8}"


@register.filter
def initial(text):
    return (str(text or "?").strip()[:1] or "?").upper()
