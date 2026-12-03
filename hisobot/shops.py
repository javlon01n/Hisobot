"""Do'kon, admin va hamkor bilan amallar. Huquq chaqiruvchi tomonda tekshiriladi."""
import calendar
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from .access import TARIFFS, TRIAL_DAYS, Denied, check_member_limit, check_partner_limit
from .config import today
from .models import Audit, Member, MemberName, Partner, Role, Shop, ShopPayment, User
from .money import InputError, fmt_som

ROLE_NAMES = {Role.main: "Бош админ", Role.admin: "Админ", Role.cashier: "Кассир"}


def clean_name(text: str, limit: int = 100) -> str:
    s = " ".join(text.split())
    if not s or len(s) > limit:
        raise InputError(f"Ном 1–{limit} белгидан иборат бўлсин")
    return s


def audit(s: AsyncSession, shop_id: int, user: User, text: str) -> None:
    s.add(Audit(shop_id=shop_id, user_name=user.name, text=text[:400]))


def add_months(d: date, n: int) -> date:
    y, m = divmod(d.month - 1 + n, 12)
    y, m = d.year + y, m + 1
    return date(y, m, min(d.day, calendar.monthrange(y, m)[1]))


async def lock_shop(s: AsyncSession, shop_id: int) -> Shop:
    """Bir vaqtdagi yozuvlar navbatga turadi (PostgreSQL da)."""
    return await s.scalar(select(Shop).where(Shop.id == shop_id).with_for_update())


async def open_shop(s: AsyncSession, owner: User, name: str, phone: str, tariff: str) -> Shop:
    if tariff not in TARIFFS:
        raise Denied("Бундай тариф йўқ")
    shop = Shop(name=clean_name(name), tariff=tariff,
                paid_until=today() + timedelta(days=TRIAL_DAYS))
    s.add(shop)
    await s.flush()
    s.add(Member(shop_id=shop.id, phone=phone, role=Role.main))
    audit(s, shop.id, owner, f"Дўкон очилди, бош админ {phone}")
    return shop


async def pay_subscription(s: AsyncSession, owner: User, shop: Shop, months: int, amount: int) -> None:
    if not 1 <= months <= 24:
        raise InputError("Ой сони 1 дан 24 гача бўлсин")
    shop.paid_until = add_months(max(shop.paid_until, today()), months)
    s.add(ShopPayment(shop_id=shop.id, amount=amount, months=months))
    audit(s, shop.id, owner, f"Обуна: {months} ой, {fmt_som(amount)}")


async def last_payment(s: AsyncSession, shop: Shop) -> ShopPayment | None:
    """Bekor qilsa bo'ladigan oxirgi to'lov. Bekor qilish manfiy yozuv bo'lib qo'shiladi."""
    p = await s.scalar(select(ShopPayment).where(ShopPayment.shop_id == shop.id)
                       .order_by(ShopPayment.id.desc()).limit(1))
    return p if p and p.months > 0 else None


async def undo_payment(s: AsyncSession, owner: User, shop: Shop, payment_id: int) -> None:
    await lock_shop(s, shop.id)
    p = await last_payment(s, shop)
    if not p or p.id != payment_id:
        raise InputError("Бу тўлов аввал бекор қилинган ёки охиргиси эмас")
    shop.paid_until = add_months(shop.paid_until, -p.months)
    s.add(ShopPayment(shop_id=shop.id, amount=-p.amount, months=-p.months))
    audit(s, shop.id, owner, f"Обуна тўлови бекор қилинди: {fmt_som(p.amount)}")


async def add_member(s: AsyncSession, user: User, shop: Shop, phone: str, role: Role,
                     name: str = "") -> Member:
    if role == Role.main:
        raise Denied("Бош админ битта бўлади")
    await lock_shop(s, shop.id)
    m = await s.scalar(select(Member).where(Member.shop_id == shop.id, Member.phone == phone))
    if m and m.active:
        raise InputError("Бу рақам админлар орасида бор")
    await check_member_limit(s, shop)
    if m:
        m.active, m.role = True, role
    else:
        m = Member(shop_id=shop.id, phone=phone, role=role)
        s.add(m)
    await s.flush()
    audit(s, shop.id, user, f"{ROLE_NAMES[role]} қўшилди: {name} {phone}")
    await _set_name(s, m, name)
    return m


async def _set_name(s: AsyncSession, m: Member, name: str) -> None:
    if name:
        await s.merge(MemberName(member_id=m.id, name=clean_name(name)))
        await s.flush()
    await s.refresh(m, ["name"])


async def rename_member(s: AsyncSession, user: User, shop: Shop, member_id: int, name: str) -> Member:
    m = await member(s, shop.id, member_id)
    old, name = m.name, clean_name(name)
    await _set_name(s, m, name)
    audit(s, shop.id, user, f"Админ исми: {old or m.phone} ўрнига {name}")
    return m


async def member(s: AsyncSession, shop_id: int, member_id: int) -> Member:
    m = await s.scalar(select(Member).where(Member.id == member_id, Member.shop_id == shop_id, Member.active))
    if not m:
        raise Denied("Админ топилмади")
    return m


async def remove_member(s: AsyncSession, user: User, shop: Shop, member_id: int) -> None:
    m = await s.scalar(select(Member).where(Member.id == member_id, Member.shop_id == shop.id))
    if not m or m.role == Role.main:
        raise Denied("Бу админни олиб ташлаб бўлмайди")
    m.active = False
    audit(s, shop.id, user, f"Админ олиб ташланди: {m.name or ''} {m.phone}")


async def members(s: AsyncSession, shop_id: int) -> list[Member]:
    q = select(Member).where(Member.shop_id == shop_id, Member.active).order_by(Member.id)
    return list(await s.scalars(q))


async def add_partner(
    s: AsyncSession, user: User, shop: Shop, name: str, phone: str | None, opening: int
) -> Partner:
    await lock_shop(s, shop.id)
    await check_partner_limit(s, shop)
    if phone and await s.scalar(
        select(Partner.id).where(Partner.shop_id == shop.id, Partner.phone == phone)
    ):
        raise InputError("Бу рақам бошқа ҳамкорга ёзилган")
    p = Partner(shop_id=shop.id, name=clean_name(name), phone=phone, opening=opening)
    s.add(p)
    await s.flush()
    audit(s, shop.id, user, f"Ҳамкор қўшилди: {p.name}")
    return p


WALK_IN = "Оддий харидор"


async def partner_by_name(s: AsyncSession, shop_id: int, name: str) -> Partner | None:
    # SQLite kirill harfida katta-kichikni ajratmasdan solishtira olmaydi, shuning uchun Python da.
    rows = await s.scalars(select(Partner).where(Partner.shop_id == shop_id))
    return next((p for p in rows if p.name.casefold() == name.casefold()), None)


async def walk_in(s: AsyncSession, user: User, shop: Shop) -> Partner:
    """Nomi yozilmaydigan, kelib-ketuvchi xaridorlar uchun bitta umumiy hisob."""
    return await partner_by_name(s, shop.id, WALK_IN) or await add_partner(s, user, shop, WALK_IN, None, 0)


async def rename_partner(s: AsyncSession, user: User, p: Partner, name: str) -> None:
    name = clean_name(name)
    await lock_shop(s, p.shop_id)
    other = await partner_by_name(s, p.shop_id, name)
    if other and other.id != p.id:
        raise InputError("Бу номли ҳамкор бор. Бошқа ном ёзинг")
    audit(s, p.shop_id, user, f"Ҳамкор номи: {p.name} ўрнига {name}")
    p.name = name


async def set_opening(s: AsyncSession, user: User, p: Partner, opening: int) -> None:
    await lock_shop(s, p.shop_id)
    audit(s, p.shop_id, user, f"{p.name} эски қарзи: {fmt_som(p.opening)} ўрнига {fmt_som(opening)}")
    p.opening = opening


async def registered(s: AsyncSession, phone: str | None) -> User | None:
    return await s.scalar(select(User).where(User.phone == phone)) if phone else None


async def set_partner_phone(s: AsyncSession, user: User, p: Partner, phone: str) -> None:
    await lock_shop(s, p.shop_id)
    if await s.scalar(select(Partner.id).where(
        Partner.shop_id == p.shop_id, Partner.phone == phone, Partner.id != p.id
    )):
        raise InputError("Бу рақам бошқа ҳамкорга ёзилган")
    audit(s, p.shop_id, user, f"{p.name} рақами: {p.phone or 'йўқ'} ўрнига {phone}")
    p.phone = phone


async def change_main(s: AsyncSession, owner: User, shop: Shop, phone: str) -> str:
    """Yangi bosh admin. Eskisining ruxsati yopiladi, uning raqami qaytariladi."""
    await lock_shop(s, shop.id)
    old = await s.scalar(select(Member).where(
        Member.shop_id == shop.id, Member.role == Role.main, Member.active))
    if old and old.phone == phone:
        raise InputError("Бу рақам шундоқ ҳам бош админ")
    new = await s.scalar(select(Member).where(Member.shop_id == shop.id, Member.phone == phone))
    old_phone = ""
    if old:
        old_phone = old.phone
        # Roli ham tushiriladi: keyin qayta qo'shilsa, yana bosh admin bo'lib qolmaydi.
        old.active, old.role = False, Role.admin
    if new:
        new.active, new.role = True, Role.main
    else:
        s.add(Member(shop_id=shop.id, phone=phone, role=Role.main))
    await s.flush()
    audit(s, shop.id, owner, f"Бош админ алмашди: {old_phone or 'йўқ'} ўрнига {phone}")
    return old_phone
