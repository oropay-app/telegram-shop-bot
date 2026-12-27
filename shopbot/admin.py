"""The seller's side: products, orders, sales and settings, all inside Telegram."""

import re
import time
from typing import Any

from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError
from aiogram.filters import Command, Filter
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message, TelegramObject
from aiogram.utils.callback_answer import CallbackAnswer

from .i18n import money, t
from .screens import alert, numbers, page_of, pager, show
from .shop import Row, Shop, buttons

MAX_TITLE, MAX_DESCRIPTION, MAX_TEXT, MAX_KEY, MAX_NOTE = 64, 700, 3000, 300, 800
MAX_KEYS_FILE = 1024 * 1024
MAX_PRICE = 1_000_000_00


class IsAdmin(Filter):
    async def __call__(self, event: TelegramObject, shop: Shop) -> bool:
        return shop.is_admin(event.from_user.id)


router = Router()
NOT_COMMAND = ~F.text.startswith("/")  # /start in the middle of a question is still a command
router.message.filter(F.chat.type == ChatType.PRIVATE, IsAdmin())
router.callback_query.filter(IsAdmin())


class Edit(StatesGroup):
    """One question at a time. The data holds the product being filled in:
    a new one (no id yet, "queue" = what is left to ask) or an existing one (id)."""

    value = State()


class Ask(StatesGroup):
    note = State()
    welcome = State()
    support = State()


# ── main screen ──

@router.message(Command("admin"))
@router.callback_query(F.data == "admin")
async def panel(event: Message | CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    await state.clear()
    live = shop.store.live
    text = t(lang, "a_panel", products=len(shop.store.products(only_active=False)), waiting=shop.store.waiting_count(),
             mode=t(lang, "mode_live" if live else "mode_test"))
    await show(event, text, buttons(
        [(t(lang, "btn_add"), "add"), (t(lang, "btn_products"), "products:0")],
        [(t(lang, "btn_all_orders"), "aorders"), (t(lang, "btn_stats"), "stats")],
        [(t(lang, "btn_welcome"), "welcome"), (t(lang, "btn_set_support"), "support")],
        [(t(lang, "btn_go_test" if live else "btn_go_live"), "live:%d" % (not live))],
        [(t(lang, "btn_view_shop"), "home")],
    ))


@router.callback_query(F.data.startswith("live:"))
async def switch_live(call: CallbackQuery, callback_answer: CallbackAnswer, state: FSMContext, shop: Shop, lang: str) -> None:
    live = numbers(call.data)[0] == 1
    shop.store.set("live", "1" if live else "0")
    alert(callback_answer, t(lang, "now_live" if live else "now_test"))
    await panel(call, state, shop, lang)


@router.callback_query(F.data == "stats")
async def stats(call: CallbackQuery, shop: Shop, lang: str) -> None:
    now = int(time.time())
    lines = [t(lang, "a_stats"), ""]
    for key, since in (("s_day", now - 86400), ("s_week", now - 7 * 86400), ("s_month", now - 30 * 86400), ("s_all", 0)):
        s = shop.store.sales(since)
        lines.append("%s: <b>%s</b> (%d)" % (t(lang, key), money(s["total"], shop.cfg.currency), s["n"]))
    await show(call, "\n".join(lines), buttons([(t(lang, "btn_back"), "admin")]))


# ── adding and editing a product ──

QUESTIONS = {
    "title": "q_title", "price": "q_price", "description": "q_description", "photo": "q_photo",
    "category": "q_category", "keys": "q_keys", "text": "q_text", "file": "q_file", "stock": "q_stock",
}
CAN_SKIP = {"description", "photo", "category", "stock"}


@router.callback_query(F.data == "add")
async def add(call: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.clear()
    await show(call, t(lang, "q_kind"), buttons(
        [(t(lang, "kind_digital"), "kind:digital")],
        [(t(lang, "kind_goods"), "kind:goods")],
        [(t(lang, "kind_service"), "kind:service")],
        [(t(lang, "btn_back"), "admin")],
    ))


@router.callback_query(F.data.startswith("kind:"))
async def add_kind(call: CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    kind = call.data[5:]
    if kind == "digital":
        await show(call, t(lang, "q_delivery"), buttons(
            [(t(lang, "delivery_keys"), "delivery:keys")],
            [(t(lang, "delivery_text"), "delivery:text")],
            [(t(lang, "delivery_file"), "delivery:file")],
            [(t(lang, "btn_back"), "add")],
        ))
        return
    queue = ["title", "price", "description", "photo", "category"] + (["stock"] if kind == "goods" else [])
    await ask(call, state, shop, lang, {"new": {"kind": kind, "delivery": "manual"}, "queue": queue})


@router.callback_query(F.data.startswith("delivery:"))
async def add_delivery(call: CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    delivery = call.data[9:]
    queue = ["title", "price", "description", "photo", "category", delivery]
    await ask(call, state, shop, lang, {"new": {"kind": "digital", "delivery": delivery}, "queue": queue})


async def ask(event: Message | CallbackQuery, state: FSMContext, shop: Shop, lang: str, data: dict[str, Any]) -> None:
    """Ask the first question of the queue, or finish."""
    if not data["queue"]:
        await finish(event, state, shop, lang, data)
        return
    what = data["queue"][0]
    await state.set_state(Edit.value)
    await state.set_data(data)
    rows = []
    if what == "category":
        rows = [[(c["title"], "setcat:%d" % c["id"])] for c in shop.store.categories(only_active=False)[:20]]
    await show(event, t(lang, QUESTIONS[what], currency=shop.cfg.currency, n=MAX_TITLE), buttons(
        *rows,
        what in CAN_SKIP and [(t(lang, "btn_skip"), "skip")],
        [(t(lang, "btn_cancel"), "e:%d" % data["id"] if "id" in data else "admin")],
    ))


def read_lines(text: str) -> list[str]:
    return [line for line in (x.strip() for x in text.splitlines()) if line]


async def read_answer(what: str, message: Message, shop: Shop, lang: str) -> dict[str, Any] | str:
    """The product fields made of the seller's message, or a text about what is wrong with it."""
    text = (message.text or "").strip()
    if what == "photo":
        return {"photo": message.photo[-1].file_id} if message.photo else t(lang, "q_photo")
    if what == "file":
        for kind in ("document", "video", "audio"):
            media = getattr(message, kind)
            if media:
                return {"file_id": media.file_id, "file_type": kind}
        return {"file_id": message.photo[-1].file_id, "file_type": "photo"} if message.photo else t(lang, "q_file")
    if what == "keys" and message.document:
        if (message.document.file_size or 0) > MAX_KEYS_FILE:
            return t(lang, "bad_keys_file")
        data = await message.bot.download(message.document)
        try:
            text = data.read().decode("utf-8-sig")
        except UnicodeDecodeError:
            return t(lang, "bad_keys_file")
    if not text:
        return t(lang, "need_text")
    if what == "keys":
        lines = read_lines(text)
        if any(len(line) > MAX_KEY for line in lines):
            return t(lang, "too_long", n=MAX_KEY)
        return {"keys": lines} if lines else t(lang, "need_text")
    if what == "price":
        if not re.fullmatch(r"\d{1,7}([.,]\d{1,2})?", text):
            return t(lang, "bad_price")
        whole, _, part = text.replace(",", ".").partition(".")
        price = int(whole) * 100 + int((part + "00")[:2])
        return {"price": price} if 0 < price <= MAX_PRICE else t(lang, "bad_price")
    if what == "stock":
        return {"stock": int(text)} if re.fullmatch(r"\d{1,6}", text) else t(lang, "bad_number")
    limit = {"title": MAX_TITLE, "category": MAX_TITLE, "description": MAX_DESCRIPTION, "text": MAX_TEXT}[what]
    if len(text) > limit:
        return t(lang, "too_long", n=limit)
    if what == "title":
        text = " ".join(text.split())
    if what == "category":
        return {"category_id": shop.store.category(" ".join(text.split()))}
    return {"content" if what == "text" else what: text}


@router.message(Edit.value, NOT_COMMAND)
async def answer(message: Message, state: FSMContext, shop: Shop, lang: str) -> None:
    data = await state.get_data()
    result = await read_answer(data["queue"][0], message, shop, lang)
    if isinstance(result, str):
        await message.answer(result)
        return
    await next_question(message, state, shop, lang, result)


@router.callback_query(Edit.value, F.data == "skip")
async def skip(call: CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    what = (await state.get_data())["queue"][0]
    empty = {
        "description": {"description": ""}, "photo": {"photo": None}, "category": {"category_id": None}, "stock": {"stock": None},
    }
    if what in empty:
        await next_question(call, state, shop, lang, empty[what])


@router.callback_query(Edit.value, F.data.startswith("setcat:"))
async def pick_category(call: CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    if (await state.get_data())["queue"][0] == "category":
        await next_question(call, state, shop, lang, {"category_id": numbers(call.data)[0]})


async def next_question(event: Message | CallbackQuery, state: FSMContext, shop: Shop, lang: str, result: Row) -> None:
    data = await state.get_data()
    data["new"].update(result)
    data["queue"].pop(0)
    await ask(event, state, shop, lang, data)


async def finish(event: Message | CallbackQuery, state: FSMContext, shop: Shop, lang: str, data: dict[str, Any]) -> None:
    await state.clear()
    fields = data["new"]
    keys: list[str] | None = fields.pop("keys", None)
    product_id = data.get("id")
    if product_id is None:
        product_id = shop.store.add_product(**fields)
    elif fields:
        shop.store.edit_product(product_id, **fields)
    done = t(lang, "saved")
    if keys is not None:
        added = shop.store.add_keys(product_id, keys)
        done = t(lang, "keys_added", n=added, skipped=len(keys) - added)
    await product_card(event, shop, lang, product_id, done)


# ── products ──

@router.callback_query(F.data.startswith("products:"))
async def products(call: CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    await state.clear()
    items = shop.store.products(only_active=False)
    part, page = page_of(items, numbers(call.data)[0])
    rows = [
        [("%s%s · %s" % ("" if p["active"] else "🚫 ", p["title"], money(p["price"], shop.cfg.currency)), "e:%d" % p["id"])]
        for p in part
    ]
    await show(call, t(lang, "a_products" if items else "no_products"), buttons(
        *rows, pager(lang, len(items), page, "products:"),
        [(t(lang, "btn_add"), "add")], [(t(lang, "btn_back"), "admin")],
    ))


@router.callback_query(F.data.startswith("e:"))
async def product_button(call: CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    await state.clear()
    await product_card(call, shop, lang, numbers(call.data)[0])


async def product_card(event: Message | CallbackQuery, shop: Shop, lang: str, product_id: int, note: str = "") -> None:
    p = shop.store.product(product_id)
    if not p:
        return
    pid = p["id"]
    lines = [note, ""] if note else []
    lines += [
        "<b>%s</b> — %s" % (t(lang, "plain", text=p["title"]), money(p["price"], shop.cfg.currency)),
        t(lang, "kind_" + p["kind"]),
    ]
    if p["category"]:
        lines.append("📁 " + t(lang, "plain", text=p["category"]))
    lines.append(t(lang, "left", n="∞" if p["left"] is None else p["left"]))
    if not p["active"]:
        lines.append(t(lang, "a_hidden"))
    lines += ["", t(lang, "a_link", link="https://t.me/%s?start=p%d" % (shop.username, pid))]
    stock = {"keys": "keys", "text": "text", "file": "file"}.get(p["delivery"], "stock")
    await show(event, "\n".join(lines), buttons(
        [(t(lang, "btn_title"), "edit:%d:title" % pid), (t(lang, "btn_price"), "edit:%d:price" % pid)],
        [(t(lang, "btn_description"), "edit:%d:description" % pid), (t(lang, "btn_photo"), "edit:%d:photo" % pid)],
        [(t(lang, "btn_category"), "edit:%d:category" % pid)]
        + ([(t(lang, "btn_" + stock), "edit:%d:%s" % (pid, stock))] if p["kind"] != "service" else []),
        [(t(lang, "btn_hide" if p["active"] else "btn_unhide"), "hide:%d:%d" % (pid, p["active"])),
         (t(lang, "btn_delete"), "del:%d" % pid)],
        [(t(lang, "btn_products"), "products:0"), (t(lang, "btn_admin"), "admin")],
    ))


@router.callback_query(F.data.startswith("edit:"))
async def edit(call: CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    _, product_id, what = call.data.split(":")
    if what in QUESTIONS and shop.store.product(int(product_id)):
        await ask(call, state, shop, lang, {"id": int(product_id), "new": {}, "queue": [what]})


@router.callback_query(F.data.startswith("hide:"))
async def hide(call: CallbackQuery, shop: Shop, lang: str) -> None:
    product_id, active = numbers(call.data)
    shop.store.edit_product(product_id, active=int(not active))
    await product_card(call, shop, lang, product_id)


@router.callback_query(F.data.startswith("del:"))
async def delete(call: CallbackQuery, shop: Shop, lang: str) -> None:
    p = shop.store.product(numbers(call.data)[0])
    if p:
        await show(call, t(lang, "ask_delete", title=p["title"]), buttons(
            [(t(lang, "btn_yes_delete"), "del!:%d" % p["id"]), (t(lang, "btn_cancel"), "e:%d" % p["id"])],
        ))


@router.callback_query(F.data.startswith("del!:"))
async def delete_now(call: CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    shop.store.edit_product(numbers(call.data)[0], deleted=1, active=0)
    await panel(call, state, shop, lang)


# ── orders ──

@router.callback_query(F.data == "aorders")
async def orders(call: CallbackQuery, shop: Shop, lang: str) -> None:
    items = shop.store.orders_for_seller()
    icons = {"paid": "🟡", "review": "⚠️", "done": "✅"}
    await show(call, t(lang, "a_orders" if items else "a_no_orders"), buttons(
        *[[("%s #%d · %s · %s" % (icons[o["status"]], o["id"], o["title"], money(o["amount"], o["currency"])), "ao:%d" % o["id"])]
          for o in items],
        [(t(lang, "btn_back"), "admin")],
    ))


@router.callback_query(F.data.startswith("ao:"))
async def order_button(call: CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    await state.clear()
    order = shop.store.order(numbers(call.data)[0])
    if order:
        await show(call, *shop.order_screen(order, lang))


@router.callback_query(F.data.startswith("done:"))
async def ask_note(call: CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    order = shop.store.order(numbers(call.data)[0])
    if not order or order["status"] not in ("paid", "review"):
        return
    await state.set_state(Ask.note)
    await state.set_data({"order": order["id"]})
    await show(call, t(lang, "q_note", id=order["id"]), buttons(
        [(t(lang, "btn_no_note"), "nonote")], [(t(lang, "btn_cancel"), "ao:%d" % order["id"])],
    ))


@router.callback_query(Ask.note, F.data == "nonote")
async def complete_silent(call: CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    await complete(call, state, shop, lang, "")


@router.message(Ask.note, NOT_COMMAND)
async def complete_note(message: Message, state: FSMContext, shop: Shop, lang: str) -> None:
    note = (message.text or "").strip()
    if not note or len(note) > MAX_NOTE:
        await message.answer(t(lang, "too_long", n=MAX_NOTE) if note else t(lang, "need_text"))
        return
    await complete(message, state, shop, lang, note)


async def complete(event: Message | CallbackQuery, state: FSMContext, shop: Shop, lang: str, note: str) -> None:
    order = shop.store.order((await state.get_data())["order"])
    await state.clear()
    if order["status"] not in ("paid", "review"):
        return
    back = buttons([(t(lang, "btn_open_order"), "ao:%d" % order["id"])])
    try:
        sent = await shop.complete(order, note)
    except TelegramAPIError as e:
        await show(event, t(lang, "a_not_sent", error=e.message), back)
        return
    await show(event, t(lang, "a_sent" if sent else "a_reason_stock", id=order["id"]), back)


@router.callback_query(F.data.startswith("refund:"))
async def ask_refund(call: CallbackQuery, shop: Shop, lang: str) -> None:
    order = shop.store.order(numbers(call.data)[0])
    if order:
        await show(call, t(lang, "ask_refund", id=order["id"], price=money(order["charged"], order["currency"])), buttons(
            *refund_buttons(lang, order), [(t(lang, "btn_back"), "ao:%d" % order["id"])]))


def refund_buttons(lang: str, order: Row) -> list:
    return [[(t(lang, "btn_yes_refund"), "refund!:%d:0" % order["id"])],
            [(t(lang, "btn_refunded"), "refund!:%d:1" % order["id"])]]


@router.callback_query(F.data.startswith("refund!:"))
async def refund(call: CallbackQuery, shop: Shop, lang: str) -> None:
    order_id, by_hand = numbers(call.data)
    order = shop.store.order(order_id)
    if not order or order["status"] not in ("paid", "review", "done"):
        return
    error = await shop.refund(order, bool(by_hand), lang)
    if error:
        await show(call, error, buttons(
            *refund_buttons(lang, order), [(t(lang, "btn_back"), "ao:%d" % order_id)]))
        return
    await show(call, *shop.order_screen(shop.store.order(order_id), lang))


# ── texts ──

@router.callback_query(F.data.in_({"welcome", "support"}))
async def ask_text(call: CallbackQuery, state: FSMContext, lang: str) -> None:
    await state.set_state(Ask.welcome if call.data == "welcome" else Ask.support)
    await show(call, t(lang, "q_" + call.data), buttons(
        [(t(lang, "btn_default"), "default:" + call.data)], [(t(lang, "btn_cancel"), "admin")],
    ))


@router.callback_query(F.data.startswith("default:"))
async def default_text(call: CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    shop.store.set("welcome" if call.data == "default:welcome" else "support", "")
    await panel(call, state, shop, lang)


@router.message(Ask.welcome, NOT_COMMAND)
async def set_welcome(message: Message, state: FSMContext, shop: Shop, lang: str) -> None:
    text = (message.text or "").strip()
    if not text or len(text) > MAX_DESCRIPTION:
        await message.answer(t(lang, "too_long", n=MAX_DESCRIPTION) if text else t(lang, "need_text"))
        return
    shop.store.set("welcome", text)
    await panel(message, state, shop, lang)


@router.message(Ask.support, NOT_COMMAND)
async def set_support(message: Message, state: FSMContext, shop: Shop, lang: str) -> None:
    name = re.fullmatch(r"(?:@|(?:https://)?t\.me/)([A-Za-z]\w{3,31})/?", (message.text or "").strip())
    if not name:
        await message.answer(t(lang, "q_support"))
        return
    shop.store.set("support", "https://t.me/" + name[1])
    await panel(message, state, shop, lang)
