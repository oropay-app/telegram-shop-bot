"""What happens to an order between "Buy" and "here is your item"."""

import asyncio
import hmac
import logging
import time
from collections.abc import Callable
from html import escape
from typing import Any

from aiogram import Bot
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError
from aiogram.types import InlineKeyboardMarkup
from aiogram.utils.keyboard import InlineKeyboardBuilder
from aiohttp import web
from oropay import OroPayError, WebhookVerificationError, verify_webhook

from .config import Config
from .db import Store
from .i18n import money, pick, t
from .payments import Payments, cents, unix

log = logging.getLogger("shopbot")
Row = dict[str, Any]
NO_BUTTONS = InlineKeyboardMarkup(inline_keyboard=[])
Screen = tuple[str, InlineKeyboardMarkup | None]


def buttons(*rows: Any) -> InlineKeyboardMarkup:
    """buttons([("Text", "callback data or https://...")], ...); empty rows are skipped."""
    kb = InlineKeyboardBuilder()
    for row in rows:
        if row:
            b = InlineKeyboardBuilder()
            for text, target in row:
                b.button(text=text, **({"url": target} if target.startswith("https://") else {"callback_data": target}))
            kb.row(*b.buttons)
    return kb.as_markup()


class Shop:
    def __init__(self, cfg: Config, store: Store, payments: Payments, bot: Bot) -> None:
        self.cfg, self.store, self.payments, self.bot = cfg, store, payments, bot
        self.username = ""
        self.name = ""
        self.claim_code = ""  # one-time code that makes its sender the owner
        self._busy: set[int] = set()

    # ── people ──

    def is_admin(self, user_id: int) -> bool:
        return user_id in self.cfg.admin_ids or user_id in self.store.admins()

    def admins(self) -> set[int]:
        return set(self.cfg.admin_ids) | set(self.store.admins())

    def claim(self, user_id: int, code: str) -> bool:
        if not self.claim_code or not hmac.compare_digest(self.claim_code.encode(), code.encode()):
            return False
        self.claim_code = ""
        self.store.make_admin(user_id)
        return True

    def lang(self, user_id: int) -> str:
        user = self.store.user(user_id)
        return pick(user and user["lang"])

    async def tell_admins(self, screen: Callable[[str], Screen]) -> bool:
        """screen(language) -> text and buttons. True if at least one admin got the message."""
        reached = False
        for admin in self.admins():
            text, markup = screen(self.lang(admin))
            try:
                await self.bot.send_message(admin, text, reply_markup=markup)
                reached = True
            except (TelegramForbiddenError, TelegramBadRequest) as e:
                log.warning("admin %s is unreachable: %s", admin, e.message)
        return reached

    # ── payment ──

    async def open_invoice(self, order: Row) -> Row | None:
        """The order with payment links, or None if the invoice could not be created."""
        try:
            invoice = await self.payments.create(order, "https://t.me/%s?start=o%d" % (self.username, order["id"]))
            stars = await self.payments.stars(invoice["code"]) if invoice["paymentMethods"] == ["stars"] else None
        except (OroPayError, KeyError) as e:
            log.error("order %s: no invoice: %r", order["id"], e)
            self.store.close_unpaid(order["id"], "cancelled")
            error = self._explain(e)
            await self.tell_admins(lambda lang: (t(lang, "a_pay_error", title=order["title"], error=error), None))
            return None
        self.store.set_invoice(order["id"], invoice, cents(invoice["charged"]), unix(invoice["expiresAt"]), stars)
        return self.store.order(order["id"])

    @staticmethod
    def _explain(e: Exception) -> str:
        if not isinstance(e, OroPayError):
            return repr(e)
        reason = e.data.get("reason") if isinstance(e.data, dict) else None
        return " · ".join(str(x) for x in ("HTTP %s" % e.status if e.status else None, e.code or reason, e.message) if x)

    async def cancel(self, order: Row) -> str:
        """"cancelled", or "paid" if the buyer paid a moment ago."""
        if order["invoice"]:
            try:
                await self.payments.cancel(order["invoice"])
            except OroPayError as e:
                log.info("order %s: OroPay did not cancel the invoice: %s", order["id"], e.message)
                await self.refresh(order)
                if self.store.order(order["id"])["status"] not in ("new", "pending"):
                    return self.store.order(order["id"])["status"]
                raise
        self.store.close_unpaid(order["id"], "cancelled")
        return "cancelled"

    async def refresh(self, order: Row) -> None:
        """Ask OroPay about one order."""
        await self.apply(order, await self.payments.get(order["invoice"]))

    async def apply(self, order: Row, invoice: Row) -> None:
        """Bring the order in line with its invoice. The same answer may come many times."""
        if invoice["status"] == "PAID":
            problem = None
            if bool(invoice.get("test")) != bool(order["test"]):
                log.warning("order %s: a test payment cannot pay for a real order", order["id"])
                return
            if cents(invoice["amount"]) != order["amount"] or invoice["currency"] != order["currency"]:
                problem = "amount"
            if self.store.mark_paid(order["id"], invoice.get("paidWith"), problem):
                log.info("order %s is paid", order["id"])
            await self.settle(order["id"])
        elif invoice["status"] in ("EXPIRED", "CANCELLED"):
            if self.store.close_unpaid(order["id"], invoice["status"].lower()):
                await self._replace_invoice(order, "order_expired")
        elif invoice.get("expiresAt"):
            # Some networks are slow (BTC): OroPay then extends the invoice.
            self.store.update_order(order["id"], expires_at=unix(invoice["expiresAt"]))

    async def _replace_invoice(self, order: Row, key: str) -> None:
        """Take the payment buttons away once they are useless."""
        if order["message_id"]:
            try:
                await self.bot.edit_message_text(
                    t(self.lang(order["user_id"]), key, id=order["id"], title=order["title"]),
                    chat_id=order["user_id"], message_id=order["message_id"], reply_markup=NO_BUTTONS,
                )
            except (TelegramBadRequest, TelegramForbiddenError):
                pass  # deleted by the buyer, or the text is already there

    # ── after payment ──

    async def settle(self, order_id: int) -> None:
        """Deliver, tell the buyer, tell the seller. Every finished step is remembered,
        so it is safe to call this again after an error or a restart."""
        if order_id in self._busy:
            return
        self._busy.add(order_id)
        try:
            await self._settle(order_id)
        finally:
            self._busy.discard(order_id)

    async def _settle(self, order_id: int) -> None:
        order = self.store.order(order_id)
        if order["status"] == "paid" and order["paid_with"] == "stars" and not order["risk"]:
            risk = await self.payments.stars_risk(order["invoice"]) or "unknown"
            self.store.update_order(order_id, risk=risk)
            if risk == "high" and self.cfg.hold_risky:
                self.store.update_order(order_id, status="review", reason="risk")
            order = self.store.order(order_id)

        if not order["buyer_told"]:
            await self._replace_invoice(order, "order_paid")
            told = await self._tell_buyer(order)
            self.store.update_order(order_id, buyer_told=told)
            order = self.store.order(order_id)

        if not order["seller_told"]:
            if await self.tell_admins(lambda lang: self.order_screen(order, lang)):
                self.store.update_order(order_id, seller_told=1)

    async def _tell_buyer(self, order: Row) -> int:
        """1 -- done, 2 -- the buyer has blocked the bot and will find everything in "My orders"."""
        try:
            if order["status"] == "paid" and order["kind"] == "digital":
                try:
                    await self.deliver(order)
                    return 1
                except TelegramBadRequest as e:  # e.g. the file belongs to another bot
                    log.error("order %s: Telegram refused the item: %s", order["id"], e.message)
                    self.store.update_order(order["id"], status="review", reason="content")
                    order = self.store.order(order["id"])
            key = "paid_review" if order["status"] == "review" else "paid_" + order["kind"]
            await self.bot.send_message(order["user_id"], t(self.lang(order["user_id"]), key, id=order["id"]))
            return 1
        except TelegramForbiddenError:
            return 2

    async def deliver(self, order: Row, note: str | None = None) -> None:
        """Send a digital item to the buyer and mark the order as done."""
        lang = self.lang(order["user_id"])
        product = self.store.one("SELECT * FROM products WHERE id = ?", order["product_id"])
        head = t(lang, "paid_digital", id=order["id"], title=order["title"])
        if order["test"]:
            head += "\n" + t(lang, "test_note")
        content = order["delivered"]
        if content is None:
            content = "\n".join(self.store.keys_of(order["id"])) if product["delivery"] == "keys" else product["content"] or ""
        chat = order["user_id"]
        if product["delivery"] == "file":
            send = {"photo": self.bot.send_photo, "video": self.bot.send_video, "audio": self.bot.send_audio}.get(
                product["file_type"], self.bot.send_document)
            await send(chat, product["file_id"], caption=head)
        else:
            # Keys are copied with one tap; links and ordinary text stay clickable.
            lines = [
                escape(line, quote=False) if product["delivery"] != "keys" or "://" in line
                else "<code>%s</code>" % escape(line, quote=False)
                for line in content.splitlines()
            ]
            await self.bot.send_message(chat, head + "\n\n" + "\n".join(lines))
        self.store.mark_done(order["id"], note, content)

    async def complete(self, order: Row, note: str) -> bool:
        """The seller has sent the goods, or lets a held item go. False if there is nothing to send."""
        if order["kind"] == "digital":
            if not self.store.take_again(order["id"]):
                return False
            await self.deliver(order, note or None)
        else:
            self.store.take_again(order["id"])
            self.store.mark_done(order["id"], note or None)
            lang = self.lang(order["user_id"])
            text = t(lang, "sent_" + order["kind"], id=order["id"], title=order["title"])
            if note:
                text += "\n\n" + t(lang, "from_seller", note=note)
            await self.bot.send_message(order["user_id"], text)
        return True

    async def refund(self, order: Row, by_hand: bool, lang: str) -> str | None:
        """None if done, otherwise why not. by_hand: the seller has already returned the money."""
        if not by_hand and not order["test"]:
            try:
                await self.payments.refund(order)
            except OroPayError as e:
                log.warning("order %s: no refund: %r", order["id"], e)
                if e.code == "INVOICE_NOT_PAID":  # nobody inside OroPay to return the money to
                    return t(lang, "refund_outside")
                if e.code == "REFUNDS_DISABLED":
                    return t(lang, "refund_off")
                return t(lang, "refund_failed", error=self._explain(e))
        if self.store.mark_refunded(order["id"]):
            try:
                await self.bot.send_message(
                    order["user_id"], t(self.lang(order["user_id"]), "refunded", id=order["id"], title=order["title"]))
            except (TelegramForbiddenError, TelegramBadRequest):
                pass
        return None

    # ── the seller's view of an order ──

    def order_screen(self, order: Row, lang: str) -> Screen:
        o, buyer = order, self.store.user(order["user_id"])
        name = escape(buyer["name"], quote=False) if buyer else str(o["user_id"])
        lines = [
            t(lang, "a_order", id=o["id"]),
            "<b>%s</b> × %d — %s" % (escape(o["title"], quote=False), o["qty"], money(o["amount"], o["currency"])),
            "",
            t(lang, "a_status") + " " + t(lang, "st_" + o["status"])
            + (" · ⭐ %d" % o["stars"] if o["paid_with"] == "stars" else ""),
            t(lang, "a_buyer") + ' <a href="tg://user?id=%d">%s</a>' % (o["user_id"], name)
            + (" @" + escape(buyer["username"]) if buyer and buyer["username"] else ""),
        ]
        if o["address"]:
            lines.append(t(lang, "a_address") + "\n<code>%s</code>" % escape(o["address"], quote=False))
        if o["note"]:
            lines.append(t(lang, "a_note") + " " + escape(o["note"], quote=False))
        if o["test"]:
            lines += ["", t(lang, "test_note")]
        if o["status"] == "review":
            lines += ["", "⚠️ " + t(lang, "a_reason_" + o["reason"])]
        if o["buyer_told"] == 2 and o["status"] == "paid":
            lines += ["", "⚠️ " + t(lang, "a_blocked")]
        send = "btn_send_item" if o["kind"] == "digital" else "btn_sent_" + o["kind"]
        return "\n".join(lines), buttons(
            o["status"] in ("paid", "review") and [(t(lang, send), "done:%d" % o["id"])],
            o["status"] in ("paid", "review", "done") and [(t(lang, "btn_refund"), "refund:%d" % o["id"])],
            [(t(lang, "btn_all_orders"), "aorders")],
        )

    # ── background work ──

    async def watch(self) -> None:
        """Ask OroPay about unpaid orders and finish what was interrupted."""
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("watch: will try again")
            await asyncio.sleep(2)

    async def tick(self) -> None:
        self.store.drop_unfinished(int(time.time()))
        for order in self.store.to_check(int(time.time())):
            now = int(time.time())
            if order["status"] == "expired":
                pause = 120
            elif self.cfg.public_url:
                pause = 60  # webhooks do the main work
            else:
                pause = 6 if now - order["created_at"] < 600 else 45
            self.store.update_order(order["id"], next_check=now + pause)
            try:
                await self.refresh(order)
            except OroPayError as e:
                log.warning("order %s: OroPay did not answer: %s", order["id"], e.message)
            await asyncio.sleep(0.6)  # OroPay allows 120 requests a minute
        for order in self.store.to_settle(int(time.time())):
            try:
                await self.settle(order["id"])
            except Exception as e:
                log.warning("order %s is not finished yet, will try again: %s", order["id"], e)
                self.store.update_order(order["id"], next_check=int(time.time()) + 30)

    async def webhook(self, request: web.Request) -> web.Response:
        raw = await request.read()  # the signature is made over the raw bytes
        try:
            event = verify_webhook(raw, request.headers, self.cfg.webhook_secret)
        except WebhookVerificationError as e:
            log.warning("webhook rejected: %s", e.reason)
            return web.Response(status=401)
        if event.get("event") == "invoice.paid":
            order = self.store.order_by_invoice(event["invoice"]["code"])
            if order:
                try:
                    await self.apply(order, event["invoice"])
                except Exception:
                    log.exception("order %s: OroPay will repeat the webhook", order["id"])
                    return web.Response(status=500)
        return web.Response(text="ok")

    async def health(self, _: web.Request) -> web.Response:
        return web.Response(text="ok")

    def web_app(self) -> web.Application:
        app = web.Application(client_max_size=256 * 1024)
        app.router.add_post("/oropay/webhook", self.webhook)
        app.router.add_get("/health", self.health)
        return app

