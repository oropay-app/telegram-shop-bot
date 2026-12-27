"""Whole stories: a seller fills the shop, buyers pay, things go wrong."""

import asyncio
import json
import string
import time
from contextlib import asynccontextmanager

import pytest
from aiohttp import ClientSession, web
from fakes import KEY, SECRET, OroPay, Telegram, serve
from oropay import sign_webhook

from shopbot import admin, buyer
from shopbot.__main__ import build
from shopbot.config import Config
from shopbot.i18n import TEXTS, money, pick, t

SELLER, ANNA, BORIS = 10, 20, 30


class World:
    """Presses buttons and reads the screen like a person."""

    def __init__(self, bot, shop, telegram, oropay):
        self.bot, self.shop, self.store, self.tg, self.pay = bot, shop, shop.store, telegram, oropay

    async def settle_down(self):
        """Wait until the bot has read the updates and stopped sending."""
        before = None
        while before != (now := (self.tg._id, len(self.tg.alerts), len(self.tg._updates))) or self.tg._updates:
            before = now
            assert not self.polling.done(), self.polling.exception()
            await asyncio.sleep(0.06)

    def person(self, user, lang="en"):
        return {"id": user, "is_bot": False, "first_name": "User <%d>" % user, "username": "user%d" % user, "language_code": lang}

    async def say(self, user, text=None, lang="en", **content):
        self.tg.push(message={
            "message_id": self.tg.next_id(), "date": int(time.time()), "chat": {"id": user, "type": "private"},
            "from": self.person(user, lang), **({"text": text} if text else {}), **content,
        })
        await self.settle_down()

    def last(self, user):
        return self.tg.chats[user][max(self.tg.chats[user])]

    def text(self, user):
        message = self.last(user)
        return message.get("text") or message.get("caption")

    def buttons(self, user, message=None):
        markup = (message or self.last(user)).get("reply_markup") or {}
        return [b for row in markup.get("inline_keyboard", []) for b in row]

    async def press(self, user, label, lang="en"):
        """Finds the newest message with such a button."""
        for number in sorted(self.tg.chats[user], reverse=True):
            message = self.tg.chats[user][number]
            for b in self.buttons(user, message):
                if label in b["text"] and "callback_data" in b:
                    await self.press_data(user, b["callback_data"], message, lang)
                    return
        raise AssertionError("no button %r in %r" % (label, self.last(user)))

    async def press_data(self, user, data, message=None, lang="en"):
        message = {k: v for k, v in (message or self.last(user)).items() if v is not None}
        self.tg.push(callback_query={
            "id": str(self.tg.next_id()), "from": self.person(user, lang), "chat_instance": "1", "data": data, "message": message,
        })
        await self.settle_down()

    async def tick(self):
        self.store.db.execute("UPDATE orders SET next_check = 0")
        await self.shop.tick()

    def order(self, number=None):
        return self.store.order(number or self.store.value("SELECT max(id) FROM orders"))

    async def add(self, *answers, kind="Digital item", delivery="own key", category=None):
        await self.say(SELLER, "/admin")
        await self.press(SELLER, "Add a product")
        await self.press(SELLER, kind)
        if delivery:
            await self.press(SELLER, delivery)
        title, price, *rest = answers
        await self.say(SELLER, title)
        await self.say(SELLER, price)
        await self.press(SELLER, "Skip")  # description
        await self.press(SELLER, "Skip")  # photo
        if category:
            await self.say(SELLER, category)
        else:
            await self.press(SELLER, "Skip")
        for answer in rest:
            await (self.say(SELLER, answer) if isinstance(answer, str) else self.say(SELLER, **answer))
        return self.store.value("SELECT max(id) FROM products")

    async def order_goods(self, user, product, qty=1, address="Anna, Main st. 1"):
        await self.say(user, "/start p%d" % product)
        await self.press_data(user, "buy:%d:%d" % (product, qty))
        await self.say(user, address)
        return self.order()


@asynccontextmanager
async def world(tmp_path, live=True, **settings):
    telegram, oropay = Telegram(), OroPay()
    runner, url = await serve(telegram, oropay)
    for router in (admin.router, buyer.router):
        router._parent_router = None  # the routers are module-level, every test wires them again
    cfg = Config(**{
        "bot_token": "1:" + "a" * 35, "api_key": KEY, "db_path": str(tmp_path / "shop.db"),
        "oropay_url": url + "/oropay", "bot_api_url": url, "webhook_secret": SECRET, **settings,
    })
    bot, dp, shop = await build(cfg)
    shop.username, shop.name = "test_shop_bot", "Test Shop"
    errors = []

    @dp.errors()
    async def remember(event):
        errors.append(event.exception)
        return True

    polling = asyncio.create_task(dp.start_polling(bot, handle_signals=False))
    w = World(bot, shop, telegram, oropay)
    w.polling = polling
    shop.claim_code = "secret"
    await w.say(SELLER, "/start admin_secret")
    shop.store.set("live", "1" if live else "0")
    try:
        yield w
    finally:
        await dp.stop_polling()
        await polling
        shop.store.close()
        await runner.cleanup()
    assert not errors, errors  # aiogram only logs what a handler raises


def story(test):
    """Plain asyncio.run instead of one more dependency."""
    def run(tmp_path):
        asyncio.run(test(tmp_path))
    run.__name__ = test.__name__
    return run


@story
async def test_only_the_code_makes_an_owner(tmp_path):
    async with world(tmp_path) as w:
        assert "The shop is yours" in w.text(SELLER)
        await w.say(ANNA, "/start admin_secret")  # the code works once
        await w.say(ANNA, "/admin")
        assert w.store.admins() == [SELLER]
        await w.press_data(ANNA, "add")
        await w.press_data(ANNA, "live:0")
        assert w.store.live and "Welcome" in w.text(ANNA)


@story
async def test_keys_are_sold_for_stars_once(tmp_path):
    async with world(tmp_path) as w:
        product = await w.add("Pro <key>", "5", "AAA-1\nBBB-2\nAAA-1\n\n")
        assert "Keys added: 2. Duplicates skipped: 1" in w.text(SELLER)
        await w.say(ANNA, "/start p%d" % product)
        assert "Pro &lt;key&gt;" in w.text(ANNA) and "In stock: 2" in w.text(ANNA)
        await w.press(ANNA, "Buy")
        pay = w.buttons(ANNA)[0]
        assert pay["text"] == "⭐ Pay 385 Stars" and pay["url"] == "https://t.me/$PR1"
        assert w.pay.invoices["PR1"]["paymentMethods"] == ["stars"]
        assert w.store.product(product)["left"] == 1  # held while Anna is paying

        await w.press(ANNA, "I've paid")
        assert "No payment yet" in w.tg.alerts[-1]
        w.pay.pay("PR1", "stars")
        await asyncio.gather(w.tick(), w.tick(), w.press(ANNA, "I've paid"))
        got = [m for m in w.tg.chats[ANNA].values() if "<code>AAA-1</code>" in m.get("text", "")]
        assert len(got) == 1 and "BBB-2" not in str(w.tg.chats[ANNA])
        assert w.order()["status"] == "done"
        assert "⭐ 385" in w.text(SELLER)

        await w.press_data(ANNA, "my")
        await w.press(ANNA, "Pro <key>")
        await w.press(ANNA, "Show my purchase")
        assert "AAA-1" in w.text(ANNA)


@story
async def test_goods_are_sold_for_crypto_with_an_address(tmp_path):
    async with world(tmp_path) as w:
        product = await w.add("T-shirt", "19,90", "3", kind="Physical goods", delivery=None, category="Clothes")
        await w.say(ANNA, "/start")
        await w.press_data(ANNA, "p:%d:1" % product)
        await w.press(ANNA, "+")
        assert "Buy · $39.80" in str(w.buttons(ANNA))
        await w.press(ANNA, "Buy")
        await w.say(ANNA, "Anna <b>, 1 Main street")
        order = w.order()
        assert (order["qty"], order["amount"], order["charged"]) == (2, 3980, 3980)
        assert [b.get("url") for b in w.buttons(ANNA)][:2] == ["https://oropay.app/pay/PR1", "https://t.me/OroPayBot?start=pay_PR1"]
        assert w.store.product(product)["stock"] == 1
        w.pay.pay("PR1")
        await w.tick()
        assert "is paid" in w.text(ANNA) and w.order()["status"] == "paid"
        assert "Anna &lt;b&gt;, 1 Main street" in w.text(SELLER)
        await w.press(SELLER, "I have sent it")
        await w.say(SELLER, "Track: <RR1>")
        assert "on its way" in w.text(ANNA) and "Track: &lt;RR1&gt;" in w.text(ANNA)
        assert w.order()["status"] == "done"
        await w.press_data(SELLER, "stats")
        assert "$39.80" in w.text(SELLER)


@story
async def test_test_mode_is_for_the_owner_only(tmp_path):
    async with world(tmp_path, live=False) as w:
        product = await w.add("Key", "1", "ONLY-ONE")
        for text in ("/start", "/start p%d" % product):
            await w.say(ANNA, text)
            assert "not open yet" in w.text(ANNA)
        await w.press_data(ANNA, "buy:%d:1" % product)
        await w.press_data(ANNA, "all:0")
        assert w.order() is None
        await w.say(SELLER, "/start p%d" % product)
        await w.press(SELLER, "Buy")
        assert w.pay.invoices["PR1"]["test"] and "Pay (test)" in w.buttons(SELLER)[0]["text"]
        w.pay.pay("PR1")
        await w.tick()
        assert any("ONLY-ONE" in m.get("text", "") for m in w.tg.chats[SELLER].values())
        assert w.store.product(product)["left"] == 1  # a trial does not use the key up
        assert w.store.sales(0)["n"] == 0


@story
async def test_nobody_gets_goods_for_somebody_elses_or_wrong_payment(tmp_path):
    async with world(tmp_path) as w:
        product = await w.add("Key", "50", "K1\nK2")
        await w.press_data(ANNA, "buy:%d:1" % product) if ANNA in w.tg.chats else await w.say(ANNA, "/start p%d" % product)
        await w.press_data(ANNA, "buy:%d:1" % product)
        w.pay.invoices["PR1"].update(status="PAID", test=True)  # a test payment for a real order
        await w.tick()
        assert w.order(1)["status"] == "pending"
        w.pay.invoices["PR1"].update(test=False, amount="0.50", paidWith="stars")  # another amount
        await w.tick()
        assert (w.order(1)["status"], w.order(1)["reason"]) == ("review", "amount")
        assert "does not match" in w.text(SELLER) and "K1" not in str(w.tg.chats[ANNA])
        await w.say(BORIS, "/start o1")
        for data in ("o:1", "item:1", "check:1", "cancel:1", "ao:1", "done:1", "refund!:1:1", "e:1"):
            await w.press_data(BORIS, data)
        assert "K1" not in str(w.tg.chats[BORIS]) and "Order #1" not in str(w.tg.chats[BORIS])
        assert w.order(1)["status"] == "review"


@story
async def test_bad_quantities_and_too_many_orders(tmp_path):
    async with world(tmp_path) as w:
        product = await w.add("Service", "10", kind="Service", delivery=None)
        await w.say(ANNA, "/start")
        for qty in (0, -5, 999):
            await w.press_data(ANNA, "buy:%d:%d" % (product, qty))
        assert w.order() is None
        for _ in range(5):
            await w.press_data(ANNA, "buy:%d:1" % product)
        assert w.store.unpaid_count(ANNA) == 3 and "several unpaid orders" in w.text(ANNA)


@story
async def test_expired_order_returns_stock_and_late_money_still_counts(tmp_path):
    async with world(tmp_path) as w:
        product = await w.add("Mug", "8", "1", kind="Physical goods", delivery=None)
        await w.order_goods(ANNA, product)
        w.pay.invoices["PR1"].update(status="EXPIRED", expiresAt=w.pay.at(-5))
        await w.tick()
        assert w.order(1)["status"] == "expired" and "time to pay is over" in w.text(ANNA)
        assert w.store.product(product)["stock"] == 1
        await w.order_goods(BORIS, product)  # Boris takes the last one
        w.store.update_order(1, expires_at=int(time.time()) - 600)
        w.pay.pay("PR1")
        w.pay.pay("PR2")
        await w.tick()
        assert (w.order(1)["status"], w.order(1)["reason"], w.order(2)["status"]) == ("review", "stock", "paid")
        assert "The seller will check" in w.text(ANNA)
        assert w.store.product(product)["stock"] == 0


@story
async def test_stock_is_not_lost_if_the_bot_stops_halfway(tmp_path):
    async with world(tmp_path) as w:
        product = await w.add("Key", "5", "K1")
        order = w.store.create_order(ANNA, product, 1, "USD", "", False)
        await w.tick()
        assert w.store.product(product)["left"] == 0  # still being created
        w.store.update_order(order["id"], created_at=int(time.time()) - 700)
        await w.tick()
        assert w.store.product(product)["left"] == 1 and w.order()["status"] == "cancelled"


@story
async def test_cancel(tmp_path):
    async with world(tmp_path) as w:
        product = await w.add("Mug", "8", "1", kind="Physical goods", delivery=None)
        await w.order_goods(ANNA, product)
        await w.press(ANNA, "Cancel")
        assert w.pay.invoices["PR1"]["status"] == "CANCELLED" and w.store.product(product)["stock"] == 1
        await w.order_goods(ANNA, product)
        w.pay.pay("PR2")  # paid a second before pressing Cancel
        await w.press(ANNA, "Cancel")
        assert w.order(2)["status"] == "paid" and w.store.product(product)["stock"] == 0


@story
async def test_new_accounts_are_held_and_can_be_refunded(tmp_path):
    async with world(tmp_path) as w:
        product = await w.add("Key", "5", "K1\nK2")
        w.pay.risk = "high"
        for code in ("PR1", "PR2"):
            await w.say(ANNA, "/start p%d" % product)
            await w.press(ANNA, "Buy")
            w.pay.pay(code, "stars")
            await w.tick()
        assert "K1" not in str(w.tg.chats[ANNA]) and "very new" in w.text(SELLER)
        await w.press_data(SELLER, "done:1")
        await w.press(SELLER, "No message")
        assert "<code>K1</code>" in str(w.tg.chats[ANNA]) and w.order(1)["status"] == "done"
        for w.pay.fail_refund, words in (("REFUNDS_DISABLED", "Turn them on"), ("INVOICE_NOT_PAID", "outside wallet")):
            await w.press_data(SELLER, "refund!:2:0")
            assert words in w.text(SELLER) and w.order(2)["status"] == "review"
            assert "HTTP" not in w.text(SELLER)
        w.pay.fail_refund = None
        await w.press_data(SELLER, "refund!:2:0")
        assert w.pay.refunds == [("refund", "PR2", {})] and w.order(2)["status"] == "refunded"
        assert "money has been returned" in w.text(ANNA) and w.store.product(product)["left"] == 1


@story
async def test_files_and_broken_files(tmp_path):
    async with world(tmp_path) as w:
        product = await w.add("E-book", "3", {"document": {"file_id": "FILE", "file_unique_id": "u"}}, delivery="same file")
        for number, broken in ((1, False), (2, True)):
            w.tg.refuse_files = broken
            await w.say(ANNA, "/start p%d" % product)
            assert "+" not in [b["text"] for b in w.buttons(ANNA)]
            await w.press(ANNA, "Buy")
            w.pay.pay("PR%d" % number, "stars")
            await w.tick()
        files = [m["document"]["file_id"] for m in w.tg.chats[ANNA].values() if m.get("document")]
        assert files == ["FILE"]
        assert (w.order(1)["status"], w.order(2)["status"], w.order(2)["reason"]) == ("done", "review", "content")


@story
async def test_keys_from_a_file(tmp_path):
    async with world(tmp_path) as w:
        w.tg.files["keys.txt"] = "\ufeffone\r\ntwo\r\n".encode()
        product = await w.add("Key", "1", {"document": {"file_id": "keys.txt", "file_unique_id": "u", "file_size": 10}})
        assert w.store.product(product)["left"] == 2


@story
async def test_blocked_bot_and_unreachable_services(tmp_path):
    async with world(tmp_path) as w:
        product = await w.add("Key", "5", "K1")
        await w.say(ANNA, "/start p%d" % product)
        w.pay.fail_create = "Bad amount"
        await w.press(ANNA, "Buy")
        assert "Could not create the invoice" in w.text(ANNA) and "Bad amount" in w.text(SELLER)
        assert w.store.product(product)["left"] == 1
        w.pay.fail_create = None
        await w.press_data(ANNA, "buy:%d:1" % product)
        w.pay.down = True
        await w.tick()
        await w.press(ANNA, "I've paid")
        assert "not answering" in w.tg.alerts[-1]
        w.pay.down = False
        w.pay.pay("PR1", "stars")
        w.tg.blocked.add(ANNA)
        await w.tick()
        assert w.order()["status"] == "paid" and "has blocked the bot" in w.text(SELLER)
        w.tg.blocked.clear()
        await w.press_data(ANNA, "item:%d" % w.order()["id"])
        assert "K1" in w.text(ANNA) and w.order()["status"] == "done"


@story
async def test_webhook(tmp_path):
    async with world(tmp_path) as w:
        product = await w.add("Key", "5", "K1")
        await w.say(ANNA, "/start p%d" % product)
        await w.press(ANNA, "Buy")
        runner = web.AppRunner(w.shop.web_app())
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        url = "http://127.0.0.1:%d/oropay/webhook" % site._server.sockets[0].getsockname()[1]
        w.pay.pay("PR1", "stars")
        body = json.dumps({"event": "invoice.paid", "invoice": w.pay.invoices["PR1"]}).encode()
        stamp = str(int(time.time() * 1000))
        async with ClientSession() as http:
            async def send(secret):
                headers = {"x-cxc-timestamp": stamp, "x-cxc-signature": sign_webhook(secret, stamp, body)}
                return (await http.post(url, data=body, headers=headers)).status
            assert await send("wrong") == 401 and w.order()["status"] == "pending"
            assert await asyncio.gather(send(SECRET), send(SECRET), send(SECRET)) == [200, 200, 200]
        await w.settle_down()
        assert str(w.tg.chats[ANNA]).count("K1") == 1 and w.order()["status"] == "done"
        await runner.cleanup()


@story
async def test_seller_edits_products_and_texts(tmp_path):
    async with world(tmp_path) as w:
        product = await w.add("Mug", "8", "5", kind="Physical goods", delivery=None, category="Home")
        await w.press(SELLER, "Price")
        await w.say(SELLER, "abc")
        assert "does not look like a price" in w.text(SELLER)
        await w.say(SELLER, "9.5")
        assert w.store.product(product)["price"] == 950
        await w.press(SELLER, "Photo")
        await w.say(SELLER, photo=[{"file_id": "PHOTO", "file_unique_id": "u", "width": 1, "height": 1}])
        await w.press(SELLER, "Description")
        await w.say(SELLER, "/start")  # a command in the middle of a question is still a command
        assert "Welcome" in w.text(SELLER) and w.store.product(product)["description"] == ""
        await w.say(ANNA, "/start p%d" % product)
        assert w.last(ANNA)["photo"][0]["file_id"] == "PHOTO"
        card = w.last(ANNA)["message_id"]
        await w.press(ANNA, "+")
        assert w.last(ANNA)["message_id"] == card and "$19.00" in str(w.last(ANNA))  # edited in place, does not jump
        await w.press(ANNA, "Back")
        assert "Home" in w.text(ANNA)
        await w.press_data(SELLER, "hide:%d:1" % product)
        await w.press_data(ANNA, "buy:%d:1" % product)
        assert w.order() is None
        await w.press_data(SELLER, "welcome")
        await w.say(SELLER, "Hello & <welcome>")
        await w.press_data(SELLER, "support")
        await w.say(SELLER, "javascript:alert(1)")
        assert w.store.get("support") == ""
        await w.say(SELLER, "@my_shop")
        await w.say(ANNA, "/start")
        assert "Hello &amp; &lt;welcome&gt;" in w.text(ANNA) and w.buttons(ANNA)[-1]["url"] == "https://t.me/my_shop"
        await w.press_data(SELLER, "del!:%d" % product)
        assert w.store.product(product) is None


@story
async def test_ten_languages_from_start_to_payment(tmp_path):
    async with world(tmp_path) as w:
        product = await w.add("Key", "5", "\n".join("K%d" % i for i in range(20)))
        for number, lang in enumerate(TEXTS, 1):
            user = 1000 + number
            await w.say(user, "/start", lang=lang)
            await w.press_data(user, "p:%d:1" % product, lang=lang)
            await w.press(user, t(lang, "btn_buy", price="$5.00"), lang=lang)
            assert w.buttons(user)[0]["text"] == t(lang, "btn_pay_stars", n=385)
            w.pay.pay("PR%d" % number, "stars")
        await w.tick()
        assert w.store.waiting_count() == 0 and w.store.sales(0) == {"n": len(TEXTS), "total": 500 * len(TEXTS)}


@pytest.mark.parametrize("lang", sorted(TEXTS))
def test_locale_is_complete(lang):
    def fields(text):
        return sorted(f for _, f, _, _ in string.Formatter().parse(text) if f)
    assert TEXTS[lang].keys() == TEXTS["en"].keys()
    for key, text in TEXTS[lang].items():
        assert fields(text) == fields(TEXTS["en"][key]), key


def test_small_things():
    assert (pick("pt-br"), pick("ja"), pick(None)) == ("pt", "en", "en")
    assert (money(5, "USD"), money(123456, "UAH")) == ("$0.05", "1234.56 ₴")
