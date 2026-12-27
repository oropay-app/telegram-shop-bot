"""The only place that talks to OroPay.

The oropay library is synchronous, so every call runs in a separate thread and
the bot keeps answering other people meanwhile.
"""

import asyncio
from datetime import datetime
from typing import Any

from oropay import OroPay

from . import __version__
from .config import Config

Row = dict[str, Any]


def cents(amount: str) -> int:
    whole, _, part = amount.partition(".")
    return int(whole) * 100 + int((part + "00")[:2])


def unix(iso: str) -> int:
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())


class Payments:
    def __init__(self, cfg: Config) -> None:
        self.api = OroPay(cfg.api_key, base_url=cfg.oropay_url, user_agent="oropay-shop-bot/" + __version__)
        self.callback_url = cfg.public_url + "/oropay/webhook" if cfg.public_url else None

    async def check_key(self) -> None:
        """Raises OroPayError when the key is wrong or may not create invoices."""
        await asyncio.to_thread(self.api.list_invoices, 1)

    async def create(self, order: Row, return_url: str) -> Row:
        title = order["title"] if order["qty"] == 1 else "%s x %d" % (order["title"], order["qty"])
        # Telegram allows digital items inside a bot to be sold for Stars only.
        stars_only = order["kind"] == "digital" and not order["test"]
        return await asyncio.to_thread(
            self.api.create_invoice,
            "%d.%02d" % divmod(order["amount"], 100),
            currency=order["currency"],
            order_id=order["ref"],
            description=title,
            payment_methods=["stars"] if stars_only else None,
            test=bool(order["test"]),
            callback_url=self.callback_url,
            return_url=return_url,
        )

    async def stars(self, code: str) -> Row:
        """{"amount": 77, "url": "https://t.me/$..."} -- a link that opens the Stars payment window."""
        data = await asyncio.to_thread(self.api.request, "POST", "/invoice/%s/stars" % code, body={})
        return data["stars"]

    async def stars_risk(self, code: str) -> str | None:
        """"high" when the buyer's Telegram account is brand new."""
        data = await asyncio.to_thread(self.api.request, "GET", "/invoice/%s/stars" % code)
        return ((data.get("payment") or {}).get("buyer") or {}).get("risk")

    async def get(self, code: str) -> Row:
        return await asyncio.to_thread(self.api.get_invoice, code)

    async def cancel(self, code: str) -> Row:
        return await asyncio.to_thread(self.api.cancel_invoice, code)

    async def refund(self, order: Row) -> None:
        """The whole amount goes back to the buyer. Repeating the call does not refund twice.

        The seller has to allow refunds first: OroPay -> Shop -> Payouts.
        """
        if order["paid_with"] == "stars":
            await asyncio.to_thread(self.api.request, "POST", "/invoice/%s/stars/refund" % order["invoice"], body={})
        else:
            await asyncio.to_thread(self.api.refund, order["invoice"], "r-" + order["ref"])
