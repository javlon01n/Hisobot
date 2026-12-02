# Hisobot

Ko'p do'konli hisob-kitob Telegram boti: kirim, chiqim, to'lov, qaytarish, qoldiq, hisobot, solishtirma dalolatnoma va PDF.
Bitta bot, har bir do'kon faqat o'z hisobini ko'radi. Hamkor o'z raqami bilan kirib, faqat o'z hisobini ko'radi.

## Kompyuterda ishga tushirish

1. Telegramda @BotFather ga `/newbot` yozib, token oling.
2. O'z Telegram ID raqamingizni bilib oling.
3. `.env.example` dan `.env` nusxa oling, `BOT_TOKEN` va `OWNER_IDS` ni yozing. `.env` git ga tushmaydi.
4. Ishga tushiring:

```bash
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
.venv/bin/python -m hisobot
```

## Serverda (Docker va PostgreSQL)

`.env` ga `DB_PASSWORD` ni ham yozing, keyin:

```bash
docker compose up -d --build
```

Baza nusxasi:

```bash
docker compose exec db pg_dump -U hisobot hisobot > zaxira.sql
```

## Testlar

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest
```
