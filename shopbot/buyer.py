"""What a buyer sees: catalog, product, payment, orders."""


from aiogram import F, Router
from aiogram.enums import ChatType
from aiogram.filters import Command, CommandObject, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from aiogram.utils.callback_answer import CallbackAnswer
from oropay import OroPayError

from .i18n import money, t
from .screens import alert, numbers, page_of, pager, show
from .shop import Row, Shop, buttons

router = Router()
router.message.filter(F.chat.type == ChatType.PRIVATE)

MAX_QTY = 10
MAX_UNPAID = 3  # so that one person cannot put the whole stock on hold
MAX_ADDRESS = 500


class Buy(StatesGroup):
    address = State()


def can_buy(shop: Shop, user_id: int) -> bool:
    """In test mode nothing is charged, so only the owner may buy."""
    return shop.store.live or shop.is_admin(user_id)


@router.message(CommandStart())
async def start(message: Message, command: CommandObject, state: FSMContext, shop: Shop, lang: str) -> None:
    await state.clear()
    arg, user_id = command.args or "", message.from_user.id
    if arg.startswith("admin_"):
        if shop.claim(user_id, arg[6:]):
            await message.answer(t(lang, "a_welcome"), reply_markup=buttons([(t(lang, "btn_admin"), "admin")]))
            return
    elif arg[:1] == "p" and arg[1:].isdigit():
        await product(message, shop, lang, int(arg[1:]))
        return
    elif arg[:1] == "o" and arg[1:].isdigit():  # the "Back to the bot" button after payment
        order = shop.store.order(int(arg[1:]))
        if order and order["user_id"] == user_id:
            await order_card(message, shop, lang, order)
            return
    await home(message, shop, lang)


@router.callback_query(F.data == "home")
async def home_button(call: CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    await state.clear()
    await home(call, shop, lang)


async def home(event: Message | CallbackQuery, shop: Shop, lang: str) -> None:
    admin = shop.is_admin(event.from_user.id)
    if not can_buy(shop, event.from_user.id):
        await show(event, t(lang, "closed"))
        return
    text = shop.store.get("welcome")
    text = t(lang, "plain", text=text) if text else t(lang, "welcome", shop=shop.name)
    categories = shop.store.categories()
    products = shop.store.products()
    rows = []
    if categories and len(products) > 1:
        rows = [[(c["title"], "c:%d:0" % c["id"])] for c in categories]
        if any(p["category_id"] is None for p in products):
            rows.append([(t(lang, "other"), "c:0:0")])
    elif products:
        rows = product_rows(lang, products, 0, "all:", shop.cfg.currency)
    else:
        text += "\n\n" + t(lang, "empty")
    support = shop.store.get("support")
    await show(event, text, buttons(
        *rows,
        [(t(lang, "btn_orders"), "my")] + ([(t(lang, "btn_support"), support)] if support else []),
        admin and [(t(lang, "btn_admin"), "admin")],
    ))


def product_rows(lang: str, products: list, page: int, prefix: str, currency: str) -> list:
    part, page = page_of(products, page)
    rows = [
        [("%s · %s" % (p["title"], t(lang, "sold_out") if p["left"] == 0 else money(p["price"], currency)), "p:%d:1" % p["id"])]
        for p in part
    ]
    return rows + [pager(lang, len(products), page, prefix)]


@router.callback_query(F.data.startswith("all:") | F.data.startswith("c:"))
async def product_list(call: CallbackQuery, shop: Shop, lang: str) -> None:
    if not can_buy(shop, call.from_user.id):
        return await home(call, shop, lang)
    if call.data.startswith("all:"):
        products, page, prefix, title = shop.store.products(), numbers(call.data)[0], "all:", t(lang, "catalog")
    else:
        category, page = numbers(call.data)
        products, prefix = shop.store.products(category), "c:%d:" % category
        title = products[0]["category"] or t(lang, "other") if products else t(lang, "gone")
    await show(call, "<b>%s</b>" % t(lang, "plain", text=title), buttons(
        *product_rows(lang, products, page, prefix, shop.cfg.currency), [(t(lang, "btn_back"), "home")],
    ))


@router.callback_query(F.data.startswith("p:"))
async def product_button(call: CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    await state.clear()
    await product(call, shop, lang, *numbers(call.data))


async def product(event: Message | CallbackQuery, shop: Shop, lang: str, product_id: int, qty: int = 1) -> None:
    p = shop.store.product(product_id)
    if not p or not p["active"] or not can_buy(shop, event.from_user.id):
        await home(event, shop, lang)
        return
    most = min(MAX_QTY, MAX_QTY if p["left"] is None else p["left"])
    if p["delivery"] in ("text", "file"):
        most = 1  # everyone gets the same thing, there is no point in buying two
    qty = max(1, min(qty, most))
    lines = ["<b>%s</b>" % t(lang, "plain", text=p["title"])]
    if p["description"]:
        lines += ["", t(lang, "plain", text=p["description"])]
    lines += ["", t(lang, "price", price=money(p["price"], shop.cfg.currency))]
    if p["left"] is not None:
        lines.append(t(lang, "left", n=p["left"]) if p["left"] else t(lang, "sold_out"))
    amount = money(p["price"] * qty, shop.cfg.currency)
    await show(event, "\n".join(lines), buttons(
        most > 1 and [("−", "p:%d:%d" % (p["id"], max(1, qty - 1))), (str(qty), "p:%d:%d" % (p["id"], qty)),
                      ("+", "p:%d:%d" % (p["id"], min(most, qty + 1)))],
        most > 0 and [(t(lang, "btn_buy", price=amount), "buy:%d:%d" % (p["id"], qty))],
        [(t(lang, "btn_back"), "c:%d:0" % (p["category_id"] or 0) if shop.store.categories() else "home")],
    ), p["photo"])


@router.callback_query(F.data.startswith("buy:"))
async def buy(call: CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    product_id, qty = numbers(call.data)
    p = shop.store.product(product_id)
    if not p or not p["active"] or not can_buy(shop, call.from_user.id):
        return await home(call, shop, lang)
    if shop.store.unpaid_count(call.from_user.id) >= MAX_UNPAID:
        await show(call, t(lang, "too_many"), buttons([(t(lang, "btn_orders"), "my")]))
        return
    if p["kind"] == "goods":
        await state.set_state(Buy.address)
        await state.set_data({"product": product_id, "qty": qty})
        await show(call, t(lang, "ask_address"), buttons([(t(lang, "btn_cancel"), "p:%d:%d" % (product_id, qty))]))
        return
    await checkout(call, shop, lang, product_id, qty, "")


@router.message(Buy.address, ~F.text.startswith("/"))
async def address(message: Message, state: FSMContext, shop: Shop, lang: str) -> None:
    text = (message.text or "").strip()
    if not text:
        await message.answer(t(lang, "need_text"))
        return
    if len(text) > MAX_ADDRESS:
        await message.answer(t(lang, "too_long", n=MAX_ADDRESS))
        return
    data = await state.get_data()
    await state.clear()
    await checkout(message, shop, lang, data["product"], data["qty"], text)


async def checkout(event: Message | CallbackQuery, shop: Shop, lang: str, product_id: int, qty: int, where: str) -> None:
    back = buttons([(t(lang, "btn_back"), "p:%d:%d" % (product_id, qty))])
    if not can_buy(shop, event.from_user.id) or not 1 <= qty <= MAX_QTY:
        return await home(event, shop, lang)
    order = shop.store.create_order(
        event.from_user.id, product_id, qty, shop.cfg.currency, where, test=not shop.store.live)
    if not order:
        await show(event, t(lang, "gone"), buttons([(t(lang, "btn_back"), "home")]))
        return
    order = await shop.open_invoice(order)
    if not order:
        await show(event, t(lang, "pay_failed"), back)
        return
    text, markup = pay_screen(shop, order, lang)
    message = await show(event, text, markup)
    shop.store.update_order(order["id"], message_id=message.message_id)


def pay_screen(shop: Shop, order: Row, lang: str) -> tuple:
    if order["test"]:
        pay = [[(t(lang, "btn_pay_test"), order["checkout_url"])]]
    elif order["stars_url"]:
        pay = [[(t(lang, "btn_pay_stars", n=order["stars"]), order["stars_url"])]]
    else:
        pay = [[(t(lang, "btn_pay_any"), order["checkout_url"])], [(t(lang, "btn_pay_oropay"), order["pay_url"])]]
    price = "⭐ %d" % order["stars"] if order["stars"] else money(order["charged"], order["currency"])
    text = t(lang, "pay", id=order["id"], title=order["title"], qty=order["qty"], price=price)
    text += "\n\n" + t(lang, "pay_hint_digital" if order["kind"] == "digital" else "pay_hint")
    if order["test"]:
        text += "\n\n" + t(lang, "test_note")
    return text, buttons(
        *pay,
        [(t(lang, "btn_check"), "check:%d" % order["id"]), (t(lang, "btn_cancel_order"), "cancel:%d" % order["id"])],
    )


def own_order(call: CallbackQuery, shop: Shop) -> Row | None:
    order = shop.store.order(numbers(call.data)[0])
    return order if order and order["user_id"] == call.from_user.id else None


@router.callback_query(F.data.startswith("check:"))
async def check(call: CallbackQuery, callback_answer: CallbackAnswer, shop: Shop, lang: str) -> None:
    order = own_order(call, shop)
    if not order:
        return
    try:
        if order["status"] in ("pending", "expired"):
            await shop.refresh(order)
    except OroPayError:
        alert(callback_answer, t(lang, "try_later"))
        return
    if shop.store.order(order["id"])["status"] == "pending":
        alert(callback_answer, t(lang, "not_paid_yet"))


@router.callback_query(F.data.startswith("cancel:"))
async def cancel(call: CallbackQuery, callback_answer: CallbackAnswer, shop: Shop, lang: str) -> None:
    order = own_order(call, shop)
    if not order:
        return
    try:
        status = await shop.cancel(order) if order["status"] in ("new", "pending") else order["status"]
    except OroPayError:
        alert(callback_answer, t(lang, "try_later"))
        return
    if status == "cancelled":
        await show(call, t(lang, "order_cancelled", id=order["id"]), buttons([(t(lang, "catalog"), "home")]))


@router.message(Command("orders"))
@router.callback_query(F.data == "my")
async def my_orders(event: Message | CallbackQuery, state: FSMContext, shop: Shop, lang: str) -> None:
    await state.clear()
    orders = shop.store.orders_of(event.from_user.id)
    await show(event, t(lang, "my_orders" if orders else "no_orders"), buttons(
        *[[("#%d · %s · %s" % (o["id"], o["title"], t(lang, "st_" + o["status"])), "o:%d" % o["id"])] for o in orders],
        [(t(lang, "catalog"), "home")],
    ))


@router.callback_query(F.data.startswith("o:"))
async def my_order(call: CallbackQuery, shop: Shop, lang: str) -> None:
    order = own_order(call, shop)
    if order:
        await order_card(call, shop, lang, order)


async def order_card(event: Message | CallbackQuery, shop: Shop, lang: str, order: Row) -> None:
    if order["status"] == "pending":
        text, markup = pay_screen(shop, order, lang)
        message = await show(event, text, markup)
        shop.store.update_order(order["id"], message_id=message.message_id)
        return
    text = t(lang, "order_card", id=order["id"], title=order["title"], qty=order["qty"],
             price=money(order["charged"] or order["amount"], order["currency"]), status=t(lang, "st_" + order["status"]))
    if order["note"]:
        text += "\n\n" + t(lang, "from_seller", note=order["note"])
    has_item = order["kind"] == "digital" and order["status"] in ("paid", "done")
    support = shop.store.get("support")
    await show(event, text, buttons(
        has_item and [(t(lang, "btn_show_item"), "item:%d" % order["id"])],
        support and [(t(lang, "btn_support"), support)],
        [(t(lang, "btn_back"), "my")],
    ))


@router.callback_query(F.data.startswith("item:"))
async def show_item(call: CallbackQuery, shop: Shop, lang: str) -> None:
    order = own_order(call, shop)
    if order and order["kind"] == "digital" and order["status"] in ("paid", "done"):
        await shop.deliver(order)
