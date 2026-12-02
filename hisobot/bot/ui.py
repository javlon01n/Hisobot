from html import escape as esc

from aiogram.exceptions import TelegramBadRequest
from aiogram.filters.callback_data import CallbackData
from aiogram.types import (
    CallbackQuery, InlineKeyboardButton, InlineKeyboardMarkup, KeyboardButton, Message,
    ReplyKeyboardMarkup,
)

PAGE = 10


class Cb(CallbackData, prefix="h"):
    do: str
    shop: int = 0
    id: int = 0
    arg: str = ""


def btn(text: str, do: str, shop: int = 0, id: int = 0, arg: str = "") -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=Cb(do=do, shop=shop, id=id, arg=arg).pack())


def kb(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(inline_keyboard=[r for r in rows if r])


CONTACT_KB = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="📱 Рақамни улашиш", request_contact=True)]],
    resize_keyboard=True, one_time_keyboard=True,
)


async def show(event: Message | CallbackQuery, text: str, markup=None) -> None:
    """Tugmada eski xabarni yangilaydi, matnda yangisini yuboradi."""
    if isinstance(event, Message):
        await event.answer(text, reply_markup=markup)
        return
    try:
        await event.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            await event.message.answer(text, reply_markup=markup)
    await event.answer()


def page_row(do: str, shop: int, page: int, total: int) -> list[InlineKeyboardButton]:
    row = []
    if page > 0:
        row.append(btn("◀️", do, shop, page - 1))
    if (page + 1) * PAGE < total:
        row.append(btn("▶️", do, shop, page + 1))
    return row


__all__ = ["CONTACT_KB", "Cb", "PAGE", "btn", "esc", "kb", "page_row", "show"]
