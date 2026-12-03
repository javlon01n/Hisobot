"""Platforma egasi: do'konlar va obuna. Do'kon ichki hisobi bu yerda ko'rinmaydi."""
from aiogram import F, Router
from aiogram.exceptions import TelegramAPIError
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import CallbackQuery, Message
from sqlalchemy import func, select

from ..access import TARIFFS, Denied, can_write
from ..config import local, now
from ..models import Member, Role, Shop, ShopPayment
from ..money import InputError, fmt_som, parse_money
from ..shops import audit, change_main, clean_name, last_payment, open_shop, pay_subscription, registered, undo_payment
from . import phone
from .ui import PAGE, Cb, btn, esc, invite_text, kb, page_row, share, show


MAIN_PHONE = "Бош админнинг телефон рақамини юборинг."


class New(StatesGroup):
    name = State()
    phone = State()
    tariff = State()
    pay = State()
    swap = State()


async def panel(event, s, page: int = 0) -> None:
    total = await s.scalar(select(func.count(Shop.id)))
    shops = list(await s.scalars(select(Shop).order_by(Shop.name).offset(page * PAGE).limit(PAGE)))
    rows = [[btn(f"{'🟢' if can_write(x) else '🔴'} {x.name}", "oshop", x.id)] for x in shops]
    await show(event, f"👑 <b>Платформа</b>: дўконлар обунаси\nДўконлар: {total}\n\nБу ерда савдо ёзилмайди. Савдо учун /start босинг.", kb(
        *rows, page_row("olist", 0, page, total),
        [btn("➕ Янги дўкон", "onew")], [btn("🏪 Савдога ўтиш", "home")],
    ))


async def get_shop(s, shop_id: int) -> Shop:
    shop = await s.get(Shop, shop_id)
    if not shop:
        raise Denied("Дўкон топилмади")
    return shop


async def card(event, s, shop_id: int) -> None:
    x = await get_shop(s, shop_id)
    phone = await s.scalar(select(Member.phone).where(Member.shop_id == x.id, Member.role == Role.main, Member.active))
    paid = await s.scalar(select(func.coalesce(func.sum(ShopPayment.amount), 0))
                          .where(ShopPayment.shop_id == x.id))
    status = "Тўхтатилган" if not x.active else ("Ишлаяпти" if can_write(x) else "Муддати тугаган")
    me = await event.bot.me()
    await show(event, (
        f"🏪 <b>{esc(x.name)}</b>\nБош админ: {phone}\nТариф: {TARIFFS[x.tariff].title}\n"
        f"Муддат: {x.paid_until:%d.%m.%Y}\nҲолати: {status}\n\nЖами тўлаган:\n<b>{fmt_som(int(paid))}</b>"
    ), kb(
        [btn("💳 Обуна тўлови", "opay", x.id), btn("📦 Тариф", "otar", x.id)],
        [btn("⏸ Тўхтатиш" if x.active else "▶️ Ёқиш", "oact", x.id, arg="0" if x.active else "1")],
        [btn("↩️ Охирги тўловни бекор қилиш", "oundo", x.id)] if await last_payment(s, x) else [],
        [share("📨 Админга ҳавола юбориш", me.username, "shop", invite_text(x.name))]
        if phone and not await registered(s, phone) else [],
        [btn("👤 Бош админни алмаштириш", "oswap", x.id)],
        [btn("⬅️ Орқага", "own")],
    ))


def tariff_rows(do: str, shop: int = 0):
    return [[btn(t.title, do, shop, arg=k)] for k, t in TARIFFS.items()]


async def only_owner(event, is_owner: bool) -> bool:
    return is_owner


def make() -> Router:
    r = Router()
    for o in (r.message, r.callback_query):
        o.filter(only_owner)

    @r.callback_query(Cb.filter(F.do.in_({"own", "olist"})))
    async def listing(c: CallbackQuery, callback_data: Cb, s, state: FSMContext):
        await state.clear()
        await panel(c, s, callback_data.id)

    @r.callback_query(Cb.filter(F.do == "oshop"))
    async def one(c: CallbackQuery, callback_data: Cb, s, state: FSMContext):
        await state.clear()
        await card(c, s, callback_data.shop)

    @r.callback_query(Cb.filter(F.do == "onew"))
    async def new(c: CallbackQuery, state: FSMContext):
        await state.set_state(New.name)
        await show(c, "Дўкон номини ёзинг:", kb([btn("Бекор қилиш", "own")]))

    @r.message(New.name, F.text)
    async def name(m: Message, state: FSMContext):
        await state.update_data(name=clean_name(m.text))
        await state.set_state(New.phone)
        await phone.ask(m, MAIN_PHONE)

    async def new_phone(event, number, s, user, state: FSMContext):
        await state.update_data(phone=number)
        await state.set_state(New.tariff)
        await show(event, "Тарифни танланг:", kb(*tariff_rows("onewt")))

    phone.step(r, New.phone, MAIN_PHONE, new_phone)

    @r.callback_query(New.tariff, Cb.filter(F.do == "onewt"))
    async def create(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        d = await state.get_data()
        # Tugma ikki marta bosilsa ham bitta do'kon ochiladi.
        await state.clear()
        shop = await open_shop(s, user, d["name"], d["phone"], callback_data.arg)
        await s.commit()
        me = await c.bot.me()
        await show(c, (
            f"✅ <b>{esc(shop.name)}</b> очилди. Синов муддати: {shop.paid_until:%d.%m.%Y} гача.\n\n"
            "Пастдаги тугмани босиб, ҳаволани бош админга юборинг. У рақамини тасдиқласа, иш панели очилади."
        ), kb([share("📨 Админга ҳавола юбориш", me.username, "shop", invite_text(shop.name))],
              [btn("🏪 Дўкон", "oshop", shop.id)], [btn("⬅️ Орқага", "own")]))

    @r.callback_query(Cb.filter(F.do == "oact"))
    async def toggle(c: CallbackQuery, callback_data: Cb, s, user):
        x = await get_shop(s, callback_data.shop)
        # Kerakli holat tugmada yozilgan: ikki marta bosilsa ham natija bir xil.
        x.active = callback_data.arg == "1"
        audit(s, x.id, user, "Дўкон ёқилди" if x.active else "Дўкон тўхтатилди")
        await s.commit()
        await card(c, s, x.id)

    @r.callback_query(Cb.filter(F.do == "otar"))
    async def tariff(c: CallbackQuery, callback_data: Cb):
        await show(c, "Янги тарифни танланг:", kb(
            *tariff_rows("otset", callback_data.shop), [btn("⬅️ Орқага", "oshop", callback_data.shop)]))

    @r.callback_query(Cb.filter(F.do == "otset"))
    async def set_tariff(c: CallbackQuery, callback_data: Cb, s, user):
        x = await get_shop(s, callback_data.shop)
        if callback_data.arg not in TARIFFS:
            raise Denied("Бундай тариф йўқ")
        x.tariff = callback_data.arg
        audit(s, x.id, user, f"Тариф: {TARIFFS[x.tariff].title}")
        await s.commit()
        await card(c, s, x.id)

    @r.callback_query(Cb.filter(F.do == "opay"))
    async def pay(c: CallbackQuery, callback_data: Cb, s, state: FSMContext):
        x = await get_shop(s, callback_data.shop)
        await state.set_state(New.pay)
        await state.update_data(shop=x.id)
        await show(
            c, f"💳 <b>Обуна тўлови</b>: {esc(x.name)}\n\n"
            "Дўкон тўлаган суммани ёзинг. Масалан: <b>100000</b>",
            kb([btn("Бекор қилиш", "oshop", x.id)]))

    @r.message(New.pay, F.text)
    async def ask_pay(m: Message, s, state: FSMContext):
        try:
            amount = parse_money(m.text)
        except InputError as e:
            raise InputError(f"{e}\n\nБу ерга фақат обуна суммаси ёзилади. Товар сотиш учун /start босинг.")
        x = await get_shop(s, (await state.get_data())["shop"])
        await state.update_data(amount=amount)
        await show(m, f"💳 <b>Обуна тўлови</b>: {esc(x.name)}\n\nСумма:\n<b>{fmt_som(amount)}</b>\n\n"
                   "Бу савдо эмас, дўкон сизга тўлаган обуна пули. Тўғрими?",
                   kb([btn("✅ Ҳа, сақлаш", "opay2", x.id, arg=str(amount))],
                      [btn("❌ Бекор қилиш", "oshop", x.id)]))

    @r.callback_query(New.pay, Cb.filter(F.do == "opay2"))
    async def save_pay(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        d = await state.get_data()
        # Eskirgan tugma boshqa summa yoki boshqa do'konni saqlamaydi.
        if d.get("shop") != callback_data.shop or str(d.get("amount")) != callback_data.arg:
            raise InputError("Бу тугма эскирган")
        await state.clear()
        x = await get_shop(s, callback_data.shop)
        old = x.paid_until
        await pay_subscription(s, user, x, 1, d["amount"])
        await s.commit()
        await show(
            c, f"✅ Обуна тўлови ёзилди:\n<b>{fmt_som(d['amount'])}</b>\n\nСана: {local(now()):%d.%m.%Y %H:%M}\n"
            f"Муддат: {old:%d.%m.%Y} → <b>{x.paid_until:%d.%m.%Y}</b>",
            kb([btn("🏪 Дўкон", "oshop", x.id)]))

    @r.callback_query(Cb.filter(F.do == "oundo"))
    async def undo(c: CallbackQuery, callback_data: Cb, s):
        x = await get_shop(s, callback_data.shop)
        last = await last_payment(s, x)
        if not last:
            raise InputError("Бекор қиладиган тўлов йўқ")
        await show(c, f"Охирги обуна тўлови бекор қилинсинми?\n\n<b>{fmt_som(last.amount)}</b>\n"
                   f"{local(last.created_at):%d.%m.%Y %H:%M}\n\nМуддат {last.months} ойга қисқаради.", kb(
            [btn("Ҳа, бекор қилинсин", "oundo2", x.id, last.id)], [btn("Йўқ", "oshop", x.id)]))

    @r.callback_query(Cb.filter(F.do == "oundo2"))
    async def undo_yes(c: CallbackQuery, callback_data: Cb, s, user):
        x = await get_shop(s, callback_data.shop)
        await undo_payment(s, user, x, callback_data.id)
        await s.commit()
        await card(c, s, x.id)

    # --- bosh adminni almashtirish ---
    @r.callback_query(Cb.filter(F.do == "oswap"))
    async def swap(c: CallbackQuery, callback_data: Cb, s, state: FSMContext):
        await get_shop(s, callback_data.shop)
        await state.set_state(New.swap)
        await state.set_data({"shop": callback_data.shop})
        await phone.ask(c, "Янги бош админнинг телефон рақамини юборинг.")

    async def swap_phone(event, number, s, user, state: FSMContext):
        x = await get_shop(s, (await state.get_data())["shop"])
        await state.update_data(phone=number)
        await show(
            event,
            f"<b>{esc(x.name)}</b> дўконининг бош админи {number} бўлсинми? "
            "Эски бош админ бу дўконга кира олмай қолади.",
            kb([btn("✅ Ҳа, алмаштирилсин", "oswap2", x.id, arg=number)],
               [btn("✏️ Бошқа рақам", "oswap", x.id), btn("Йўқ", "oshop", x.id)]))

    # Bu yerda tasdiqlash savoli o'zida bor, alohida so'ralmaydi.
    phone.step(r, New.swap, "", swap_phone, confirm=False)

    @r.callback_query(New.swap, Cb.filter(F.do == "oswap2"))
    async def swap_save(c: CallbackQuery, callback_data: Cb, s, user, state: FSMContext):
        d = await state.get_data()
        # Eski tasdiq tugmasi boshqa do'konga ta'sir qilmaydi.
        if d["shop"] != callback_data.shop or d.get("phone") != callback_data.arg:
            raise Denied("Бу тугма эскирган")
        x = await get_shop(s, d["shop"])
        old_phone = await change_main(s, user, x, d["phone"])
        await state.clear()
        await s.commit()
        old = await registered(s, old_phone)
        if old:
            try:
                await c.bot.send_message(
                    old.telegram_id, f"🔔 {esc(x.name)}: бош админ алмаштирилди. Энди бу дўконга кира олмайсиз.")
            except TelegramAPIError:
                pass
        me = await c.bot.me()
        await show(c, f"✅ Янги бош админ: {d['phone']}\n\nУнга юборинг:\nhttps://t.me/{me.username}?start=shop",
                   kb([btn("🏪 Дўкон", "oshop", x.id)]))

    return r
