"""Settings come from environment variables or from the .env file."""

import os
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path

from oropay import DEFAULT_BASE_URL

CURRENCIES = ("USD", "EUR", "UAH", "RUB")  # the invoice currencies OroPay supports


@dataclass(frozen=True)
class Config:
    bot_token: str = field(repr=False)
    api_key: str = field(repr=False)
    currency: str = "USD"
    admin_ids: frozenset[int] = frozenset()
    db_path: str = "shop.db"
    hold_risky: bool = True
    # Optional: with a public address OroPay reports payments by itself.
    # Without it the bot asks OroPay every few seconds, which is enough for most shops.
    public_url: str = ""
    webhook_secret: str = field(default="", repr=False)
    port: int = 8080
    # For tests and self-hosted Bot API servers.
    oropay_url: str = DEFAULT_BASE_URL
    bot_api_url: str = ""


def read_env_file(path: Path) -> None:
    """KEY=VALUE lines. Real environment variables win over the file."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


def ask_on_first_run(path: Path) -> None:
    """No settings yet and a person at the keyboard: ask two questions and save the answers."""
    if os.getenv("BOT_TOKEN") and os.getenv("OROPAY_API_KEY"):
        return
    if not sys.stdin.isatty():
        return
    print("First run. Two keys are needed; they are saved to %s on this computer only.\n" % path)
    answers = {}
    if not os.getenv("BOT_TOKEN"):
        answers["BOT_TOKEN"] = input("1. Bot token from @BotFather (/newbot): ").strip()
    if not os.getenv("OROPAY_API_KEY"):
        answers["OROPAY_API_KEY"] = input("2. API key from OroPay (Shop -> create a shop): ").strip()
    os.environ.update(answers)
    is_new = not path.exists()
    with path.open("a", encoding="utf-8") as f:
        f.write("".join("%s=%s\n" % pair for pair in answers.items()))
    if is_new:
        path.chmod(0o600)


def load() -> Config:
    path = Path(os.getenv("ENV_FILE", ".env"))
    read_env_file(path)
    ask_on_first_run(path)

    def stop(message: str) -> None:
        sys.exit("Settings: " + message)

    token = os.getenv("BOT_TOKEN", "")
    key = os.getenv("OROPAY_API_KEY", "")
    if not re.fullmatch(r"\d+:[\w-]{30,}", token):
        stop("BOT_TOKEN is missing or incomplete. Get it from @BotFather and put it into .env")
    if not key.startswith("cxc_") or "replace" in key:
        stop("OROPAY_API_KEY is missing. It starts with cxc_ and is shown when you create a shop in OroPay")
    currency = os.getenv("CURRENCY", "USD").upper()
    if currency not in CURRENCIES:
        stop("CURRENCY must be one of " + ", ".join(CURRENCIES))
    admins = os.getenv("ADMIN_IDS", "").replace(",", " ").split()
    if not all(a.isdigit() for a in admins):
        stop("ADMIN_IDS must be numbers separated by commas")
    public_url = os.getenv("PUBLIC_URL", "").rstrip("/")
    secret = os.getenv("OROPAY_WEBHOOK_SECRET", "")
    if public_url and not public_url.startswith("https://"):
        stop("PUBLIC_URL must start with https://")
    if public_url and not secret:
        stop("PUBLIC_URL needs OROPAY_WEBHOOK_SECRET to check that notifications really come from OroPay")
    return Config(
        bot_token=token,
        api_key=key,
        currency=currency,
        admin_ids=frozenset(map(int, admins)),
        db_path=os.getenv("DB_PATH", "shop.db"),
        hold_risky=os.getenv("HOLD_RISKY_STARS", "1") != "0",
        public_url=public_url,
        webhook_secret=secret,
        port=int(os.getenv("PORT", "8080")),
        oropay_url=os.getenv("OROPAY_BASE_URL") or DEFAULT_BASE_URL,
        bot_api_url=os.getenv("BOT_API_URL", ""),
    )
