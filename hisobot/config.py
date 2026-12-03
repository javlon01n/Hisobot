import os
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

load_dotenv()
TZ = ZoneInfo(os.getenv("TIMEZONE", "Asia/Tashkent"))
UTC = ZoneInfo("UTC")
# Hozirgi so'rov qaysi do'konniki bo'lsa, vaqt o'sha do'kon mintaqasida ko'rsatiladi.
_zone: ContextVar[ZoneInfo] = ContextVar("zone", default=TZ)


def use_zone(name: str | None) -> None:
    _zone.set(ZoneInfo(name) if name else TZ)


@dataclass(frozen=True)
class Config:
    bot_token: str
    owner_ids: frozenset[int]
    database_url: str


def load() -> Config:
    token = os.getenv("BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("BOT_TOKEN yo'q. .env.example ni .env ga nusxalab, to'ldiring.")
    owners = frozenset(int(x) for x in os.getenv("OWNER_IDS", "").replace(",", " ").split())
    if not owners:
        raise SystemExit("OWNER_IDS yo'q. Platforma egasining Telegram ID raqamini yozing.")
    return Config(token, owners, os.getenv("DATABASE_URL", "sqlite+aiosqlite:///hisobot.db"))


def now() -> datetime:
    """Bazada vaqt UTC da, mintaqa belgisisiz saqlanadi."""
    return datetime.now(UTC).replace(tzinfo=None)


def today() -> date:
    return datetime.now(_zone.get()).date()


def start_of(day: date) -> datetime:
    """Do'kon mintaqasida kun boshi, UTC da."""
    return datetime(day.year, day.month, day.day, tzinfo=_zone.get()).astimezone(UTC).replace(tzinfo=None)


def local(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC).astimezone(_zone.get())
