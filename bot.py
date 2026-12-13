import os
import asyncio
import logging
import sqlite3
from datetime import datetime
from html import escape

from aiogram import Bot, Dispatcher, F
from aiogram.filters import CommandStart, Command
from aiogram.types import Message, CallbackQuery, ReplyKeyboardMarkup, KeyboardButton, InlineKeyboardMarkup, InlineKeyboardButton
from aiogram.fsm.state import StatesGroup, State
from aiogram.fsm.context import FSMContext
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

TOKEN = os.getenv("BOT_TOKEN", "").strip()
ADMIN_ID = int(os.getenv("ADMIN_ID", "0"))
DB_PATH = os.getenv("DB_PATH", "kimo_crm.sqlite3")

if not TOKEN:
    raise RuntimeError("Не задан BOT_TOKEN в переменных окружения.")
if not ADMIN_ID:
    raise RuntimeError("Не задан ADMIN_ID в переменных окружения.")

logging.basicConfig(level=logging.INFO)
bot = Bot(TOKEN, default=DefaultBotProperties(parse_mode=ParseMode.HTML))
dp = Dispatcher()

SERVICES = [
    ("🎨 Дизайн и графика", "Логотипы, афиши, баннеры, обложки и рекламные материалы."),
    ("🎬 Видеомонтаж", "Монтаж роликов, Shorts, Reels и нарезок для YouTube."),
    ("🌐 Создание сайтов", "Современные сайты и landing page для проектов и бизнеса."),
    ("📊 Презентации", "Презентации для бизнеса, учёбы и личных проектов."),
    ("🤖 Telegram-боты", "Боты для заявок, клиентского сервиса и автоматизации."),
]
PRICE_TEXT = (
    "💰 <b>Прайс-лист KIMO PRODUCTION</b>\n\n"
    "Стоимость рассчитывается по задаче и объёму работы.\n"
    "Ориентировочные категории:\n"
    "• Дизайн и графика — от 500 ₽\n"
    "• Видеомонтаж — от 1 000 ₽\n"
    "• Презентации — от 1 000 ₽\n"
    "• Сайты — от 5 000 ₽\n"
    "• Telegram-боты — от 3 000 ₽\n\n"
    "Итоговую стоимость подтвердит менеджер после обсуждения задачи."
)
PORTFOLIO_TEXT = (
    "🖼 <b>Портфолио KIMO PRODUCTION</b>\n\n"
    "Здесь будут собраны наши работы по дизайну, монтажу, сайтам, презентациям и ботам.\n"
    "Раздел можно наполнить примерами и ссылками через обновление проекта."
)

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
            status TEXT NOT NULL DEFAULT 'Новый', created_at TEXT NOT NULL
        )""")

def main_kb():
    return ReplyKeyboardMarkup(
        keyboard=[
            [KeyboardButton(text="🟠 Услуги"), KeyboardButton(text="💰 Прайс-лист")],
            [KeyboardButton(text="🖼 Портфолио"), KeyboardButton(text="📝 Оформить заказ")],
            [KeyboardButton(text="📦 Мои заказы"), KeyboardButton(text="📞 Связаться с нами")],
        ], resize_keyboard=True
    )

def admin_kb():
    return InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📥 Новые заявки", callback_data="admin_new")],
        [InlineKeyboardButton(text="📦 Все заказы", callback_data="admin_orders")],
        [InlineKeyboardButton(text="👥 Клиенты", callback_data="admin_clients")],
        [InlineKeyboardButton(text="📊 Статистика", callback_data="admin_stats")],
    ])

def status_kb(order_id):
    statuses = ["Рассматривается", "Согласование", "В работе", "Завершён", "Отменён"]
    rows = [[InlineKeyboardButton(text=f"➡️ {s}", callback_data=f"status:{order_id}:{s}")] for s in statuses]
    return InlineKeyboardMarkup(inline_keyboard=rows)

class OrderForm(StatesGroup):
    name = State()
    service = State()
    description = State()
    budget = State()
    contact = State()

async def register_client(user):
    with db() as con:
        con.execute(
            "INSERT INTO clients(user_id, username, full_name, first_seen) VALUES(?,?,?,?) "
            "ON CONFLICT(user_id) DO UPDATE SET username=excluded.username, full_name=excluded.full_name",
            (user.id, user.username or "", user.full_name, datetime.now().isoformat(timespec="minutes"))
        )

@dp.message(CommandStart())
async def start(message: Message, state: FSMContext):
    await state.clear()
    await register_client(message.from_user)
    await message.answer(
        "🟠 <b>KIMO PRODUCTION</b>\n"
        "Digital-студия полного цикла.\n\n"
        "Дизайн • Монтаж • Сайты • Презентации • Telegram-боты\n\n"
        "Выберите нужный раздел в меню или оформите заявку.",
        reply_markup=main_kb()
    )

@dp.message(Command("admin"))
async def admin(message: Message):
    if message.from_user.id != ADMIN_ID:
        return
    await message.answer("🟠 <b>Панель администратора KIMO PRODUCTION</b>", reply_markup=admin_kb())

@dp.message(F.text == "🟠 Услуги")
async def services(message: Message):
    text = "🟠 <b>Наши услуги</b>\n\n" + "\n\n".join(f"<b>{escape(n)}</b>\n{escape(d)}" for n,d in SERVICES)
    await message.answer(text)

@dp.message(F.text == "💰 Прайс-лист")
async def price(message: Message):
    await message.answer(PRICE_TEXT)

@dp.message(F.text == "🖼 Портфолио")
async def portfolio(message: Message):
    await message.answer(PORTFOLIO_TEXT)

@dp.message(F.text == "📞 Связаться с нами")
async def contact(message: Message):
    await message.answer("📞 Напишите нам в личные сообщения: @YOUR_USERNAME\nЗамените @YOUR_USERNAME на контакт студии в файле bot.py.")

@dp.message(F.text == "📝 Оформить заказ")
async def order_start(message: Message, state: FSMContext):
    await state.set_state(OrderForm.name)
    await message.answer("📝 <b>Новая заявка</b>\nКак вас зовут?")

@dp.message(OrderForm.name)
async def order_name(message: Message, state: FSMContext):
    await state.update_data(name=message.text.strip())
    await state.set_state(OrderForm.service)
    buttons = [[KeyboardButton(text=n)] for n,_ in SERVICES]
    buttons.append([KeyboardButton(text="Другая услуга")])
    await message.answer("Какая услуга вас интересует?", reply_markup=ReplyKeyboardMarkup(keyboard=buttons, resize_keyboard=True))

@dp.message(OrderForm.service)
async def order_service(message: Message, state: FSMContext):
    await state.update_data(service=message.text.strip())
    await state.set_state(OrderForm.description)
    await message.answer("Кратко опишите задачу: что нужно сделать и какие есть пожелания?", reply_markup=main_kb())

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
            "INSERT INTO orders(user_id,name,contact,service,description,budget,status,created_at) VALUES(?,?,?,?,?,?,?,?)",
            (user.id, data["name"], message.text.strip(), data["service"], data["description"],
             data["budget"], "Новый", datetime.now().strftime("%d.%m.%Y %H:%M"))
        )
        order_id = cur.lastrowid
    await state.clear()
    await message.answer(
        f"✅ Заявка №{order_id} отправлена!\n"
        "Менеджер свяжется с вами после рассмотрения.",
        reply_markup=main_kb()
    )
    admin_text = (
        f"🆕 <b>Новая заявка №{order_id}</b>\n\n"
        f"Клиент: {escape(data['name'])}\n"
        f"Telegram: @{escape(user.username or 'не указан')} (ID: <code>{user.id}</code>)\n"
        f"Контакт: {escape(message.text.strip())}\n"
        f"Услуга: {escape(data['service'])}\n"
        f"Задача: {escape(data['description'])}\n"
        f"Бюджет: {escape(data['budget'])}\n"
        f"Дата: {datetime.now().strftime('%d.%m.%Y %H:%M')}"
    )
    await bot.send_message(ADMIN_ID, admin_text, reply_markup=status_kb(order_id))

@dp.message(F.text == "📦 Мои заказы")
async def my_orders(message: Message):
    with db() as con:
        rows = con.execute("SELECT id, service, status, created_at FROM orders WHERE user_id=? ORDER BY id DESC LIMIT 10",
                           (message.from_user.id,)).fetchall()
    if not rows:
        await message.answer("У вас пока нет оформленных заказов.")
        return
    text = "📦 <b>Ваши заказы</b>\n\n" + "\n\n".join(
        f"№{r['id']} — {escape(r['service'])}\nСтатус: <b>{escape(r['status'])}</b>\nДата: {escape(r['created_at'])}" for r in rows
    )
    await message.answer(text)

@dp.callback_query(F.data.startswith("status:"))
async def change_status(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True)
        return
    _, oid, status = call.data.split(":", 2)
    with db() as con:
        row = con.execute("SELECT user_id FROM orders WHERE id=?", (int(oid),)).fetchone()
        if not row:
            await call.answer("Заказ не найден", show_alert=True)
            return
        con.execute("UPDATE orders SET status=? WHERE id=?", (status, int(oid)))
    try:
        await bot.send_message(row["user_id"], f"📦 Статус вашего заказа №{oid} обновлён: <b>{escape(status)}</b>.")
    except Exception:
        pass
    await call.message.answer(f"✅ Заказ №{oid}: статус изменён на «{escape(status)}».")
    await call.answer("Статус обновлён")

@dp.callback_query(F.data.startswith("admin_"))
async def admin_actions(call: CallbackQuery):
    if call.from_user.id != ADMIN_ID:
        await call.answer("Нет доступа", show_alert=True)
        return
    action = call.data
    with db() as con:
        if action == "admin_stats":
            orders = con.execute("SELECT COUNT(*) n FROM orders").fetchone()["n"]
            clients = con.execute("SELECT COUNT(*) n FROM clients").fetchone()["n"]
            active = con.execute("SELECT COUNT(*) n FROM orders WHERE status NOT IN ('Завершён','Отменён')").fetchone()["n"]
            text = f"📊 <b>Статистика</b>\n\nВсего клиентов: {clients}\nВсего заявок: {orders}\nАктивных заказов: {active}"
        elif action == "admin_clients":
            rows = con.execute("SELECT full_name, username, user_id FROM clients ORDER BY first_seen DESC LIMIT 20").fetchall()
            text = "👥 <b>Последние клиенты</b>\n\n" + ("\n".join(f"{escape(r['full_name'])} — @{escape(r['username'] or 'нет')} (ID: <code>{r['user_id']}</code>)" for r in rows) or "Пока нет клиентов.")
        else:
            condition = "WHERE status='Новый'" if action == "admin_new" else ""
            rows = con.execute(f"SELECT id, name, service, status, created_at FROM orders {condition} ORDER BY id DESC LIMIT 15").fetchall()
            text = "📥 <b>Новые заявки</b>\n\n" if action == "admin_new" else "📦 <b>Последние заказы</b>\n\n"
            text += "\n\n".join(f"№{r['id']} • {escape(r['name'])}\n{escape(r['service'])}\nСтатус: {escape(r['status'])} • {escape(r['created_at'])}" for r in rows) or "Заявок пока нет."
    await call.message.answer(text)
    await call.answer()

@dp.message()
async def fallback(message: Message):
    await message.answer("Выберите раздел в меню ниже или нажмите /start.", reply_markup=main_kb())

async def main():
    init_db()
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
