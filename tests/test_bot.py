"""Bot haqiqiy Telegramsiz, boshidan oxirigacha tekshiriladi."""
import re
from datetime import datetime
from itertools import count

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import AnswerCallbackQuery, DeleteMessage, EditMessageText, GetMe, SendMessage
from aiogram.types import CallbackQuery, Chat, Contact, Message, Update, User as TgUser
from sqlalchemy import func, select

from hisobot.bot.app import build
from hisobot.bot.phone import SKIP
from hisobot.bot.ui import Cb, btn, kb
from hisobot.db import connect, create_tables
from hisobot.shops import add_months
from hisobot.models import Member, Partner, Shop, ShopPayment, User

OWNER, MAIN, HELPER, CLIENT, STRANGER = 1, 2, 3, 4, 5
PHONES = {MAIN: "+998900000002", HELPER: "+998900000003", CLIENT: "+998900000004",
          STRANGER: "+998900000005"}
ids = count(1)


class Fake(BaseSession):
    def __init__(self):
        super().__init__()
        self.sent = []

    async def close(self):
        pass

    async def stream_content(self, *a, **k):
        yield b""

    async def make_request(self, bot, method, timeout=None):
        if isinstance(method, GetMe):
            return TgUser(id=42, is_bot=True, first_name="b", username="hisob_bot")
        self.sent.append(method)
        if isinstance(method, (SendMessage, EditMessageText)):
            return msg(method.chat_id, method.text)
        return True


def msg(chat, text=None, chat_type="private", **k):
    return Message(message_id=next(ids), date=datetime.now(), chat=Chat(id=chat, type=chat_type),
                   from_user=TgUser(id=chat if chat > 0 else STRANGER, is_bot=False, first_name=f"u{chat}"),
                   text=text, **k)


def flat(text):
    """Alohida qatordagi summani so'ziga qo'shadi, tekshirish oson bo'lsin."""
    return re.sub(r":\n<b>([^<]*)</b>", r": \1", text)


class Client:
    def __init__(self, dp, bot, sessions):
        self.dp, self.bot, self.sessions = dp, bot, sessions

    async def _feed(self, **k):
        self.bot.session.sent.clear()
        await self.dp.feed_update(self.bot, Update(update_id=next(ids), **k))
        return "\n".join(
            flat(m.text) for m in self.bot.session.sent
            if isinstance(m, (SendMessage, EditMessageText, AnswerCallbackQuery)) and m.text)

    async def say(self, who, text):
        return await self._feed(message=msg(who, text))

    async def phone(self, who, number):
        out = await self.say(who, number)
        assert "Рақам тўғрими?" in out
        return await self.press(who, "phok", arg=number)

    async def press(self, who, do, shop=0, id=0, arg=""):
        return await self._feed(callback_query=CallbackQuery(
            id=str(next(ids)), chat_instance="1", message=msg(who, "x"),
            from_user=TgUser(id=who, is_bot=False, first_name=f"u{who}"),
            data=Cb(do=do, shop=shop, id=id, arg=arg).pack()))

    async def contact(self, who, phone=None, owner=None):
        return await self._feed(message=msg(who, contact=Contact(
            phone_number=(phone or PHONES[who]).lstrip("+"), first_name="x", user_id=owner or who)))

    async def scalar(self, q):
        async with self.sessions() as s:
            return await s.scalar(q)


@pytest.fixture
async def t(tmp_path):
    engine, sessions = connect(f"sqlite+aiosqlite:///{tmp_path}/t.db")
    await create_tables(engine)
    bot = Bot("42:TEST", session=Fake())
    yield Client(build(sessions, {OWNER}), bot, sessions)
    await engine.dispose()


async def open_shop(t, name="Гўшт", phone=PHONES[MAIN], tariff="medium"):
    await t.press(OWNER, "onew")
    await t.say(OWNER, name)
    await t.phone(OWNER, phone)
    assert "очилди" in await t.press(OWNER, "onewt", arg=tariff)
    return await t.scalar(select(Shop.id).where(Shop.name == name))


async def add_partner(t, shop, phone=PHONES[CLIENT], name="Қассоб <Сардор>"):
    await t.press(MAIN, "pnew", shop)
    assert "телефон рақамини" in await t.say(MAIN, name)  # ismi yozilishi bilan saqlanadi
    assert "Ҳисоб тенг" in await t.say(MAIN, SKIP)
    pid = await t.scalar(select(func.max(Partner.id)))
    await t.press(MAIN, "popen", shop, pid)
    await t.press(MAIN, "pside", arg="-")
    await t.say(MAIN, "2 000 600")
    await t.press(MAIN, "pphone", shop, pid)
    return await t.phone(MAIN, phone)


async def test_full_path(t):
    shop = await open_shop(t)
    assert "улашинг" in await t.say(MAIN, "/start shop")
    assert "Бош админ" in await t.contact(MAIN)
    out = await add_partner(t, shop)
    assert "Мен қарздорман: 2 000 600 сўм" in out
    assert "&lt;Сардор&gt;" in out
    assert "Сизга қарзмиз: 2 000 600 сўм" in await t.contact(CLIENT)


async def test_foreign_contact_is_refused(t):
    await open_shop(t)
    assert "Фақат ўз рақамингизни" in await t.contact(STRANGER, PHONES[MAIN], owner=MAIN)
    assert await t.scalar(select(User.phone).where(User.telegram_id == STRANGER)) is None


async def test_group_chat_is_ignored(t):
    out = await t._feed(message=msg(-100, "/start", chat_type="supergroup"))
    assert out == ""


async def test_stranger_cannot_use_buttons(t):
    shop = await open_shop(t)
    await t.contact(MAIN)
    await add_partner(t, shop)
    await t.contact(STRANGER)
    pid = await t.scalar(select(Partner.id))
    for do, sh, i in (("sh", shop, 0), ("pl", shop, 0), ("p", shop, pid), ("ml", shop, 0),
                      ("cl", 0, pid), ("pnew", shop, 0), ("mnew", shop, 0)):
        assert "рухсатингиз йўқ" in await t.press(STRANGER, do, sh, i)
    for do in ("own", "onew", "oshop", "oact", "opay"):
        assert "эскирган" in await t.press(STRANGER, do, shop)


async def test_admin_added_then_removed(t):
    shop = await open_shop(t)
    await t.contact(MAIN)
    await t.press(MAIN, "mnew", shop)
    await t.say(MAIN, "Алишер")
    await t.phone(MAIN, PHONES[HELPER])
    await t.press(MAIN, "mrole", arg="cashier")
    assert "Кассир" in await t.contact(HELPER)
    assert "рухсатингиз йўқ" in await t.press(HELPER, "pnew", shop)
    assert "рухсатингиз йўқ" in await t.press(HELPER, "ml", shop)
    mid = await t.scalar(select(Member.id).where(Member.phone == PHONES[HELPER]))
    await t.press(MAIN, "mdel2", shop, mid)
    assert "рухсатингиз йўқ" in await t.press(HELPER, "sh", shop)


async def test_small_tariff_has_one_admin(t):
    shop = await open_shop(t, tariff="small")
    await t.contact(MAIN)
    await t.press(MAIN, "mnew", shop)
    await t.say(MAIN, "Алишер")
    await t.phone(MAIN, PHONES[HELPER])
    assert "Тарифингизда 1" in await t.press(MAIN, "mrole", arg="admin")


async def test_same_phone_twice_is_refused(t):
    shop = await open_shop(t)
    await t.contact(MAIN)
    await add_partner(t, shop)
    assert "бошқа ҳамкорга" in await add_partner(t, shop, name="Қандчи")


async def test_owner_payment_and_stop(t):
    shop = await open_shop(t)
    before = await t.scalar(select(Shop.paid_until))
    await t.press(OWNER, "opay", shop)
    out = await t.say(OWNER, "Orqa son lahim 1kg narhi 145000 so'm")
    assert "Сонни тушунмадим" in out and "фақат обуна" in out
    assert "савдо эмас" in await t.say(OWNER, "100000")
    assert await t.scalar(select(Shop.paid_until)) == before  # tasdiqsiz yozilmaydi
    assert "эскирган" in await t.press(OWNER, "opay2", shop, arg="999")
    out = await t.press(OWNER, "opay2", shop, arg="10000000")
    assert "эскирган" in await t.press(OWNER, "opay2", shop, arg="10000000")
    after = await t.scalar(select(Shop.paid_until))
    # Oy soni so'ralmaydi: sana avtomatik, muddat eski muddat ustiga 1 oyga uzayadi.
    assert after == add_months(before, 1)
    assert "100 000 сўм" in out and f"{before:%d.%m.%Y} → <b>{after:%d.%m.%Y}" in out
    await t.press(OWNER, "oact", shop, arg="0")
    await t.press(OWNER, "oact", shop, arg="0")
    await t.contact(MAIN)
    assert "Обуна муддати" in await t.press(MAIN, "pnew", shop)


async def test_owner_does_not_see_shop_books(t):
    shop = await open_shop(t)
    assert "рухсатингиз йўқ" in await t.press(OWNER, "sh", shop)


async def test_two_accounts_ask_to_choose(t):
    a = await open_shop(t)
    b = await open_shop(t, "Қанд")
    await t.contact(MAIN)
    assert "Танланг" in await t.say(MAIN, "/start")
    assert a != b


async def swap(t, shop, phone):
    await t.press(OWNER, "oswap", shop)
    await t.say(OWNER, phone)
    return await t.press(OWNER, "oswap2", shop, arg=phone)


async def test_change_main_admin(t):
    shop = await open_shop(t)
    await t.contact(MAIN)
    await t.contact(HELPER)
    out = await swap(t, shop, PHONES[HELPER])
    assert "Янги бош админ" in out and "кира олмайсиз" in out
    assert "рухсатингиз йўқ" in await t.press(MAIN, "sh", shop)
    assert "Бош админ" in await t.press(HELPER, "sh", shop)
    assert PHONES[HELPER] in await t.press(OWNER, "oshop", shop)
    # Eski bosh admin qayta qo'shilsa, oddiy rol oladi; qaytarib almashtirsa ham bo'ladi.
    await t.press(HELPER, "mnew", shop)
    await t.say(HELPER, "Алишер")
    await t.phone(HELPER, PHONES[MAIN])
    await t.press(HELPER, "mrole", arg="cashier")
    assert "рухсатингиз йўқ" in await t.press(MAIN, "ml", shop)
    await swap(t, shop, PHONES[MAIN])
    assert "Админлар" in await t.press(MAIN, "ml", shop)
    assert "рухсатингиз йўқ" in await t.press(HELPER, "sh", shop)


async def test_change_main_is_guarded(t):
    a = await open_shop(t)
    b = await open_shop(t, "Қанд", PHONES[CLIENT])
    await t.contact(STRANGER)
    for do in ("oswap", "oswap2"):
        assert "эскирган" in await t.press(STRANGER, do, a)
    await t.press(OWNER, "oswap", a)
    await t.say(OWNER, PHONES[HELPER])
    assert "эскирган" in await t.press(OWNER, "oswap2", b, arg=PHONES[HELPER])
    assert "шундоқ ҳам" in await swap(t, a, PHONES[MAIN])


async def test_own_number_by_button(t):
    """Egasi bosh admin sifatida o'z raqamini bitta tugma bilan yuboradi."""
    await t.press(OWNER, "onew")
    await t.say(OWNER, "Гўшт")
    keyboard = [m.reply_markup.keyboard for m in t.bot.session.sent if isinstance(m, SendMessage)][0]
    assert keyboard[0][0].request_contact
    assert "Рақам тўғрими?" in await t.contact(OWNER, "+998900000001")
    await t.press(OWNER, "phok", arg="+998900000001")
    assert "очилди" in await t.press(OWNER, "onewt", arg="small")
    assert "Бош админ" in await t.press(OWNER, "sh", await t.scalar(select(Shop.id)))


async def test_contact_card_of_another_person(t):
    """Telefon kitobidan yuborilgan kontakt hamkor bo'ladi, yuboruvchining raqami bo'lib qolmaydi."""
    shop = await open_shop(t)
    await t.contact(MAIN)
    await t.press(MAIN, "pnew", shop)
    assert PHONES[CLIENT] in await t.contact(MAIN, PHONES[CLIENT], owner=CLIENT)
    assert await t.scalar(select(Partner.phone)) == PHONES[CLIENT]
    assert await t.scalar(select(User.phone).where(User.telegram_id == MAIN)) == PHONES[MAIN]


async def test_phone_can_be_corrected_or_cancelled(t):
    shop = await open_shop(t)
    await t.contact(MAIN)
    await t.press(MAIN, "pnew", shop)
    await t.say(MAIN, "Қассоб")
    await t.say(MAIN, SKIP)
    pid = await t.scalar(select(Partner.id))
    await t.press(MAIN, "pphone", shop, pid)
    await t.say(MAIN, PHONES[HELPER])
    assert "юборинг" in await t.press(MAIN, "phno")
    await t.say(MAIN, PHONES[CLIENT])
    assert "эскирган" in await t.press(MAIN, "phok", arg=PHONES[HELPER])
    assert PHONES[CLIENT] in await t.press(MAIN, "phok", arg=PHONES[CLIENT])
    await t.press(MAIN, "mnew", shop)
    await t.say(MAIN, "Алишер")
    assert "Бекор қилинди" in await t.say(MAIN, "❌ Бекор қилиш")
    await t.press(MAIN, "mnew", shop)
    await t.say(MAIN, "Алишер")
    assert "давлат коди" in await t.say(MAIN, "010-1234-5678")


async def test_start_always_returns_home(t):
    """Yarim qolgan savoldan keyin /start bosh sahifani ochadi, summa deb o'qilmaydi."""
    shop = await open_shop(t)
    before = await t.scalar(select(Shop.paid_until))
    ask = await t.press(OWNER, "opay", shop)
    assert "Обуна тўлови" in ask and "Гўшт" in ask
    for do in ("opay", "oswap"):
        await t.press(OWNER, do, shop)
        assert "Платформа" in await t.say(OWNER, "/start")
        assert "Тушунмадим" in await t.say(OWNER, "100000")
    assert await t.scalar(select(Shop.paid_until)) == before


def deleted(t):
    return [m.message_id for m in t.bot.session.sent if isinstance(m, DeleteMessage)]


async def test_question_disappears_after_answer(t):
    await t.press(OWNER, "onew")
    await t.say(OWNER, "Гўшт")
    assert len(deleted(t)) == 1  # nom savoli
    await t.say(OWNER, "xato raqam")
    assert not deleted(t)  # xato javobda savol joyida qoladi
    await t.say(OWNER, PHONES[MAIN])
    assert len(deleted(t)) == 1


async def test_menu_is_hidden_while_asking_phone(t):
    shop = await open_shop(t)
    await t.press(OWNER, "oswap", shop)
    assert len(deleted(t)) == 1
    await t.press(OWNER, "opay", shop)
    assert any(isinstance(m, EditMessageText) for m in t.bot.session.sent)


def test_long_labels_get_their_own_row():
    rows = kb([btn("⬅️ Орқага узун", "a"), btn("Б", "b")], [btn("Ҳа", "a"), btn("Йўқ", "b")]).inline_keyboard
    assert [len(r) for r in rows] == [1, 1, 2]


async def test_owner_can_undo_payment(t):
    shop = await open_shop(t)
    before = await t.scalar(select(Shop.paid_until))
    assert "йўқ" in await t.press(OWNER, "oundo", shop)
    await t.press(OWNER, "opay", shop)
    await t.say(OWNER, "145000")
    await t.press(OWNER, "opay2", shop, arg="14500000")
    assert "145 000" in await t.press(OWNER, "oundo", shop)
    pay = await t.scalar(select(ShopPayment.id))
    assert "Жами тўлаган: 0 сўм" in await t.press(OWNER, "oundo2", shop, pay)
    assert await t.scalar(select(Shop.paid_until)) == before
    assert "аввал бекор" in await t.press(OWNER, "oundo2", shop, pay)
    assert await t.scalar(select(Shop.paid_until)) == before


async def test_owner_with_shop_starts_in_shop(t):
    shop = await open_shop(t, phone="+998900000001")
    await t.contact(OWNER, "+998900000001")
    out = await t.say(OWNER, "/start")
    assert "Бош админ" in out and "Платформа" not in out
    labels = [b.text for m in t.bot.session.sent for row in m.reply_markup.inline_keyboard for b in row]
    assert any("Харид бўлими" in x for x in labels) and any("чиқим" in x for x in labels)
    assert "Платформа" in await t.say(OWNER, "/platforma")
    assert "Тушунмадим" in await t.say(STRANGER, "/platforma")
    assert shop


async def test_sale_from_menu_with_new_partner_and_product(t):
    """Menyudan boshlab: yangi hamkor, yangi tovar, miqdor, narx, saqlash."""
    shop = await open_shop(t)
    await t.contact(MAIN)
    assert "Кимга сотдингиз?" in await t.press(MAIN, "go", shop, arg="sale")
    await t.press(MAIN, "pnew", shop, arg="sale")
    await t.say(MAIN, "Сардор")
    assert "Қайси товар?" in await t.say(MAIN, SKIP)
    assert "Нимада ўлчанади" in await t.say(MAIN, "Орқа сон лаҳм")
    assert "Қанча?" in await t.press(MAIN, "dunit", arg="кг")
    assert "нархи қанча" in await t.say(MAIN, "1")
    assert "145 000 сўм" in await t.say(MAIN, "145000")
    assert "У қарздор: 145 000 сўм" in await t.press(MAIN, "dsave")
    pid = await t.scalar(select(Partner.id))
    await t.press(MAIN, "dnew", shop, pid, "sale")
    assert "Қанча?" in await t.say(MAIN, "орқа СОН лаҳм")  # ro'yxatdagi tovar topiladi


async def test_go_is_guarded(t):
    shop = await open_shop(t)
    await t.contact(STRANGER)
    assert "рухсатингиз йўқ" in await t.press(STRANGER, "go", shop, arg="sale")
