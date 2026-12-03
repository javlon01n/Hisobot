from datetime import date, datetime
from enum import StrEnum

from sqlalchemy import BigInteger, CheckConstraint, ForeignKey, String, UniqueConstraint, func, select
from sqlalchemy.orm import DeclarativeBase, Mapped, column_property, mapped_column, relationship

from .config import now


class Role(StrEnum):
    main = "main"
    admin = "admin"
    cashier = "cashier"


class Kind(StrEnum):
    purchase = "purchase"
    sale = "sale"
    pay_in = "pay_in"
    pay_out = "pay_out"
    return_in = "return_in"
    return_out = "return_out"
    # Pulsiz va tovarsiz yozuvlar: eski qarz va hisobni tuzatish.
    debt_up = "debt_up"
    debt_down = "debt_down"
    fix_up = "fix_up"
    fix_down = "fix_down"


class Base(DeclarativeBase):
    pass


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    telegram_id: Mapped[int] = mapped_column(BigInteger, unique=True)
    phone: Mapped[str | None] = mapped_column(String(20), unique=True)
    name: Mapped[str] = mapped_column(String(200))
    # Tanlangan panel: "owner", "shop:3" yoki "partner:12". Huquq har safar qayta tekshiriladi.
    context: Mapped[str | None] = mapped_column(String(40))


class Shop(Base):
    __tablename__ = "shops"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(120))
    requisites: Mapped[str | None] = mapped_column(String(500))
    tariff: Mapped[str] = mapped_column(String(20))
    paid_until: Mapped[date]
    active: Mapped[bool] = mapped_column(default=True)
    created_at: Mapped[datetime] = mapped_column(default=now)


class ShopZone(Base):
    """Do'kon tanlagan vaqt mintaqasi. Yozuv bo'lmasa, umumiy sozlama (TIMEZONE)."""
    __tablename__ = "shop_zones"
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), primary_key=True)
    zone: Mapped[str] = mapped_column(String(40))


Shop.zone = column_property(
    select(ShopZone.zone).where(ShopZone.shop_id == Shop.id).correlate_except(ShopZone).scalar_subquery(),
    expire_on_flush=False)


class ShopPayment(Base):
    """Do'konning platformaga to'lagan obunasi."""

    __tablename__ = "shop_payments"
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    amount: Mapped[int] = mapped_column(BigInteger)
    months: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(default=now)


class Member(Base):
    __tablename__ = "members"
    __table_args__ = (UniqueConstraint("shop_id", "phone"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    phone: Mapped[str] = mapped_column(String(20), index=True)
    role: Mapped[Role] = mapped_column(String(10))
    active: Mapped[bool] = mapped_column(default=True)


class MemberName(Base):
    """Bosh admin qo'ygan ism. Alohida jadval: ishlab turgan bazaga ustun qo'shish shart emas."""
    __tablename__ = "member_names"
    member_id: Mapped[int] = mapped_column(ForeignKey("members.id"), primary_key=True)
    name: Mapped[str] = mapped_column(String(100))


Member.name = column_property(
    select(MemberName.name).where(MemberName.member_id == Member.id).correlate_except(MemberName).scalar_subquery(),
    expire_on_flush=False)


class Partner(Base):
    __tablename__ = "partners"
    # Bitta raqam do'kon ichida bitta hamkorga tegishli: hisoblar aralashmaydi.
    __table_args__ = (UniqueConstraint("shop_id", "phone"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    phone: Mapped[str | None] = mapped_column(String(20), index=True)
    opening: Mapped[int] = mapped_column(BigInteger, default=0)
    created_at: Mapped[datetime] = mapped_column(default=now)


class PartnerSide(Base):
    """Hamkor turi: c - mijoz, s - ta'minotchi, b - ikkalasi."""
    __tablename__ = "partner_sides"
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id"), primary_key=True)
    side: Mapped[str] = mapped_column(String(1))


class Product(Base):
    __tablename__ = "products"
    __table_args__ = (UniqueConstraint("shop_id", "name"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    name: Mapped[str] = mapped_column(String(80))
    unit: Mapped[str] = mapped_column(String(10))


class ProductCost(Base):
    """Tannarx qoidasi: qo'lda narx (1 birlik) yoki qaysi olingan tovardan chiqishi."""
    __tablename__ = "product_costs"
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), primary_key=True)
    price: Mapped[int | None] = mapped_column(BigInteger)
    source_id: Mapped[int | None] = mapped_column(ForeignKey("products.id"))


class ProductSource(Base):
    """Bir tovar bir nechta olingan tovardan chiqishi mumkin: masalan son go'shti qora moldan ham, buqadan ham."""
    __tablename__ = "product_sources"
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("products.id"), primary_key=True)


class OldStockCost(Base):
    """Partiyadan oldin (eski qoldiqdan) sotilganining 1 birlik tannarxi."""
    __tablename__ = "old_stock_costs"
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), primary_key=True)
    price: Mapped[int] = mapped_column(BigInteger)


class LineLot(Base):
    """Sotuvning n-qatori qaysi partiyadan (tanlangan bo'lsa). Nollar - eski qoldiqdan, partiyasiz."""
    __tablename__ = "line_lots"
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    n: Mapped[int] = mapped_column(primary_key=True)
    lot_doc: Mapped[int]
    lot_product: Mapped[int]


class LotEarly(Base):
    """Partiyaga shu kuni undan oldin yozilgan sotuvlar ham kiradi (xarid kech yozilgan)."""
    __tablename__ = "lot_early"
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), primary_key=True)


class LotClose(Base):
    """Tugatilgan partiya. Partiya - bitta xarid hujjatidagi bitta tovar."""
    __tablename__ = "lot_closes"
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"), primary_key=True)
    at: Mapped[datetime] = mapped_column(default=now)


class Document(Base):
    __tablename__ = "documents"
    __table_args__ = (
        UniqueConstraint("shop_id", "number"),
        CheckConstraint("total > 0"),
        CheckConstraint("discount >= 0"),
    )
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id"), index=True)
    # SOT-2026-000125: turi, yili, tartib raqami. Yozilgach o'zgarmaydi.
    number: Mapped[str] = mapped_column(String(20))
    kind: Mapped[Kind] = mapped_column(String(12))
    doc_date: Mapped[date] = mapped_column(index=True)
    discount: Mapped[int] = mapped_column(BigInteger, default=0)
    total: Mapped[int] = mapped_column(BigInteger)
    note: Mapped[str | None] = mapped_column(String(300))
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=now)
    cancelled_at: Mapped[datetime | None]
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    # "Saqlash" ikki marta bosilsa ham bitta hujjat yoziladi.
    request_key: Mapped[str] = mapped_column(String(40), unique=True)

    lines: Mapped[list["Line"]] = relationship(lazy="selectin", order_by="Line.id")
    partner: Mapped[Partner] = relationship(lazy="selectin")
    author: Mapped[User] = relationship(lazy="selectin", foreign_keys=[author_id])


class Act(Base):
    """Solishtirma dalolatnoma raqami. Bir hamkor va bir davr uchun raqam bitta."""
    __tablename__ = "acts"
    __table_args__ = (UniqueConstraint("shop_id", "number"), UniqueConstraint("partner_id", "start", "end"))
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    partner_id: Mapped[int] = mapped_column(ForeignKey("partners.id"), index=True)
    number: Mapped[str] = mapped_column(String(20))
    start: Mapped[date]
    end: Mapped[date]


class Expense(Base):
    """Do'kon xarajati. Hamkorga bog'liq emas, o'chirilmaydi, faqat bekor qilinadi."""
    __tablename__ = "expenses"
    __table_args__ = (UniqueConstraint("shop_id", "number"), CheckConstraint("total > 0"))
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    number: Mapped[str] = mapped_column(String(20))
    day: Mapped[date] = mapped_column(index=True)
    kind: Mapped[str] = mapped_column(String(40))
    total: Mapped[int] = mapped_column(BigInteger)
    note: Mapped[str | None] = mapped_column(String(300))
    author_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(default=now)
    cancelled_at: Mapped[datetime | None]
    cancelled_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"))
    request_key: Mapped[str] = mapped_column(String(40), unique=True)
    author: Mapped[User] = relationship(lazy="selectin", foreign_keys=[author_id])


class ReturnSource(Base):
    """Qaytarish hujjatining n-qatori qaysi savdodan."""
    __tablename__ = "return_sources"
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    n: Mapped[int] = mapped_column(primary_key=True)
    source_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)


class DocumentEdit(Base):
    """Hujjat oxirgi marta qachon tahrirlangani."""
    __tablename__ = "document_edits"
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), primary_key=True)
    at: Mapped[datetime] = mapped_column(default=now)


Document.edited_at = column_property(
    select(DocumentEdit.at).where(DocumentEdit.document_id == Document.id)
    .correlate_except(DocumentEdit).scalar_subquery(),
    expire_on_flush=False)


class Line(Base):
    __tablename__ = "document_lines"
    id: Mapped[int] = mapped_column(primary_key=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    # Nomi va birligi nusxalanadi: katalog o'zgarsa ham eski hujjat o'zgarmaydi.
    name: Mapped[str] = mapped_column(String(80))
    unit: Mapped[str] = mapped_column(String(10))
    qty: Mapped[int] = mapped_column(BigInteger)
    price: Mapped[int] = mapped_column(BigInteger)
    total: Mapped[int] = mapped_column(BigInteger)


class Audit(Base):
    __tablename__ = "audit_log"
    id: Mapped[int] = mapped_column(primary_key=True)
    shop_id: Mapped[int] = mapped_column(ForeignKey("shops.id"), index=True)
    user_name: Mapped[str] = mapped_column(String(200))
    text: Mapped[str] = mapped_column(String(400))
    created_at: Mapped[datetime] = mapped_column(default=now)
