"""Texts in the language of the person's Telegram. Add a language: put one more file into locales/."""

import json
from html import escape
from pathlib import Path
from typing import Any

TEXTS: dict[str, dict[str, str]] = {
    f.stem: json.loads(f.read_text(encoding="utf-8")) for f in sorted((Path(__file__).parent / "locales").glob("*.json"))
}
SYMBOLS = {"USD": "$", "EUR": "€", "UAH": "₴", "RUB": "₽"}


def pick(code: Any) -> str:
    """pt-br -> pt; an unknown language -> English."""
    short = str(code or "").lower().split("-")[0].split("_")[0]
    return short if short in TEXTS else "en"


def t(lang: str, key: str, **values: Any) -> str:
    """Values are escaped: product names and addresses are typed by people."""
    text = TEXTS[lang].get(key) or TEXTS["en"][key]
    return text.format(**{k: escape(str(v), quote=False) for k, v in values.items()})


def money(amount: int, currency: str) -> str:
    number = "%d.%02d" % divmod(amount, 100)
    symbol = SYMBOLS.get(currency, currency + " ")
    return symbol + number if currency in ("USD", "EUR") else number + " " + symbol
