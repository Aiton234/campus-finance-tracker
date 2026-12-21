"""Bank statement import and receipt QR parsing.

Kept apart from services.py: everything here works on plain text, so it is easy to unit-test
without real PDFs. The only PDF-specific function is `pdf_to_text`.

Supported statement: Kaspi Gold PDF statement ("Выписка"). Each operation is one line:

    01.12.25   - 2 500,00 ₸   Покупка    MAGNUM CASH&CARRY
    02.12.25   + 50 000,00 ₸  Пополнение С Kaspi Депозита

The parser is tolerant to extra spaces, non-breaking spaces and a 2- or 4-digit year, and
skips every line that does not look like an operation (headers, totals, footers).
"""

import datetime as dt
import io
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import parse_qs, urlsplit

MAX_ROWS = 1000

# date, sign, amount, currency mark, rest of the line
_LINE = re.compile(
    r"^\s*(?P<date>\d{2}\.\d{2}\.(?:\d{4}|\d{2}))\s+"
    r"(?P<sign>[+\-−–])\s*(?P<amount>\d[\d\s\u00a0\u202f]*(?:[.,]\d{1,2})?)\s*(?:₸|KZT|тг\.?|T)?\s+"
    r"(?P<rest>.+?)\s*$",
    re.IGNORECASE,
)

# Kaspi operation types (first word after the amount)
OPERATION_TYPES = ("Покупка", "Пополнение", "Перевод", "Переводы", "Снятие", "Снятия", "Разное", "Платеж", "Платежи")


@dataclass
class ParsedRow:
    date: dt.date
    kind: str  # "income" or "expense"
    amount: Decimal
    operation: str
    details: str

    @property
    def description(self) -> str:
        return f"{self.operation} {self.details}".strip()


def pdf_to_text(data: bytes) -> str:
    """Extract text from a PDF statement. Raises ValueError for files that are not readable PDFs."""
    from pypdf import PdfReader
    from pypdf.errors import PdfReadError

    try:
        reader = PdfReader(io.BytesIO(data))
        if reader.is_encrypted:
            raise ValueError("encrypted")
        return "\n".join(page.extract_text() or "" for page in reader.pages[:200])
    except PdfReadError as exc:
        raise ValueError("not a pdf") from exc


def _parse_date(value: str) -> dt.date:
    fmt = "%d.%m.%Y" if len(value) == 10 else "%d.%m.%y"
    return dt.datetime.strptime(value, fmt).date()


def _parse_amount(value: str) -> Decimal:
    cleaned = re.sub(r"[\s\u00a0\u202f]", "", value).replace(",", ".")
    return Decimal(cleaned)


def parse_statement_text(text: str) -> list[ParsedRow]:
    """Turn statement text into operations. Lines that are not operations are ignored."""
    rows: list[ParsedRow] = []
    for line in text.splitlines():
        match = _LINE.match(line)
        if not match:
            continue
        try:
            day = _parse_date(match["date"])
            amount = _parse_amount(match["amount"])
        except (ValueError, InvalidOperation):
            continue
        if amount <= 0:
            continue
        rest = " ".join(match["rest"].split())
        operation, _, details = rest.partition(" ")
        if operation not in OPERATION_TYPES:
            operation, details = "", rest
        rows.append(
            ParsedRow(
                date=day,
                kind="income" if match["sign"] == "+" else "expense",
                amount=amount.quantize(Decimal("0.01")),
                operation=operation,
                details=details,
            )
        )
        if len(rows) >= MAX_ROWS:
            break
    return rows


# --- Automatic categories -------------------------------------------------

# Keys are the default category names (English msgids); each matches the user's category
# in English or Russian. Keywords are lower-case substrings of the operation text.
KEYWORDS: dict[str, tuple[str, ...]] = {
    "Food": (
        "magnum", "small", "galmart", "anvar", "анвар", "ramstore", "toimart", "арбуз", "arbuz", "airba fresh",
        "glovo", "wolt", "yandex eda", "яндекс еда", "chocofood", "kfc", "burger", "mcdonald", "starbucks",
        "coffee", "кофе", "кафе", "cafe", "ресторан", "restaurant", "столов", "canteen", "dodo", "pizza", "пицц",
        "sushi", "суши", "продукт", "market", "маркет", "супермаркет", "минимаркет", "bakery", "пекарн", "doner",
        "донер", "шаурм", "lavash",
    ),
    "Transport": (
        "yandex go", "yandex.go", "яндекс go", "yandex taxi", "taxi", "такси", "indrive", "onay", "онай", "avtobys",
        "автобус", "азс", "helios", "sinooil", "qazaq oil", "qazaqoil", "kmg", "газпромнефть", "parking", "парков",
        "air astana", "fly arystan", "flyarystan", "scat", "ktzh", "temir", "railways", "aviata", "chocotravel",
    ),
    "Housing": (
        "аренда", "коммунал", "ерц", "alseco", "алсеко", "водоканал", "energo", "энерго",
        "kazakhtelecom", "казахтелеком", "beeline", "kcell", "activ", "tele2", "altel", "общежит", "dorm", "osi", "оси ",
    ),
    "Education": (
        "универ", "univers", "aitu", "astana it", "колледж", "college", "курс", "course", "udemy", "coursera",
        "книг", "bookstore", "meloman", "меломан", "marwin", "канцтов", "kanc", "stationery", "duolingo",
    ),
    "Entertainment": (
        "kinopark", "chaplin", "cinema", "кино", "steam", "playstation", "netflix", "spotify", "yandex plus",
        "яндекс плюс", "apple.com", "itunes", "google play", "ivi", "kinopoisk", "концерт", "ticketon", "kassir",
        "боулинг", "bowling", "game", "игр",
    ),
    "Health": (
        "аптек", "apteka", "pharm", "фарм", "europharma", "биосфер", "клиник", "clinic", "invitro", "olymp",
        "олимп", "стомат", "dental", "fitness", "фитнес", "gym", "медицин", "medical", "hospital", "больниц",
    ),
}

RUSSIAN_NAMES = {
    "Food": "Еда",
    "Transport": "Транспорт",
    "Housing": "Жильё",
    "Education": "Учёба",
    "Entertainment": "Развлечения",
    "Health": "Здоровье",
    "Other": "Другое",
}

# Operations that are not purchases go to "Other" unless a rule says otherwise.
OTHER_OPERATIONS = ("Перевод", "Переводы", "Снятие", "Снятия", "Платеж", "Платежи", "Разное")


def merchant_key(text: str) -> str:
    """Normalised merchant text used to remember the user's choices: lower case, no digits/punctuation."""
    text = text.lower()
    for op in OPERATION_TYPES:
        if text.startswith(op.lower() + " "):
            text = text[len(op) + 1 :]
            break
    text = re.sub(r"[^a-zа-яёәғқңөұүһі&\s]", " ", text)
    return " ".join(text.split())[:60]


class Categorizer:
    """Suggests a category for an operation.

    Order: 1) the user's own remembered rules, 2) built-in keywords, 3) "Other" for transfers
    and cash withdrawals, 4) nothing (the user chooses)."""

    def __init__(self, user):
        from .models import Category, MerchantRule

        self.categories = list(Category.objects.filter(user=user))
        by_name = {c.name.casefold(): c for c in self.categories}
        self.default = {}
        for key in KEYWORDS.keys() | {"Other"}:
            cat = by_name.get(key.casefold()) or by_name.get(RUSSIAN_NAMES[key].casefold())
            if cat:
                self.default[key] = cat
        self.rules = [
            (r.keyword, r.category)
            for r in MerchantRule.objects.filter(user=user).select_related("category").order_by("-keyword")
        ]

    def suggest(self, row: ParsedRow):
        if row.kind == "income":
            return None
        key = merchant_key(row.description)
        for keyword, category in self.rules:
            if keyword and keyword in key:
                return category
        text = row.description.lower()
        for name, words in KEYWORDS.items():
            if name in self.default and any(w in text for w in words):
                return self.default[name]
        if row.operation in OTHER_OPERATIONS:
            return self.default.get("Other")
        return None


# --- Receipt QR codes ---------------------------------------------------------


@dataclass
class Receipt:
    amount: Decimal
    date: dt.date
    source: str
    is_refund: bool = False


def parse_receipt_qr(text: str) -> Receipt:
    """Read amount and date from a fiscal receipt QR code.

    Kazakhstan OFD receipts (consumer.oofd.kz, consumer.kofd.kz, ...) and Russian FNS receipts
    both put the total in `s` and the time in `t` (YYYYMMDDTHHMM[SS]). Raises ValueError otherwise."""
    text = (text or "").strip()
    if not text or len(text) > 2000:
        raise ValueError("empty")
    parts = urlsplit(text if "://" in text or "?" in text else "?" + text)
    params = {k.lower(): v[0] for k, v in parse_qs(parts.query).items()}
    try:
        amount = Decimal(params["s"].replace(",", ".")).quantize(Decimal("0.01"))
        stamp = params["t"].upper()
        date = dt.datetime.strptime(stamp[:8], "%Y%m%d").date()
    except (KeyError, InvalidOperation, ValueError) as exc:
        raise ValueError("not a receipt") from exc
    if amount <= 0:
        raise ValueError("bad amount")
    return Receipt(amount=amount, date=date, source=parts.hostname or "", is_refund=params.get("n") == "2")
