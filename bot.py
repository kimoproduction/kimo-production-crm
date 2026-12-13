import os
import asyncio
import logging
import sqlite3
import secrets
import string
from datetime import datetime, timedelta
from html import escape

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.fsm.state import StatesGroup, State
from aiogram.fsm.context import FSMContext
from aiogram.types import (
    Message, CallbackQuery, ReplyKeyboardMarkup, KeyboardButton,
    InlineKeyboardMarkup, InlineKeyboardButton
)
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
DB_PATH = os.getenv("DB_PATH", "kimo_crm.sqlite3")
CONTACT_USERNAME = os.getenv("CONTACT_USERNAME", "@YOUR_USERNAME")

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN.")
if not ADMIN_ID:
    raise RuntimeError("Не задан ADMIN_ID.")

logging.basicConfig(level=logging.INFO)
bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()

DEFAULT_SERVICES = [
    ("🎨 Дизайн и графика", "Логотипы, афиши, баннеры, обложки и рекламные материалы.", "от 500 ₽"),
    ("🎬 Видеомонтаж", "Монтаж роликов, Shorts, Reels и нарезок для YouTube.", "от 1 000 ₽"),
    ("🌐 Создание сайтов", "Современные сайты и landing page для проектов и бизнеса.", "от 5 000 ₽"),
    ("📊 Презентации", "Презентации для бизнеса, учёбы и личных проектов.", "от 1 000 ₽"),
    ("🤖 Telegram-боты", "Боты для заявок, клиентского сервиса и автоматизации.", "от 3 000 ₽"),
]
STATUSES = ["Рассматривается", "Согласование", "В работе", "Завершён", "Отменён"]

def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con

def init_db():
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS clients (
            user_id INTEGER PRIMARY KEY, username TEXT, full_name TEXT,
            first_seen TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS orders (
            id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL,
            name TEXT NOT NULL, contact TEXT NOT NULL, service TEXT NOT NULL,
            description TEXT NOT NULL, budget TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Новый', created_at TEXT NOT NULL,
            amount REAL DEFAULT 0
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS services (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT UNIQUE NOT NULL,
            description TEXT NOT NULL, price TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS portfolio (
            id INTEGER PRIMARY KEY AUTOINCREMENT, file_id TEXT NOT NULL,
            caption TEXT NOT NULL, created_at TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS reviews (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            rating INTEGER NOT NULL CHECK(rating BETWEEN 1 AND 5),
            comment TEXT NOT NULL,
            created_at TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS payments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            order_id INTEGER NOT NULL,
            amount REAL NOT NULL CHECK(amount > 0),
            created_at TEXT NOT NULL,
            note TEXT NOT NULL DEFAULT ''
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS referrals (
            invited_user_id INTEGER PRIMARY KEY,
            inviter_user_id INTEGER NOT NULL,
            created_at TEXT NOT NULL,
            rewarded_at TEXT
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS gift_certificates (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            code TEXT UNIQUE NOT NULL,
            user_id INTEGER NOT NULL,
            amount REAL NOT NULL CHECK(amount > 0),
            status TEXT NOT NULL DEFAULT 'active',
            created_at TEXT NOT NULL,
            redeemed_at TEXT
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS client_discounts (
            user_id INTEGER PRIMARY KEY,
            percent INTEGER NOT NULL CHECK(percent BETWEEN 1 AND 90),
            updated_at TEXT NOT NULL
        )""")
        con.execute("""CREATE TABLE IF NOT EXISTS referral_rewards (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            invited_user_id INTEGER NOT NULL,
            reward_type TEXT NOT NULL,
            amount REAL NOT NULL DEFAULT 299,
            status TEXT NOT NULL DEFAULT 'available',
            created_at TEXT NOT NULL,
            used_at TEXT
        )""")
        # Safe migration for databases created by the first bot version.
        cols = {r["name"] for r in con.execute("PRAGMA table_info(orders)").fetchall()}
        if "amount" not in cols:
            con.execute("ALTER TABLE orders ADD COLUMN amount REAL DEFAULT 0")
        ocols = {r["name"] for r in con.execute("PRAGMA table_info(orders)").fetchall()}
        if "last_reminder_at" not in ocols:
            con.execute("ALTER TABLE orders ADD COLUMN last_reminder_at TEXT")
        if "due_date" not in ocols:
            con.execute("ALTER TABLE orders ADD COLUMN due_date TEXT")
        if "priority" not in ocols:
            con.execute("ALTER TABLE orders ADD COLUMN priority TEXT NOT NULL DEFAULT 'Обычный'")
            # Avoid sending a surprise reminder immediately after upgrading existing orders.
            con.execute("UPDATE orders SET last_reminder_at=? WHERE last_reminder_at IS NULL",
                        (datetime.now().isoformat(timespec="minutes"),))
        pcols = {r["name"] for r in con.execute("PRAGMA table_info(portfolio)").fetchall()}
        if "category" not in pcols:
            con.execute("ALTER TABLE portfolio ADD COLUMN category TEXT NOT NULL DEFAULT 'Другое'")
        if "project_url" not in pcols:
            con.execute("ALTER TABLE portfolio ADD COLUMN project_url TEXT NOT NULL DEFAULT ''")
        count = con.execute("SELECT COUNT(*) n FROM services").fetchone()["n"]
        if count == 0:
            con.executemany("INSERT INTO services(name,description,price) VALUES(?,?,?)", DEFAULT_SERVICES)

def main_kb():
    return ReplyKeyboardMarkup(keyboard=[
        [KeyboardButton(text="🟠 Услуги"), KeyboardButton(text="💰 Прайс-лист")],
        [KeyboardButton(text="🖼 Портфолио"), KeyboardButton(text="📝 Оформить заказ")],
        [KeyboardButton(text="📦 Мои заказы"), KeyboardButton(text="📞 Связаться с нами")],
        [KeyboardButton(text="⭐ Оставить отзыв"), KeyboardButton(text="🎁 Пригласить друга")],
        [KeyboardButton(text="💳 Мои бонусы"), KeyboardButton(text="🎟 Мои подарки")],
    ], resize_keyboard=True)

def admin_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📥 Новые заявки", callback_data="adm:new"),
         InlineKeyboardButton(text="📦 Все заказы", callback_data="adm:orders")],
        [InlineKeyboardButton(text="👥 Клиенты", callback_data="adm:clients"),
         InlineKeyboardButton(text="📊 Статистика", callback_data="adm:stats")],
        [InlineKeyboardButton(text="💰 Изменить прайс", callback_data="adm:prices"),
         InlineKeyboardButton(text="🖼 Добавить работу", callback_data="adm:addwork")],
        [InlineKeyboardButton(text="💼 Финансы", callback_data="adm:finance")],
        [InlineKeyboardButton(text="📅 Календарь и дедлайны", callback_data="adm:calendar")],
        [InlineKeyboardButton(text="📈 Отчёт за неделю", callback_data="adm:weekly")],
        [InlineKeyboardButton(text="🗂 Управление портфолио", callback_data="adm:portfolio")],
        [InlineKeyboardButton(text="⭐ Отзывы клиентов", callback_data="adm:reviews")],
        [InlineKeyboardButton(text="🎁 Рефералы", callback_data="adm:referrals")],
    ])

def order_actions(order_id):
    rows = [[InlineKeyboardButton(text=f"➡️ {s}", callback_data=f"st:{order_id}:{s}")] for s in STATUSES]
    rows.append([InlineKeyboardButton(text="💬 Ответить клиенту", callback_data=f"reply:{order_id}")])
    rows.append([InlineKeyboardButton(text="💵 Указать сумму заказа", callback_data=f"amount:{order_id}")])
    rows.append([InlineKeyboardButton(text="💳 Зафиксировать оплату", callback_data=f"pay:{order_id}")])
    rows.append([InlineKeyboardButton(text="📜 История оплат", callback_data=f"payhist:{order_id}")])
    rows.append([InlineKeyboardButton(text="📅 Установить дедлайн", callback_data=f"deadline:{order_id}")])
    rows.append([InlineKeyboardButton(text="🚦 Приоритет", callback_data=f"priority:{order_id}")])
    return InlineKeyboardMarkup(inline_keyboard=rows)

class OrderForm(StatesGroup):
    name = State()
    service = State()
    description = State()
    budget = State()
    contact = State()

class ReviewForm(StatesGroup):
    rating = State()
    comment = State()

class AdminForm(StatesGroup):
    reply = State()
    price = State()
    portfolio_photo = State()
    portfolio_caption = State()
    portfolio_category = State()
    portfolio_url = State()
    portfolio_edit_caption = State()
    amount = State()
    payment = State()
    deadline = State()

async def register_client(user):
    with db() as con:
        con.execute(
            "INSERT INTO clients(user_id,username,full_name,first_seen) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET username=excluded.username,full_name=excluded.full_name",
            (user.id, user.username or "", user.full_name, datetime.now().isoformat(timespec="minutes"))
        )

def get_services():
    with db() as con:
        return con.execute("SELECT name,description,price FROM services ORDER BY id").fetchall()

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await register_client(message.from_user)
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) > 1 and parts[1].startswith("ref_"):
        try:
            inviter_id = int(parts[1][4:])
            invited_id = message.from_user.id
            if inviter_id != invited_id:
                with db() as con:
                    inviter_exists = con.execute("SELECT user_id FROM clients WHERE user_id=?", (inviter_id,)).fetchone()
                    already = con.execute("SELECT invited_user_id FROM referrals WHERE invited_user_id=?", (invited_id,)).fetchone()
                    if inviter_exists and not already:
                        con.execute("INSERT INTO referrals(invited_user_id,inviter_user_id,created_at) VALUES(?,?,?)",
                                    (invited_id, inviter_id, datetime.now().isoformat(timespec="minutes")))
                        try:
                            await bot.send_message(inviter_id, "🎉 По вашей ссылке зарегистрировался новый клиент! Бонус 299 ₽ будет начислен после полной оплаты его первого заказа.")
                        except Exception:
                            pass
        except (ValueError, TypeError):
            pass
    await message.answer(
        "🟠 <b>KIMO PRODUCTION</b>\nDigital-студия полного цикла.\n\n"
        "Дизайн • Монтаж • Сайты • Презентации • Telegram-боты\n\n"
        "Выберите раздел или оформите заявку.",
        reply_markup=main_kb()
    )

@dp.message(Command("bonus_use"))
async def admin_use_bonus(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    parts = (message.text or "").split()
    if len(parts) != 3:
        await message.answer("Формат: /bonus_use ID_клиента сумма_списания\nНапример: /bonus_use 123456789 299")
        return
    try:
        uid = int(parts[1])
        amount = round(float(parts[2].replace(",", ".")), 2)
        if amount <= 0:
            raise ValueError()
    except ValueError:
        await message.answer("Проверь ID клиента и сумму.")
        return
    with db() as con:
        rows = con.execute("SELECT id,amount FROM referral_rewards WHERE user_id=? AND status='available' ORDER BY id", (uid,)).fetchall()
        balance = sum(float(r["amount"]) for r in rows)
        if amount > balance + 0.00001:
            await message.answer(f"Недостаточно бонусов. Доступно: {balance:.2f} ₽.")
            return
        remaining = amount
        for row in rows:
            if remaining <= 0.00001:
                break
            value = float(row["amount"])
            take = min(value, remaining)
            if abs(take - value) <= 0.00001:
                con.execute("UPDATE referral_rewards SET status='used',used_at=? WHERE id=?",
                            (datetime.now().isoformat(timespec="minutes"), row["id"]))
            else:
                con.execute("UPDATE referral_rewards SET amount=? WHERE id=?", (round(value-take, 2), row["id"]))
                con.execute("INSERT INTO referral_rewards(user_id,invited_user_id,reward_type,amount,status,created_at,used_at) VALUES(?,?,?,?,?,?,?)",
                            (uid, uid, "used", take, "used", datetime.now().isoformat(timespec="minutes"), datetime.now().isoformat(timespec="minutes")))
            remaining -= take
    await message.answer(f"✅ Списано {amount:.2f} ₽ бонусов у клиента {uid}. Перед списанием обязательно уменьши стоимость соответствующего заказа на эту сумму.")
    try:
        await bot.send_message(uid, f"🎁 Ваши бонусы использованы: {amount:.2f} ₽. Спасибо, что выбираете KIMO PRODUCTION!")
    except Exception:
        pass

@dp.message(Command("gift_create"))
async def gift_create(message: Message):
    """Admin: /gift_create USER_ID AMOUNT — issue a one-time certificate."""
    if message.from_user.id != ADMIN_ID:
        return
    parts = (message.text or "").split()
    if len(parts) != 3:
        await message.answer("Формат: /gift_create ID_клиента сумма\nНоминалы: 500, 1000, 3000 или 5000 ₽.")
        return
    try:
        uid, amount = int(parts[1]), int(parts[2])
        if amount not in (500, 1000, 3000, 5000):
            raise ValueError()
    except ValueError:
        await message.answer("Проверь ID клиента и номинал: 500, 1000, 3000 или 5000 ₽.")
        return
    with db() as con:
        exists = con.execute("SELECT user_id FROM clients WHERE user_id=?", (uid,)).fetchone()
        if not exists:
            await message.answer("Клиент не найден в CRM. Он должен сначала запустить бота через /start.")
            return
        code = "KIMO-" + "".join(secrets.choice(string.ascii_uppercase + string.digits) for _ in range(10))
        con.execute("INSERT INTO gift_certificates(code,user_id,amount,created_at) VALUES(?,?,?,?)",
                    (code, uid, amount, datetime.now().isoformat(timespec="minutes")))
    await message.answer(f"✅ Сертификат на {amount} ₽ создан. Код: <code>{code}</code>")
    try:
        await bot.send_message(uid, f"🎁 Вам подарили сертификат KIMO PRODUCTION на <b>{amount} ₽</b>!\nКод: <code>{code}</code>\nАктивируйте его командой /gift_redeem {code}.")
    except Exception:
        await message.answer("Не удалось доставить уведомление клиенту. Код можно передать вручную.")

@dp.message(Command("gift_redeem"))
async def gift_redeem(message: Message):
    parts = (message.text or "").split(maxsplit=1)
    if len(parts) != 2:
        await message.answer("Формат: /gift_redeem КОД_СЕРТИФИКАТА")
        return
    code = parts[1].strip().upper()
    uid = message.from_user.id
    with db() as con:
        cert = con.execute("SELECT id,user_id,amount,status FROM gift_certificates WHERE code=?", (code,)).fetchone()
        if not cert or cert["user_id"] != uid or cert["status"] != "active":
            await message.answer("Сертификат не найден, уже использован или выпущен для другого клиента.")
            return
        now_stamp = datetime.now().isoformat(timespec="minutes")
        con.execute("UPDATE gift_certificates SET status='redeemed',redeemed_at=? WHERE id=? AND status='active'", (now_stamp, cert["id"]))
        con.execute("INSERT INTO referral_rewards(user_id,invited_user_id,reward_type,amount,status,created_at) VALUES(?,?,?,?,?,?)",
                    (uid, uid, "gift_certificate", float(cert["amount"]), "available", now_stamp))
    await message.answer(f"🎉 Сертификат активирован! На ваш бонусный баланс зачислено {float(cert['amount']):.0f} ₽. Посмотреть баланс можно в разделе «💳 Мои бонусы».")

@dp.message(Command("discount"))
async def set_client_discount(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    parts = (message.text or "").split()
    if len(parts) != 3:
        await message.answer("Формат: /discount ID_клиента ПРОЦЕНТ\nНапример: /discount 123456789 10")
        return
    try:
        uid, percent = int(parts[1]), int(parts[2])
        if not 1 <= percent <= 90:
            raise ValueError()
    except ValueError:
        await message.answer("Укажи ID и скидку от 1 до 90%.")
        return
    with db() as con:
        con.execute("INSERT INTO client_discounts(user_id,percent,updated_at) VALUES(?,?,?) ON CONFLICT(user_id) DO UPDATE SET percent=excluded.percent,updated_at=excluded.updated_at",
                    (uid, percent, datetime.now().isoformat(timespec="minutes")))
    await message.answer(f"✅ Клиенту {uid} установлена персональная скидка {percent}%.")
    try:
        await bot.send_message(uid, f"🏷 Для вас активирована персональная скидка {percent}% на услуги KIMO PRODUCTION. Уточните её применение у менеджера при согласовании заказа.")
    except Exception:
        await message.answer("Скидка сохранена, но уведомление клиенту доставить не удалось.")

@dp.message(Command("discount_off"))
async def remove_client_discount(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    parts = (message.text or "").split()
    if len(parts) != 2:
        await message.answer("Формат: /discount_off ID_клиента")
        return
    try:
        uid = int(parts[1])
    except ValueError:
        await message.answer("ID клиента должен быть числом.")
        return
    with db() as con:
        con.execute("DELETE FROM client_discounts WHERE user_id=?", (uid,))
    await message.answer("✅ Персональная скидка отключена.")

@dp.message(F.text == "🎟 Мои подарки")
async def my_gifts(message: Message):
    with db() as con:
        gifts = con.execute("SELECT amount,status,created_at,redeemed_at FROM gift_certificates WHERE user_id=? ORDER BY id DESC LIMIT 10", (message.from_user.id,)).fetchall()
        discount = con.execute("SELECT percent FROM client_discounts WHERE user_id=?", (message.from_user.id,)).fetchone()
    lines = [f"• {float(g['amount']):.0f} ₽ — {'активен' if g['status']=='active' else 'активирован'}" for g in gifts]
    await message.answer("🎟 <b>Ваши подарки и скидки</b>\n\n" + ("\n".join(lines) if lines else "Подарочных сертификатов пока нет.") +
                         f"\n\nПерсональная скидка: <b>{int(discount['percent']) if discount else 0}%</b>" +
                         "\n\nДля применения бонусов или скидки сообщите менеджеру при согласовании заказа.")

@dp.message(Command("admin"))
async def admin(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    await state.clear()
    await message.answer("🟠 <b>CRM KIMO PRODUCTION</b>\nПанель управления:", reply_markup=admin_kb())

@dp.message(F.text == "🟠 Услуги")
async def services(message: Message):
    rows = get_services()
    text = "🟠 <b>Наши услуги</b>\n\n" + "\n\n".join(
        f"<b>{escape(r['name'])}</b>\n{escape(r['description'])}\nСтоимость: {escape(r['price'])}" for r in rows
    )
    await message.answer(text)

@dp.message(F.text == "💰 Прайс-лист")
async def price(message: Message):
    rows = get_services()
    text = "💰 <b>Прайс-лист KIMO PRODUCTION</b>\n\n" + "\n\n".join(
        f"{escape(r['name'])} — <b>{escape(r['price'])}</b>" for r in rows
    )
    text += "\n\nИтоговая стоимость зависит от объёма и сложности задачи."
    await message.answer(text)

@dp.message(F.text == "🖼 Портфолио")
async def portfolio(message: Message):
    with db() as con:
        rows = con.execute("SELECT file_id,caption,category,project_url FROM portfolio ORDER BY id DESC LIMIT 10").fetchall()
    if not rows:
        await message.answer("🖼 Портфолио пока наполняется. Скоро здесь появятся наши работы.")
        return
    await message.answer("🖼 <b>Портфолио KIMO PRODUCTION</b>")
    for r in rows:
        caption = f"<b>{escape(r['caption'])}</b>\n🏷 {escape(r['category'] or 'Другое')}"
        if r["project_url"]:
            caption += f"\n🔗 {escape(r['project_url'])}"
        await message.answer_photo(r["file_id"], caption=caption)

@dp.message(F.text == "🎁 Пригласить друга")
async def referral_link(message: Message):
    me = await bot.get_me()
    link = f"https://t.me/{me.username}?start=ref_{message.from_user.id}"
    await message.answer("🎁 <b>Пригласи друга в KIMO PRODUCTION</b>\n\n"
                         "Когда друг оформит и полностью оплатит первый заказ, вы оба получите по <b>299 ₽</b> бонусами.\n\n"
                         f"Твоя персональная ссылка:\n<code>{link}</code>")

@dp.message(F.text == "💳 Мои бонусы")
async def referral_balance(message: Message):
    with db() as con:
        row = con.execute("SELECT COALESCE(SUM(amount),0) total FROM referral_rewards WHERE user_id=? AND status='available'", (message.from_user.id,)).fetchone()
        count = con.execute("SELECT COUNT(*) n FROM referrals WHERE inviter_user_id=?", (message.from_user.id,)).fetchone()["n"]
        used = con.execute("SELECT COALESCE(SUM(amount),0) total FROM referral_rewards WHERE user_id=? AND status='used'", (message.from_user.id,)).fetchone()["total"]
    balance = float(row["total"] or 0)
    await message.answer(f"💳 <b>Реферальный баланс</b>\nДоступно: <b>{balance:.0f} ₽</b>\nИспользовано: {float(used or 0):.0f} ₽\nПриглашено друзей: {count}\n\nЧтобы применить бонус как скидку, сообщите менеджеру при согласовании следующего заказа. Списание фиксируется администратором.")

@dp.message(F.text == "📞 Связаться с нами")
async def contact(message: Message):
    await message.answer(f"📞 Связаться с нами: {escape(CONTACT_USERNAME)}")

@dp.message(F.text == "📝 Оформить заказ")
async def order_start(message: Message, state: FSMContext):
    await state.set_state(OrderForm.name)
    await message.answer("📝 <b>Новая заявка</b>\nКак вас зовут?", reply_markup=main_kb())

@dp.message(OrderForm.name)
async def order_name(message: Message, state: FSMContext):
    await state.update_data(name=message.text.strip())
    await state.set_state(OrderForm.service)
    buttons = [[KeyboardButton(text=r["name"])] for r in get_services()]
    buttons.append([KeyboardButton(text="Другая услуга")])
    await message.answer("Какая услуга вас интересует?",
                         reply_markup=ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True))

@dp.message(OrderForm.service)
async def order_service(message: Message, state: FSMContext):
    await state.update_data(service=message.text.strip())
    await state.set_state(OrderForm.description)
    await message.answer("Опишите задачу и ваши пожелания.", reply_markup=main_kb())

@dp.message(OrderForm.description)
async def order_description(message: Message, state: FSMContext):
    await state.update_data(description=message.text.strip())
    await state.set_state(OrderForm.budget)
    await message.answer("Какой у вас ориентировочный бюджет? Можно написать «не знаю».")

@dp.message(OrderForm.budget)
async def order_budget(message: Message, state: FSMContext):
    await state.update_data(budget=message.text.strip())
    await state.set_state(OrderForm.contact)
    await message.answer("Оставьте контакт для связи: @username или номер телефона.")

@dp.message(OrderForm.contact)
async def order_contact(message: Message, state: FSMContext):
    data = await state.get_data()
    user = message.from_user
    with db() as con:
        cur = con.execute(
            "INSERT INTO orders(user_id,name,contact,service,description,budget,status,created_at) "
            "VALUES(?,?,?,?,?,?,?,?)",
            (user.id, data["name"], message.text.strip(), data["service"], data["description"],
             data["budget"], "Новый", datetime.now().strftime("%d.%m.%Y %H:%M"))
        )
        oid = cur.lastrowid
    await state.clear()
    await message.answer(f"✅ Заявка №{oid} отправлена! Менеджер свяжется с вами после рассмотрения.",
                         reply_markup=main_kb())
    await bot.send_message(
        ADMIN_ID,
        f"🆕 <b>Заявка №{oid}</b>\nКлиент: {escape(data['name'])}\n"
        f"Telegram: @{escape(user.username or 'не указан')} (ID: <code>{user.id}</code>)\n"
        f"Контакт: {escape(message.text.strip())}\nУслуга: {escape(data['service'])}\n"
        f"Задача: {escape(data['description'])}\nБюджет: {escape(data['budget'])}\nПриоритет: Обычный\nДедлайн: не установлен",
        reply_markup=order_actions(oid)
    )

@dp.message(F.text == "⭐ Оставить отзыв")
async def review_start(message: Message, state: FSMContext):
    await state.clear()
    await state.set_state(ReviewForm.rating)
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"⭐ {n}", callback_data=f"review:rating:{n}") for n in range(1, 6)]
    ])
    await message.answer("⭐ <b>Оцените работу KIMO PRODUCTION</b>\nВыберите оценку от 1 до 5:", reply_markup=kb)

@dp.callback_query(F.data.startswith("review:rating:"))
async def review_rating(call: CallbackQuery, state: FSMContext):
    rating = int(call.data.rsplit(":", 1)[1])
    if rating < 1 or rating > 5:
        await call.answer("Некорректная оценка", show_alert=True)
        return
    await state.update_data(review_rating=rating)
    await state.set_state(ReviewForm.comment)
    await call.message.answer(f"Вы выбрали {rating} из 5.\nТеперь напишите короткий отзыв о нашей работе.")
    await call.answer("Оценка принята")

@dp.message(ReviewForm.comment)
async def review_comment(message: Message, state: FSMContext):
    comment = (message.text or "").strip()
    if not comment:
        await message.answer("Пожалуйста, напишите отзыв текстом.")
        return
    data = await state.get_data()
    user = message.from_user
    created_at = datetime.now().strftime("%d.%m.%Y %H:%M")
    with db() as con:
        cur = con.execute(
            "INSERT INTO reviews(user_id,rating,comment,created_at) VALUES(?,?,?,?)",
            (user.id, data["review_rating"], comment, created_at)
        )
        review_id = cur.lastrowid
    await state.clear()
    await message.answer("Спасибо! ⭐ Ваш отзыв отправлен команде KIMO PRODUCTION.", reply_markup=main_kb())
    await bot.send_message(
        ADMIN_ID,
        f"⭐ <b>Новый отзыв №{review_id}</b>\nОценка: <b>{data['review_rating']}/5</b>\n"
        f"Клиент: {escape(user.full_name)} (@{escape(user.username or 'не указан')})\n"
        f"ID: <code>{user.id}</code>\n\n{escape(comment)}"
    )

@dp.message(F.text == "📦 Мои заказы")
async def my_orders(message: Message):
    with db() as con:
        rows = con.execute("SELECT id,service,status,created_at FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10",
                           (message.from_user.id,)).fetchall()
    if not rows:
        await message.answer("У вас пока нет оформленных заказов.")
        return
    await message.answer("📦 <b>Ваши заказы</b>\n\n" + "\n\n".join(
        f"№{r['id']} — {escape(r['service'])}\nСтатус: <b>{escape(r['status'])}</b>\nДата: {escape(r['created_at'])}"
        for r in rows
    ))

@dp.callback_query(F.data.startswith("st:"))
async def set_status(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True); return
    _, oid, status = call.data.split(":", 2)
    with db() as con:
        row = con.execute("SELECT user_id FROM orders WHERE id=?", (int(oid),)).fetchone()
        if not row:
            await call.answer("Заказ не найден", show_alert=True); return
        con.execute("UPDATE orders SET status=? WHERE id=?", (status, int(oid)))
    try:
        await bot.send_message(row["user_id"], f"📦 Статус вашего заказа №{oid}: <b>{escape(status)}</b>.")
    except Exception:
        pass
    await call.message.answer(f"✅ Заказ №{oid}: статус изменён на «{escape(status)}».")
    await call.answer("Готово")

@dp.callback_query(F.data.startswith("reply:"))
async def begin_reply(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True); return
    oid = int(call.data.split(":")[1])
    with db() as con:
        row = con.execute("SELECT user_id FROM orders WHERE id=?", (oid,)).fetchone()
    if not row:
        await call.answer("Заказ не найден", show_alert=True); return
    await state.set_state(AdminForm.reply)
    await state.update_data(target_user=row["user_id"], order_id=oid)
    await call.message.answer(f"💬 Напишите сообщение клиенту по заказу №{oid}.")
    await call.answer()

@dp.message(AdminForm.reply)
async def send_reply(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    data = await state.get_data()
    try:
        await bot.send_message(data["target_user"],
                               f"💬 <b>Сообщение от KIMO PRODUCTION по заказу №{data['order_id']}:</b>\n\n{escape(message.text or '')}")
        await message.answer("✅ Сообщение отправлено клиенту.")
    except Exception as e:
        await message.answer(f"Не удалось отправить сообщение: {escape(str(e))}")
    await state.clear()

@dp.callback_query(F.data == "adm:prices")
async def choose_price(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True); return
    with db() as con:
        rows = con.execute("SELECT id,name,price FROM services ORDER BY id").fetchall()
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text=f"{r['name']} — {r['price']}", callback_data=f"price:{r['id']}")] for r in rows
    ])
    await call.message.answer("Выберите услугу, стоимость которой нужно изменить:", reply_markup=kb)
    await call.answer()

@dp.callback_query(F.data.startswith("price:"))
async def edit_price_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True); return
    sid = int(call.data.split(":")[1])
    await state.set_state(AdminForm.price)
    await state.update_data(service_id=sid)
    await call.message.answer("Отправьте новую цену, например: от 1 500 ₽")
    await call.answer()

@dp.message(AdminForm.price)
async def edit_price_finish(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    data = await state.get_data()
    with db() as con:
        con.execute("UPDATE services SET price=? WHERE id=?", (message.text.strip(), data["service_id"]))
    await state.clear()
    await message.answer("✅ Цена обновлена. Новый прайс будет виден клиентам.")

@dp.callback_query(F.data == "adm:addwork")
async def add_work_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True); return
    await state.set_state(AdminForm.portfolio_photo)
    await call.message.answer("🖼 Отправьте фотографию работы одним сообщением.")
    await call.answer()

@dp.message(AdminForm.portfolio_photo, F.photo)
async def add_work_photo(message: Message, state: FSMContext):
    await state.update_data(file_id=message.photo[-1].file_id)
    await state.set_state(AdminForm.portfolio_caption)
    await message.answer("Введите название работы или короткое описание.")

@dp.message(AdminForm.portfolio_caption)
async def add_work_caption(message: Message, state: FSMContext):
    await state.update_data(caption=message.text.strip())
    await state.set_state(AdminForm.portfolio_category)
    await message.answer("Укажите категорию (например: Дизайн, Сайты, Монтаж, Боты).")

@dp.message(AdminForm.portfolio_category)
async def add_work_category(message: Message, state: FSMContext):
    await state.update_data(category=message.text.strip())
    await state.set_state(AdminForm.portfolio_url)
    await message.answer("Отправьте ссылку на проект или напишите «нет», если ссылки нет.")

@dp.message(AdminForm.portfolio_url)
async def add_work_url(message: Message, state: FSMContext):
    data = await state.get_data()
    url = "" if message.text.strip().lower() in ("нет", "no", "-") else message.text.strip()
    with db() as con:
        con.execute("INSERT INTO portfolio(file_id,caption,created_at,category,project_url) VALUES(?,?,?,?,?)",
                    (data["file_id"], data["caption"], datetime.now().strftime("%d.%m.%Y"), data["category"], url))
    await state.clear()
    await message.answer("✅ Работа добавлена в портфолио.")

@dp.callback_query(F.data.startswith("pf:item:"))
async def portfolio_item(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True); return
    item_id = int(call.data.split(":")[2])
    with db() as con:
        row = con.execute("SELECT id,caption,category,project_url FROM portfolio WHERE id=?", (item_id,)).fetchone()
    if not row:
        await call.answer("Работа не найдена", show_alert=True); return
    text = f"🖼 <b>{escape(row['caption'])}</b>\nКатегория: {escape(row['category'] or 'Другое')}\nСсылка: {escape(row['project_url'] or 'не указана')}"
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="✏️ Изменить описание", callback_data=f"pf:edit:{item_id}")],
        [InlineKeyboardButton(text="🗑 Удалить работу", callback_data=f"pf:delete:{item_id}")],
        [InlineKeyboardButton(text="↩️ К списку", callback_data="adm:portfolio")]
    ])
    await call.message.answer(text, reply_markup=kb)
    await call.answer()

@dp.callback_query(F.data.startswith("pf:edit:"))
async def portfolio_edit_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True); return
    item_id = int(call.data.split(":")[2])
    await state.update_data(portfolio_id=item_id)
    await state.set_state(AdminForm.portfolio_edit_caption)
    await call.message.answer("Отправьте новое название или описание работы.")
    await call.answer()

@dp.message(AdminForm.portfolio_edit_caption)
async def portfolio_edit_finish(message: Message, state: FSMContext):
    data = await state.get_data()
    with db() as con:
        con.execute("UPDATE portfolio SET caption=? WHERE id=?", (message.text.strip(), data["portfolio_id"]))
    await state.clear()
    await message.answer("✅ Описание обновлено.")

@dp.callback_query(F.data.startswith("pf:delete:"))
async def portfolio_delete(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True); return
    item_id = int(call.data.split(":")[2])
    with db() as con:
        con.execute("DELETE FROM portfolio WHERE id=?", (item_id,))
    await call.message.answer("🗑 Работа удалена из портфолио.")
    await call.answer()

@dp.callback_query(F.data.startswith("amount:"))
async def amount_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True); return
    oid = int(call.data.split(":")[1])
    await state.set_state(AdminForm.amount)
    await state.update_data(order_id=oid)
    await call.message.answer(f"Введите сумму заказа №{oid} числом в рублях, например 3500.")
    await call.answer()

@dp.message(AdminForm.amount)
async def amount_finish(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        amount = float(message.text.replace(",", ".").replace("₽", "").replace(" ", ""))
        if amount < 0:
            raise ValueError()
    except ValueError:
        await message.answer("Введите сумму числом, например 3500.")
        return
    data = await state.get_data()
    with db() as con:
        con.execute("UPDATE orders SET amount=?, last_reminder_at=? WHERE id=?",
                    (amount, datetime.now().isoformat(timespec="minutes"), data["order_id"]))
    await state.clear()
    await message.answer(f"✅ Для заказа №{data['order_id']} записана сумма {amount:.0f} ₽.")

@dp.callback_query(F.data.startswith("pay:"))
async def payment_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True)
        return
    order_id = int(call.data.split(":")[1])
    with db() as con:
        order = con.execute("SELECT amount FROM orders WHERE id=?", (order_id,)).fetchone()
        paid = con.execute("SELECT COALESCE(SUM(amount),0) AS total FROM payments WHERE order_id=?", (order_id,)).fetchone()["total"]
    if not order:
        await call.answer("Заказ не найден", show_alert=True)
        return
    total = float(order["amount"] or 0)
    balance = max(total - float(paid or 0), 0)
    if total <= 0:
        await call.message.answer(f"Сначала укажите полную стоимость заказа №{order_id} кнопкой «Указать сумму заказа».")
        await call.answer()
        return
    if balance <= 0:
        await call.message.answer(f"Заказ №{order_id} уже полностью оплачен. Стоимость: {total:.2f} ₽.")
        await call.answer()
        return
    await state.set_state(AdminForm.payment)
    await state.update_data(payment_order_id=order_id)
    await call.message.answer(
        f"💳 Заказ №{order_id}\nСтоимость: {total:.2f} ₽\nУже оплачено: {float(paid or 0):.2f} ₽\nОсталось: {balance:.2f} ₽\n\n"
        "Введите сумму поступившей оплаты в рублях (можно указать предоплату)."
    )
    await call.answer()

@dp.message(AdminForm.payment)
async def payment_finish(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    try:
        amount = float((message.text or "").replace(",", ".").replace("₽", "").replace(" ", ""))
        if amount <= 0:
            raise ValueError()
    except ValueError:
        await message.answer("Введите положительную сумму числом, например 1500 или 1500,50.")
        return
    data = await state.get_data()
    order_id = int(data["payment_order_id"])
    with db() as con:
        order = con.execute("SELECT user_id,amount FROM orders WHERE id=?", (order_id,)).fetchone()
        if not order:
            await state.clear()
            await message.answer("Заказ не найден. Запись оплаты не создана.")
            return
        paid = con.execute("SELECT COALESCE(SUM(amount),0) AS total FROM payments WHERE order_id=?", (order_id,)).fetchone()["total"]
        balance = max(float(order["amount"] or 0) - float(paid or 0), 0)
        if amount > balance + 0.00001:
            await message.answer(f"Сумма превышает остаток. Сейчас к оплате: {balance:.2f} ₽. Введите сумму не больше остатка.")
            return
        con.execute("INSERT INTO payments(order_id,amount,created_at,note) VALUES(?,?,?,?)",
                    (order_id, amount, datetime.now().strftime("%d.%m.%Y %H:%M"), ""))
        con.execute("UPDATE orders SET last_reminder_at=? WHERE id=?",
                    (datetime.now().isoformat(timespec="minutes"), order_id))
        new_paid = float(paid or 0) + amount
        new_balance = max(float(order["amount"] or 0) - new_paid, 0)
        awarded_users = []
        if new_balance <= 0.00001:
            ref = con.execute("SELECT inviter_user_id, rewarded_at FROM referrals WHERE invited_user_id=?", (order["user_id"],)).fetchone()
            if ref and not ref["rewarded_at"]:
                now_stamp = datetime.now().isoformat(timespec="minutes")
                con.execute("INSERT INTO referral_rewards(user_id,invited_user_id,reward_type,amount,status,created_at) VALUES(?,?,?,?,?,?)",
                            (ref["inviter_user_id"], order["user_id"], "inviter", 299, "available", now_stamp))
                con.execute("INSERT INTO referral_rewards(user_id,invited_user_id,reward_type,amount,status,created_at) VALUES(?,?,?,?,?,?)",
                            (order["user_id"], order["user_id"], "invited", 299, "available", now_stamp))
                con.execute("UPDATE referrals SET rewarded_at=? WHERE invited_user_id=?", (now_stamp, order["user_id"]))
                awarded_users = [int(ref["inviter_user_id"]), int(order["user_id"])]
    await state.clear()
    payment_status = "полностью оплачен" if new_balance <= 0.00001 else f"остаток {new_balance:.2f} ₽"
    await message.answer(f"✅ Оплата {amount:.2f} ₽ записана для заказа №{order_id}.\nВсего оплачено: {new_paid:.2f} ₽\nОстаток: {new_balance:.2f} ₽")
    try:
        await bot.send_message(order["user_id"], f"💳 По вашему заказу №{order_id} зафиксирована оплата {amount:.2f} ₽.\nВсего оплачено: {new_paid:.2f} ₽. Статус оплаты: {payment_status}.")
    except Exception:
        pass
    for uid in locals().get("awarded_users", []):
        try:
            await bot.send_message(uid, "🎉 Вам начислен реферальный бонус <b>299 ₽</b>! Его можно использовать как скидку на следующий заказ. Посмотреть баланс: «💳 Мои бонусы».")
        except Exception:
            pass

@dp.callback_query(F.data.startswith("payhist:"))
async def payment_history(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True)
        return
    order_id = int(call.data.split(":")[1])
    with db() as con:
        order = con.execute("SELECT amount FROM orders WHERE id=?", (order_id,)).fetchone()
        rows = con.execute("SELECT amount,created_at FROM payments WHERE order_id=? ORDER BY id DESC", (order_id,)).fetchall()
    if not order:
        await call.answer("Заказ не найден", show_alert=True)
        return
    paid = sum(float(r["amount"]) for r in rows)
    total = float(order["amount"] or 0)
    balance = max(total - paid, 0)
    details = "\n".join(f"• {float(r['amount']):.2f} ₽ — {escape(r['created_at'])}" for r in rows) or "Платежей пока нет."
    await call.message.answer(f"📜 <b>История оплат заказа №{order_id}</b>\n\nСтоимость: {total:.2f} ₽\nОплачено: {paid:.2f} ₽\nОстаток: {balance:.2f} ₽\n\n{details}")
    await call.answer()

@dp.callback_query(F.data.startswith("deadline:"))
async def set_deadline_start(call: CallbackQuery, state: FSMContext):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True); return
    oid = int(call.data.split(":")[1])
    with db() as con:
        exists = con.execute("SELECT id FROM orders WHERE id=?", (oid,)).fetchone()
    if not exists:
        await call.answer("Заказ не найден", show_alert=True); return
    await state.set_state(AdminForm.deadline)
    await state.update_data(deadline_order_id=oid)
    await call.message.answer(f"📅 Укажи дедлайн для заказа №{oid} в формате ДД.ММ.ГГГГ, например 25.12.2026. Чтобы убрать дедлайн, отправь 0.")
    await call.answer()

@dp.message(AdminForm.deadline)
async def save_deadline(message: Message, state: FSMContext):
    if message.from_user.id != ADMIN_ID:
        return
    raw = (message.text or "").strip()
    data = await state.get_data()
    oid = int(data["deadline_order_id"])
    if raw == "0":
        value = None
    else:
        try:
            value = datetime.strptime(raw, "%d.%m.%Y").date().isoformat()
        except ValueError:
            await message.answer("Неверный формат. Введи дату как ДД.ММ.ГГГГ, например 25.12.2026.")
            return
    with db() as con:
        con.execute("UPDATE orders SET due_date=? WHERE id=?", (value, oid))
    await state.clear()
    await message.answer(f"✅ Дедлайн заказа №{oid}: {datetime.strptime(value, '%Y-%m-%d').strftime('%d.%m.%Y') if value else 'не установлен'}.", reply_markup=order_actions(oid))

@dp.callback_query(F.data.startswith("priority:"))
async def priority_menu(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True); return
    oid = int(call.data.split(":")[1])
    markup = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="🟢 Обычный", callback_data=f"setpriority:{oid}:Обычный")],
        [InlineKeyboardButton(text="🟠 Срочный", callback_data=f"setpriority:{oid}:Срочный")],
        [InlineKeyboardButton(text="🔴 Очень срочный", callback_data=f"setpriority:{oid}:Очень срочный")],
    ])
    await call.message.answer(f"Выбери приоритет заказа №{oid}:", reply_markup=markup)
    await call.answer()

@dp.callback_query(F.data.startswith("setpriority:"))
async def save_priority(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True); return
    _, oid, priority = call.data.split(":", 2)
    with db() as con:
        cur = con.execute("UPDATE orders SET priority=? WHERE id=?", (priority, int(oid)))
        if cur.rowcount == 0:
            await call.answer("Заказ не найден", show_alert=True); return
    await call.message.answer(f"✅ Приоритет заказа №{oid}: {escape(priority)}.")
    await call.answer("Сохранено")

@dp.callback_query(F.data.startswith("adm:"))
async def admin_sections(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True); return
    action = call.data.split(":")[1]
    with db() as con:
        if action == "referrals":
            total_refs = con.execute("SELECT COUNT(*) n FROM referrals").fetchone()["n"]
            completed = con.execute("SELECT COUNT(*) n FROM referrals WHERE rewarded_at IS NOT NULL").fetchone()["n"]
            available = con.execute("SELECT COALESCE(SUM(amount),0) n FROM referral_rewards WHERE status='available'").fetchone()["n"]
            used = con.execute("SELECT COALESCE(SUM(amount),0) n FROM referral_rewards WHERE status='used'").fetchone()["n"]
            text = ("🎁 <b>Реферальная программа</b>\n\n"
                    f"Всего приглашений: <b>{total_refs}</b>\n"
                    f"Подтверждено полной оплатой: <b>{completed}</b>\n"
                    f"Доступно бонусов: <b>{float(available or 0):.0f} ₽</b>\n"
                    f"Использовано бонусов: <b>{float(used or 0):.0f} ₽</b>\n\n"
                    "Начисление происходит один раз после полной оплаты первого заказа приглашённого.")
        elif action == "dashboard":
            clients_count = con.execute("SELECT COUNT(*) n FROM clients").fetchone()["n"]
            orders_count = con.execute("SELECT COUNT(*) n FROM orders").fetchone()["n"]
            active_count = con.execute("SELECT COUNT(*) n FROM orders WHERE status NOT IN ('Завершён','Отменён')").fetchone()["n"]
            paid_total = con.execute("SELECT COALESCE(SUM(p.amount),0) n FROM payments p JOIN orders o ON o.id=p.order_id WHERE o.status!='Отменён'").fetchone()["n"]
            service_rows = con.execute("SELECT service,COUNT(*) n FROM orders WHERE status!='Отменён' GROUP BY service ORDER BY n DESC LIMIT 5").fetchall()
            client_rows = con.execute("""SELECT c.full_name, COUNT(DISTINCT o.id) AS orders_count,
                       COALESCE(SUM(CASE WHEN o.status!='Отменён' THEN p.amount ELSE 0 END),0) AS paid
                       FROM clients c LEFT JOIN orders o ON o.user_id=c.user_id
                       LEFT JOIN payments p ON p.order_id=o.id
                       GROUP BY c.user_id ORDER BY paid DESC, orders_count DESC LIMIT 5""").fetchall()
            month_names = ["янв", "фев", "мар", "апр", "май", "июн", "июл", "авг", "сен", "окт", "ноя", "дек"]
            month_totals = {}
            payment_rows = con.execute("SELECT p.amount,p.created_at,o.status FROM payments p JOIN orders o ON o.id=p.order_id WHERE o.status!='Отменён'").fetchall()
            now = datetime.now()
            for i in range(5, -1, -1):
                year, month = now.year, now.month - i
                while month <= 0:
                    month += 12; year -= 1
                month_totals[(year, month)] = 0.0
            for row in payment_rows:
                try:
                    paid_date = datetime.strptime(row["created_at"], "%d.%m.%Y %H:%M")
                    key = (paid_date.year, paid_date.month)
                    if key in month_totals:
                        month_totals[key] += float(row["amount"] or 0)
                except (ValueError, TypeError):
                    continue
            month_lines = [f"{month_names[m-1]} {y}: {value:.0f} ₽" for (y,m), value in month_totals.items()]
            service_lines = [f"{i+1}. {escape(r['service'])} — {r['n']} зак." for i,r in enumerate(service_rows)] or ["Пока нет заказов."]
            client_lines = [f"{i+1}. {escape(r['full_name'] or 'Без имени')} — {float(r['paid'] or 0):.0f} ₽ · {r['orders_count']} зак." for i,r in enumerate(client_rows)] or ["Пока нет клиентов."]
            text = (
                "📉 <b>Аналитика KIMO PRODUCTION</b>\n\n"
                f"Клиентов: <b>{clients_count}</b> · Заказов: <b>{orders_count}</b>\n"
                f"Активных заказов: <b>{active_count}</b>\n"
                f"Зафиксировано оплат: <b>{float(paid_total or 0):.2f} ₽</b>\n\n"
                "<b>Популярные услуги</b>\n" + "\n".join(service_lines) + "\n\n"
                "<b>Поступления по месяцам (6 месяцев)</b>\n" + "\n".join(month_lines) + "\n\n"
                "<b>Клиенты по сумме оплат</b>\n" + "\n".join(client_lines) + "\n\n"
                "<i>Оплаты учитываются после ручной фиксации в заказе. Отменённые заказы исключены.</i>"
            )
        elif action == "stats":
            clients = con.execute("SELECT COUNT(*) n FROM clients").fetchone()["n"]
            total = con.execute("SELECT COUNT(*) n FROM orders").fetchone()["n"]
            active = con.execute("SELECT COUNT(*) n FROM orders WHERE status NOT IN ('Завершён','Отменён')").fetchone()["n"]
            revenue = con.execute("SELECT COALESCE(SUM(amount),0) n FROM orders WHERE status='Завершён'").fetchone()["n"]
            text = f"📊 <b>Статистика</b>\\n\\nКлиентов: {clients}\\nЗаявок: {total}\\nАктивных заказов: {active}\\nСумма завершённых заказов: {revenue:.0f} ₽"
        elif action == "finance":
            total_amount = con.execute("SELECT COALESCE(SUM(amount),0) n FROM orders WHERE status!='Отменён'").fetchone()["n"]
            paid_amount = con.execute("SELECT COALESCE(SUM(p.amount),0) n FROM payments p JOIN orders o ON o.id=p.order_id WHERE o.status!='Отменён'").fetchone()["n"]
            debt_amount = max(float(total_amount or 0) - float(paid_amount or 0), 0)
            completed_count = con.execute("SELECT COUNT(*) n FROM orders WHERE status='Завершён'").fetchone()["n"]
            month_paid = con.execute(
                "SELECT COALESCE(SUM(p.amount),0) n FROM payments p JOIN orders o ON o.id=p.order_id WHERE substr(p.created_at,4,7)=? AND o.status!='Отменён'",
                (datetime.now().strftime("%m.%Y"),)
            ).fetchone()["n"]
            text = (
                "💼 <b>Финансы KIMO PRODUCTION</b>\n\n"
                f"Стоимость неотменённых заказов: <b>{float(total_amount or 0):.2f} ₽</b>\n"
                f"Фактически зафиксировано оплат: <b>{float(paid_amount or 0):.2f} ₽</b>\n"
                f"Остаток к получению: <b>{debt_amount:.2f} ₽</b>\n"
                f"Поступления за текущий месяц: <b>{float(month_paid or 0):.2f} ₽</b>\n"
                f"Завершено заказов: {completed_count}\n\n"
                "<i>Поступления учитываются только после ручной фиксации администратором в карточке заказа. "
                "Проверьте банковские/платёжные операции отдельно.</i>"
            )
        elif action == "calendar":
            rows = con.execute("SELECT id,name,service,status,due_date,priority FROM orders WHERE due_date IS NOT NULL AND status NOT IN ('Завершён','Отменён') ORDER BY due_date ASC LIMIT 30").fetchall()
            today = datetime.now().date()
            if rows:
                parts = []
                for r in rows:
                    d = datetime.strptime(r["due_date"], "%Y-%m-%d").date()
                    label = "ПРОСРОЧЕН" if d < today else ("СЕГОДНЯ" if d == today else "")
                    parts.append(f"№{r['id']} · {escape(r['name'])}\n{escape(r['service'])}\nДедлайн: <b>{d.strftime('%d.%m.%Y')}</b> {label}\nПриоритет: {escape(r['priority'] or 'Обычный')} · {escape(r['status'])}")
                text = "📅 <b>Календарь заказов</b>\n\n" + "\n\n".join(parts)
            else:
                text = "📅 <b>Календарь заказов</b>\n\nДедлайны пока не установлены. Открой заказ и нажми «Установить дедлайн»."
        elif action == "weekly":
            since = datetime.now() - timedelta(days=7)
            order_rows = con.execute("SELECT id,created_at,amount,status FROM orders").fetchall()
            new_count = completed_count = 0
            order_value = 0.0
            for r in order_rows:
                try:
                    created = datetime.strptime(r['created_at'], "%d.%m.%Y %H:%M")
                except (ValueError, TypeError):
                    continue
                if created >= since:
                    new_count += 1
                    order_value += float(r['amount'] or 0)
                    if r['status'] == 'Завершён': completed_count += 1
            payment_rows = con.execute("SELECT amount,created_at FROM payments").fetchall()
            received = 0.0
            for r in payment_rows:
                try:
                    paid_at = datetime.strptime(r['created_at'], "%d.%m.%Y %H:%M")
                except (ValueError, TypeError):
                    continue
                if paid_at >= since:
                    received += float(r['amount'] or 0)
            text = ("📈 <b>Отчёт за последние 7 дней</b>\n\n"
                    f"Новых заказов: <b>{new_count}</b>\n"
                    f"Сумма стоимости новых заказов: <b>{order_value:.2f} ₽</b>\n"
                    f"Завершено заказов из общего списка, созданных за период: <b>{completed_count}</b>\n"
                    f"Зафиксировано поступлений: <b>{received:.2f} ₽</b>\n\n"
                    "<i>Отчёт учитывает даты создания заказов и ручной фиксации платежей.</i>")
        elif action == "reviews":
            stats = con.execute("SELECT COUNT(*) AS n, COALESCE(AVG(rating),0) AS avg_rating FROM reviews").fetchone()
            rows = con.execute(
                "SELECT id,user_id,rating,comment,created_at FROM reviews ORDER BY id DESC LIMIT 15"
            ).fetchall()
            text = (
                "⭐ <b>Отзывы клиентов</b>\n\n"
                f"Всего отзывов: <b>{stats['n']}</b>\n"
                f"Средняя оценка: <b>{stats['avg_rating']:.1f}/5</b>\n\n"
            )
            if rows:
                text += "\n\n".join(
                    f"<b>#{r['id']} · {r['rating']}/5</b> · {escape(r['created_at'])}\n"
                    f"{escape(r['comment'][:250])}\nID клиента: <code>{r['user_id']}</code>"
                    for r in rows
                )
            else:
                text += "Пока отзывов нет."
        elif action == "portfolio":
            rows = con.execute("SELECT id,caption,category FROM portfolio ORDER BY id DESC LIMIT 30").fetchall()
            text = "🗂 <b>Управление портфолио</b>\n\nВыберите работу для просмотра или удаления."
            portfolio_buttons = [[InlineKeyboardButton(
                text=f"{(r['caption'] or 'Без названия')[:30]} · {r['category'] or 'Другое'}",
                callback_data=f"pf:item:{r['id']}"
            )] for r in rows]
            portfolio_buttons.append([InlineKeyboardButton(text="➕ Добавить работу", callback_data="adm:addwork")])
            portfolio_markup = InlineKeyboardMarkup(inline_keyboard=portfolio_buttons)
        elif action == "clients":
            rows = con.execute(
                """SELECT c.full_name,c.username,c.user_id,
                          COUNT(o.id) AS orders_count,
                          COALESCE(SUM(CASE WHEN o.status!='Отменён' THEN o.amount ELSE 0 END),0) AS total_amount
                   FROM clients c LEFT JOIN orders o ON o.user_id=c.user_id
                   GROUP BY c.user_id
                   ORDER BY MAX(o.created_at) DESC, c.first_seen DESC
                   LIMIT 20"""
            ).fetchall()
            text = "👥 <b>База клиентов</b>\\n\\nВыберите клиента, чтобы открыть его карточку."
            client_buttons = [
                [InlineKeyboardButton(
                    text=f"{(r['full_name'] or 'Без имени')[:24]} · {r['orders_count']} зак.",
                    callback_data=f"client:{r['user_id']}"
                )]
                for r in rows
            ]
            if not rows:
                text = "👥 <b>База клиентов</b>\\n\\nПока нет клиентов."
            clients_markup = InlineKeyboardMarkup(inline_keyboard=client_buttons) if client_buttons else None
        else:
            where = "WHERE status='Новый'" if action == "new" else ""
            rows = con.execute(f"SELECT id,name,service,status,created_at,amount FROM orders {where} ORDER BY id DESC LIMIT 15").fetchall()
            text = "📥 <b>Новые заявки</b>\n\n" if action == "new" else "📦 <b>Последние заказы</b>\n\n"
            order_lines = []
            for r in rows:
                paid_row = con.execute("SELECT COALESCE(SUM(amount),0) AS total FROM payments WHERE order_id=?", (r["id"],)).fetchone()
                paid_value = float(paid_row["total"] or 0)
                due_value = max(float(r["amount"] or 0) - paid_value, 0)
                extra = con.execute("SELECT due_date,priority FROM orders WHERE id=?", (r["id"],)).fetchone()
                due_label = datetime.strptime(extra['due_date'], "%Y-%m-%d").strftime("%d.%m.%Y") if extra['due_date'] else "не задан"
                order_lines.append(f"№{r['id']} • {escape(r['name'])}\n{escape(r['service'])}\nСтатус: {escape(r['status'])} • {escape(r['created_at'])}\nПриоритет: {escape(extra['priority'] or 'Обычный')} · Дедлайн: {due_label}\nОплачено: {paid_value:.2f} ₽ · Остаток: {due_value:.2f} ₽")
            text += "\n\n".join(order_lines) or "Заявок пока нет."
    if action == "clients":
        await call.message.answer(text, reply_markup=clients_markup)
    elif action == "portfolio":
        await call.message.answer(text, reply_markup=portfolio_markup)
    else:
        await call.message.answer(text)
    if action in ("new", "orders"):
        with db() as con:
            where = "WHERE status='Новый'" if action == "new" else ""
            ids = con.execute(f"SELECT id FROM orders {where} ORDER BY id DESC LIMIT 15").fetchall()
        for row in ids:
            await call.message.answer(f"Управление заказом №{row['id']}", reply_markup=order_actions(row["id"]))
    await call.answer()

@dp.callback_query(F.data.startswith("client:"))
async def show_client_card(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True)
        return

    user_id = int(call.data.split(":", 1)[1])
    with db() as con:
        client = con.execute(
            "SELECT user_id,username,full_name,first_seen FROM clients WHERE user_id=?",
            (user_id,)
        ).fetchone()
        if not client:
            await call.answer("Клиент не найден", show_alert=True)
            return

        stats = con.execute(
            """SELECT COUNT(*) AS total_orders,
                      SUM(CASE WHEN status='Завершён' THEN 1 ELSE 0 END) AS completed_orders,
                      COALESCE(SUM(CASE WHEN status!='Отменён' THEN amount ELSE 0 END),0) AS total_amount,
                      MAX(created_at) AS last_order
               FROM orders WHERE user_id=?""",
            (user_id,)
        ).fetchone()
        orders = con.execute(
            """SELECT o.id,o.service,o.status,o.created_at,o.amount,
                      COALESCE((SELECT SUM(p.amount) FROM payments p WHERE p.order_id=o.id),0) AS paid
               FROM orders o WHERE o.user_id=? ORDER BY o.id DESC LIMIT 10""",
            (user_id,)
        ).fetchall()
        latest_contact = con.execute(
            "SELECT contact FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 1",
            (user_id,)
        ).fetchone()

    username = f"@{escape(client['username'])}" if client["username"] else "не указан"
    contact = escape(latest_contact["contact"]) if latest_contact else "пока нет"
    history = "\\n\\n".join(
        f"№{r['id']} · {escape(r['service'])}\\n"
        f"Статус: {escape(r['status'])} · {r['amount'] or 0:.0f} ₽\\n"
        f"Дата: {escape(r['created_at'])}"
        for r in orders
    ) or "Заказов пока нет."

    text = (
        "👤 <b>Карточка клиента</b>\\n\\n"
        f"Имя: <b>{escape(client['full_name'] or 'Не указано')}</b>\\n"
        f"Telegram: {username}\\n"
        f"ID: <code>{user_id}</code>\\n"
        f"Контакт из последней заявки: {contact}\\n\\n"
        f"Всего заказов: <b>{stats['total_orders'] or 0}</b>\\n"
        f"Завершено: <b>{stats['completed_orders'] or 0}</b>\\n"
        f"Сумма неотменённых заказов: <b>{stats['total_amount']:.0f} ₽</b>\\n"
        f"Последний заказ: {escape(stats['last_order'] or 'нет')}\\n\\n"
        "<b>История заказов:</b>\\n" + history
    )
    await call.message.answer(
        text,
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="↩️ К списку клиентов", callback_data="adm:clients")]
        ])
    )
    await call.answer()


@dp.message()
async def fallback(message: Message):
    await message.answer("Выберите раздел в меню или отправьте /start.", reply_markup=main_kb())

async def payment_reminder_loop():
    """Send a polite unpaid-balance reminder no more often than every 3 days."""
    while True:
        await asyncio.sleep(3600)
        now = datetime.now()
        cutoff = (now - timedelta(days=3)).isoformat(timespec="minutes")
        with db() as con:
            rows = con.execute(
                "SELECT o.id, o.user_id, o.amount, o.last_reminder_at, "
                "COALESCE((SELECT SUM(p.amount) FROM payments p WHERE p.order_id=o.id),0) AS paid "
                "FROM orders o WHERE o.status NOT IN ('Завершён','Отменён') AND o.amount>0 "
                "AND (o.last_reminder_at IS NULL OR o.last_reminder_at<=?)",
                (cutoff,)
            ).fetchall()
        for row in rows:
            total = float(row["amount"] or 0)
            paid = float(row["paid"] or 0)
            balance = max(total - paid, 0)
            if balance <= 0.00001:
                continue
            try:
                await bot.send_message(
                    row["user_id"],
                    f"🟠 <b>KIMO PRODUCTION</b>\nНапоминаем об оплате заказа №{row['id']}.\n"
                    f"Стоимость заказа: {total:.2f} ₽\nУже оплачено: {paid:.2f} ₽\n"
                    f"Остаток к оплате: <b>{balance:.2f} ₽</b>\n\n"
                    "Если вы уже внесли оплату, пожалуйста, не учитывайте это сообщение."
                )
            except Exception as exc:
                logging.info("Не удалось отправить напоминание по заказу %s: %s", row["id"], exc)
            finally:
                # Record the attempt so a blocked/unavailable chat is not retried hourly.
                with db() as con:
                    con.execute("UPDATE orders SET last_reminder_at=? WHERE id=?",
                                (now.isoformat(timespec="minutes"), row["id"]))

async def main():
    init_db()
    reminder_task = asyncio.create_task(payment_reminder_loop())
    try:
        await dp.start_polling(bot)
    finally:
        reminder_task.cancel()
        try:
            await reminder_task
        except asyncio.CancelledError:
            pass

if __name__ == "__main__":
    asyncio.run(main())
