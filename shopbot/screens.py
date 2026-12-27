"""Small helpers shared by the buyer's and the seller's screens."""

from collections.abc import Sequence
from typing import Any

from aiogram.exceptions import TelegramBadRequest
from aiogram.types import CallbackQuery, InlineKeyboardMarkup, InputMediaPhoto, Message
from aiogram.utils.callback_answer import CallbackAnswer

from .i18n import t

PAGE = 8


async def show(
    event: Message | CallbackQuery, text: str, markup: InlineKeyboardMarkup | None = None,
    photo: str | None = None,
) -> Message:
    """Replace the current screen instead of filling the chat with messages."""
    if isinstance(event, Message):
        send = event.answer_photo(photo, caption=text, reply_markup=markup) if photo else event.answer(text, reply_markup=markup)
        return await send
    message = event.message
    if isinstance(message, Message) and (message.photo if photo else message.text):
        try:
            if photo:
                return await message.edit_media(InputMediaPhoto(media=photo, caption=text), reply_markup=markup)
            return await message.edit_text(text, reply_markup=markup)
        except TelegramBadRequest as e:
            if "not modified" in e.message:
                return message
    if isinstance(message, Message):
        try:
            await message.delete()
        except TelegramBadRequest:
            pass  # older than 48 hours: leave it
    chat = event.from_user.id
    if photo:
        return await event.bot.send_photo(chat, photo, caption=text, reply_markup=markup)
    return await event.bot.send_message(chat, text, reply_markup=markup)


def alert(answer: CallbackAnswer, text: str) -> None:
    """A pop-up in reply to the button; __main__ sends it when the handler is finished."""
    answer.text, answer.show_alert = text, True


def page_of(items: Sequence[Any], page: int) -> tuple[Sequence[Any], int]:
    last = max(0, (len(items) - 1) // PAGE)
    page = min(max(page, 0), last)
    return items[page * PAGE:(page + 1) * PAGE], page


def pager(lang: str, count: int, page: int, prefix: str) -> list[tuple[str, str]]:
    """‹ and › buttons; prefix gets the page number."""
    row = []
    if page > 0:
        row.append(("‹ " + t(lang, "btn_prev"), prefix + str(page - 1)))
    if (page + 1) * PAGE < count:
        row.append((t(lang, "btn_next") + " ›", prefix + str(page + 1)))
    return row


def numbers(data: str | None) -> list[int]:
    """"buy:12:3" -> [12, 3]"""
    return [int(x) for x in (data or "").split(":")[1:]]
