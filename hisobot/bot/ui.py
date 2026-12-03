from html import escape as esc
from urllib.parse import quote

from aiogram.exceptions import TelegramAPIError, TelegramBadRequest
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


def share(text: str, username: str, param: str, message: str) -> InlineKeyboardButton:
    """Telegramning «kimga yuboramiz» oynasini ochadigan tugma."""
    link = quote(f"https://t.me/{username}?start={param}", safe="")
    return InlineKeyboardButton(text=text, url=f"https://t.me/share/url?url={link}&text={quote(message, safe='')}")


def invite_text(shop: str, name: str | None = None) -> str:
    return (f"{name + ', с' if name else 'С'}из «{shop}» дўконида админсиз. Ҳаволани очинг, «Старт»ни босинг "
            "ва рақамингизни тугма билан тасдиқланг.")


# Yonma-yon tugmalar: telefonda yozuv qirqilmasligi uchun eng uzun yozuv.
FIT = {2: 9, 3: 6}


def kb(*rows: list[InlineKeyboardButton]) -> InlineKeyboardMarkup:
    """Yozuvi sig'maydigan yonma-yon tugmalarni alohida qatorlarga ajratadi."""
    out = []
    for r in rows:
        if len(r) > 1 and any(len(b.text) > FIT.get(len(r), 4) for b in r):
            out += [[b] for b in r]
        elif r:
            out.append(r)
    return InlineKeyboardMarkup(inline_keyboard=out)


CONTACT_KB = ReplyKeyboardMarkup(
    keyboard=[[KeyboardButton(text="📱 Рақамни улашиш", request_contact=True)]],
    resize_keyboard=True, one_time_keyboard=True,
)


def amount(text: str) -> str:
    """«Жами: 500 сўм» -> so'z bir qatorda, summa alohida qatorda qalin."""
    label, sep, value = text.rpartition(": ")
    return f"{label}:\n<b>{value}</b>" if sep else f"<b>{text}</b>"


LAST: dict[int, int] = {}  # chat -> botning oxirgi ekrani (xabar raqami)


async def drop(bot, chat: int, message_id: int) -> None:
    """Eski ekranni o'chiradi. 48 soatdan eski xabarni Telegram o'chirtirmaydi, bu xato emas."""
    try:
        await bot.delete_message(chat, message_id)
    except TelegramAPIError:
        pass


async def show(event: Message | CallbackQuery, text: str, markup=None) -> None:
    """Tugmada eski xabarni yangilaydi, matnda yangisini yuboradi."""
    if isinstance(event, Message):
        LAST[event.chat.id] = (await event.answer(text, reply_markup=markup)).message_id
        return
    LAST[event.message.chat.id] = event.message.message_id
    try:
        await event.message.edit_text(text, reply_markup=markup)
    except TelegramBadRequest as e:
        if "not modified" not in str(e):
            sent = await event.message.answer(text, reply_markup=markup)
            LAST[sent.chat.id] = sent.message_id
    await event.answer()


def page_row(do: str, shop: int, page: int, total: int, size: int = PAGE,
             arg: str = "") -> list[InlineKeyboardButton]:
    row = []
    if page > 0:
        row.append(btn("◀️", do, shop, page - 1, arg))
    if (page + 1) * size < total:
        row.append(btn("▶️", do, shop, page + 1, arg))
    return row


__all__ = ["CONTACT_KB", "Cb", "LAST", "PAGE", "amount", "btn", "drop", "esc", "invite_text", "kb", "page_row", "share", "show"]
