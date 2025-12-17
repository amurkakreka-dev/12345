import os
import re
import csv
import io
import json
import sqlite3
import logging
import threading
import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone, timedelta
from typing import Optional, Dict, Any, List, Tuple, Union

from telegram import Update, InlineKeyboardButton, InlineKeyboardMarkup
from telegram.constants import ParseMode
from telegram.ext import (
    Application,
    CommandHandler,
    CallbackQueryHandler,
    MessageHandler,
    ConversationHandler,
    ContextTypes,
    filters,
    PicklePersistence,
    PersistenceInput,
)
from telegram.error import BadRequest

# ============================================================================
# КОНФИГ
# ============================================================================
# Используем переменные окружения, но оставляем fallback для удобства запуска
BOT_TOKEN = os.getenv("BOT_TOKEN", "8079824794:AAG9R1j53V_FH8BaOiX8c37-GYecH9BpZ_Q").strip()
DB_PATH = os.getenv("BOT_DB_PATH", "bot.db").strip()
PROJECT_CHANNEL_URL = os.getenv("PROJECT_CHANNEL_URL", "").strip()
PROJECT_NAME = os.getenv("PROJECT_NAME", "ProParkingInvest").strip()
ADMIN_CHAT_ID = os.getenv("ADMIN_CHAT_ID", "").strip()
if ADMIN_CHAT_ID.isdigit():
    ADMIN_CHAT_ID = int(ADMIN_CHAT_ID)
else:
    ADMIN_CHAT_ID = None

# Conversation states
LEAD_NAME, LEAD_PHONE, LEAD_BUDGET, LEAD_GOAL = range(4)
QUIZ_Q1, QUIZ_Q2, QUIZ_Q3 = range(10, 13)

# Ограничения
MAX_TEXT_LOG = 500
MAX_ACTION_VALUE = 1000
MAX_NAME_LEN = 120

# ============================================================================
# ЛОГИРОВАНИЕ
# ============================================================================
# Настраиваем логирование в файл и в консоль
logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=logging.INFO,
    handlers=[
        logging.StreamHandler(),
        logging.FileHandler("bot.log", encoding="utf-8")
    ]
)
logger = logging.getLogger("ProjectGuideBot")
# Снижаем шум от библиотек
logging.getLogger("httpx").setLevel(logging.WARNING)

# ============================================================================
# ТЕКСТЫ
# ============================================================================
TEXTS = {
    "start": (
        f"**{PROJECT_NAME}**\n"
        "Справочник проекта и консультация по участию в городских электронных торгах Москвы.\n\n"
        "Мы оказываем **агентское сопровождение** сделок по парковочным местам и коммерческой недвижимости: "
        "от постановки задачи до оформления результата.\n\n"
        "📌 **Важно**\n"
        "• Бот — информационный сервис и воронка доверия.\n"
        "• Мы не являемся инвестиционным сервисом.\n"
        "• Доходность не гарантируется.\n"
        "• В отдельных подтверждённых кейсах доходность **достигала 40%+**, но прошлые результаты "
        "не гарантируют будущие."
    ),
    "menu_title": "Главное меню:",
    "how": (
        "**Как выстроено сопровождение:**\n"
        "1) Короткая диагностика целей и ограничений\n"
        "2) Подбор лотов и первичная оценка рисков по открытым данным\n"
        "3) Проверка документации лота (в рамках доступной информации)\n"
        "4) Подготовка и подача заявки, участие в торгах\n"
        "5) Оформление результата\n"
        "6) Дальнейшие шаги (аренда/продажа) — при необходимости\n\n"
        "Готовы пройти квиз за 1 минуту и получить следующий шаг?"
    ),
    "parking": (
        "**Парковочные места — рабочий сценарий для старта:**\n"
        "• Понятный тип недвижимости\n"
        "• Быстрее цикл принятия решения\n"
        "• Потенциал аренды/перепродажи зависит от локации, условий торгов и спроса\n\n"
        "Если вы сообщите цель и бюджет — мы подскажем наиболее рациональный маршрут."
    ),
    "bonuses": (
        "**Что вы получаете на старте:**\n"
        "• Первичная консультация\n"
        "• Краткая памятка по этапам участия\n"
        "• Мини-анализ выбранного лота по открытым данным\n\n"
        "Дальнейший объём работ фиксируется в агентском договоре."
    ),
    "cases": (
        "**Кейсы:**\n"
        "Подтверждённые кейсы публикуются по мере подготовки материалов (без персональных данных).\n\n"
        "Сейчас: пройдите квиз и оставьте заявку — получите следующий шаг по вашему сценарию."
    ),
    "faq": (
        "**FAQ**\n\n"
        "**1) Законно ли участие через агента?**\n"
        "Да. Агент действует на основании агентского договора в рамках законодательства РФ.\n\n"
        "**2) Гарантируете ли вы доходность?**\n"
        "Нет. Мы оказываем услугу сопровождения. Финансовый результат зависит от объекта, торгов и рынка.\n\n"
        "**3) Откуда формулировка “40%+”?**\n"
        "По отдельным подтверждённым сделкам показатель достигал 40%+. Это не обещание и не гарантия.\n\n"
        "**4) Кто платит задаток и куда?**\n"
        "Задаток перечисляется по правилам конкретных торгов в интересах Принципала.\n\n"
        "**5) Вознаграждение агента?**\n"
        "Условия фиксируются в договоре."
    ),
    "legal": (
        "**Юридическая информация (кратко):**\n"
        "• Мы оказываем агентские услуги по сопровождению участия в торгах.\n"
        "• Бот носит информационный характер.\n"
        "• Доходность не гарантируется.\n"
        "• Условия и расчёты закрепляются агентским договором.\n"
    ),
    "guide": (
        "**Справочник проекта:**\n"
        "• Как устроены торги\n"
        "• Документы и этапы\n"
        "• Типовые ошибки\n"
        "• Термины\n\n"
        "Раздел пополняется. Для персонального маршрута — квиз или заявка."
    ),
    "lead_intro": (
        "**Заявка на консультацию**\n"
        "Ответьте на несколько вопросов.\n"
        "_Отмена в любой момент: /cancel_"
    ),
    "quiz_intro": (
        "**Квиз (1 минута)**\n"
        "Цель — понять ваш сценарий и предложить следующий шаг.\n"
        "_Отмена в любой момент: /cancel_"
    ),
    "cancelled": "Ок. Действие отменено. Возвращаю в меню.",
    "tech_error": "Техническая ошибка. Откройте /menu и попробуйте снова.",
}

# ============================================================================
# БАЗА ДАННЫХ (Асинхронная обертка над SQLite)
# ============================================================================
class Database:
    def __init__(self, path: str):
        self.path = path
        self.lock = threading.Lock()
        self.executor = ThreadPoolExecutor(max_workers=1) # Serialized writes via single thread
        self.init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path, check_same_thread=False, timeout=15)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA synchronous=NORMAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        return conn

    def init_db(self) -> None:
        """Initialize database synchronously at startup."""
        with self.lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        telegram_id INTEGER UNIQUE NOT NULL,
                        username TEXT,
                        first_name TEXT,
                        last_name TEXT,
                        language_code TEXT,
                        first_seen TEXT NOT NULL,
                        last_seen TEXT NOT NULL
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS actions_log (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        telegram_id INTEGER NOT NULL,
                        action_type TEXT NOT NULL,
                        action_value TEXT,
                        timestamp TEXT NOT NULL
                    )
                    """
                )
                cur.execute(
                    """
                    CREATE TABLE IF NOT EXISTS leads (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        telegram_id INTEGER NOT NULL,
                        name TEXT NOT NULL,
                        phone TEXT NOT NULL,
                        budget TEXT NOT NULL,
                        goal TEXT NOT NULL,
                        meta TEXT,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                # Indexes
                cur.execute("CREATE INDEX IF NOT EXISTS idx_users_tid ON users(telegram_id)")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_actions_tid_ts ON actions_log(telegram_id, timestamp)")
                cur.execute("CREATE INDEX IF NOT EXISTS idx_leads_ts ON leads(created_at)")
                conn.commit()
            finally:
                conn.close()

    def _execute_sync(self, sql: str, params: Tuple[Any, ...]) -> None:
        with self.lock:
            conn = self._connect()
            try:
                conn.execute(sql, params)
                conn.commit()
            except sqlite3.OperationalError as e:
                logger.error(f"DB Execute Error: {e}")
                raise
            finally:
                conn.close()

    def _query_sync(self, sql: str, params: Tuple[Any, ...]) -> List[Dict[str, Any]]:
        with self.lock:
            conn = self._connect()
            try:
                cur = conn.cursor()
                cur.execute(sql, params)
                return [dict(row) for row in cur.fetchall()]
            except sqlite3.OperationalError as e:
                logger.error(f"DB Query Error: {e}")
                return []
            finally:
                conn.close()

    async def execute(self, sql: str, params: Tuple[Any, ...] = ()) -> None:
        loop = asyncio.get_running_loop()
        await loop.run_in_executor(self.executor, self._execute_sync, sql, params)

    async def query(self, sql: str, params: Tuple[Any, ...] = ()) -> List[Dict[str, Any]]:
        loop = asyncio.get_running_loop()
        return await loop.run_in_executor(self.executor, self._query_sync, sql, params)

db = Database(DB_PATH)

# ============================================================================
# ВСПОМОГАТЕЛЬНЫЕ ФУНКЦИИ
# ============================================================================
def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

async def upsert_user(update: Update) -> None:
    u = update.effective_user
    if not u:
        return
    now = utc_now_iso()
    
    rows = await db.query("SELECT telegram_id FROM users WHERE telegram_id = ?", (u.id,))
    if not rows:
        await db.execute(
            """
            INSERT INTO users (telegram_id, username, first_name, last_name, language_code, first_seen, last_seen)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (u.id, u.username, u.first_name, u.last_name, u.language_code, now, now),
        )
    else:
        await db.execute(
            "UPDATE users SET username=?, first_name=?, last_name=?, language_code=?, last_seen=? WHERE telegram_id=?",
            (u.username, u.first_name, u.last_name, u.language_code, now, u.id),
        )

async def log_action(update: Update, action_type: str, action_value: Optional[str] = None) -> None:
    u = update.effective_user
    if not u:
        return
    value = (action_value or "")[:MAX_ACTION_VALUE]
    await db.execute(
        "INSERT INTO actions_log (telegram_id, action_type, action_value, timestamp) VALUES (?, ?, ?, ?)",
        (u.id, action_type, value, utc_now_iso()),
    )

async def save_lead_db(telegram_id: int, name: str, phone: str, budget: str, goal: str, meta: Optional[Dict] = None) -> None:
    await db.execute(
        """
        INSERT INTO leads (telegram_id, name, phone, budget, goal, meta, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            telegram_id,
            name.strip()[:MAX_NAME_LEN],
            phone.strip(),
            budget.strip()[:120],
            goal.strip()[:120],
            json.dumps(meta or {}, ensure_ascii=False)[:4000],
            utc_now_iso(),
        ),
    )

def normalize_phone(phone: str) -> Optional[str]:
    cleaned = re.sub(r"[^\d+]", "", (phone or "").strip())
    # Basic logic for RU numbers, can be expanded
    if re.fullmatch(r"8\d{10}", cleaned):
        cleaned = "+7" + cleaned[1:]
    elif re.fullmatch(r"7\d{10}", cleaned):
        cleaned = "+7" + cleaned[1:]
    elif re.fullmatch(r"9\d{9}", cleaned): # Case where user enters 999... without prefix
        cleaned = "+7" + cleaned
    
    if re.fullmatch(r"\+7\d{10}", cleaned):
        return cleaned
    # Allow international numbers roughly
    if re.fullmatch(r"\+\d{10,15}", cleaned):
        return cleaned
    return None

def is_admin(update: Update) -> bool:
    u = update.effective_user
    return bool(ADMIN_CHAT_ID and u and u.id == ADMIN_CHAT_ID)

# ============================================================================
# UI / KEYBOARDS
# ============================================================================
def main_menu_kb() -> InlineKeyboardMarkup:
    rows = [
        [InlineKeyboardButton("📌 Как устроено сопровождение", callback_data="menu:how")],
        [InlineKeyboardButton("🅿️ Парковочные места", callback_data="menu:parking")],
        [InlineKeyboardButton("🎁 Что вы получаете", callback_data="menu:bonuses")],
        [InlineKeyboardButton("🏆 Кейсы", callback_data="menu:cases")],
        [InlineKeyboardButton("❓ FAQ", callback_data="menu:faq")],
        [InlineKeyboardButton("📚 Справочник проекта", callback_data="menu:guide")],
        [InlineKeyboardButton("🧭 Пройти квиз (1 мин)", callback_data="quiz:start")],
        [InlineKeyboardButton("✍️ Заявка на консультацию", callback_data="lead:start")],
        [InlineKeyboardButton("⚖️ Юридическая информация", callback_data="menu:legal")],
    ]
    if PROJECT_CHANNEL_URL:
        rows.append([InlineKeyboardButton("📣 Канал проекта", url=PROJECT_CHANNEL_URL)])
    return InlineKeyboardMarkup(rows)

def back_to_menu_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup([[InlineKeyboardButton("⬅️ В меню", callback_data="menu:home")]])

async def safe_edit_or_send(query, update: Update, text: str, kb: Optional[InlineKeyboardMarkup] = None):
    try:
        if query:
            await query.edit_message_text(text=text, reply_markup=kb, parse_mode=ParseMode.MARKDOWN)
        else:
            await update.effective_chat.send_message(text=text, reply_markup=kb, parse_mode=ParseMode.MARKDOWN)
    except BadRequest as e:
        if "Message is not modified" in str(e):
            return # Ignore if nothing changed
        # If edit fails (e.g. message too old), send new message
        await update.effective_chat.send_message(text=text, reply_markup=kb, parse_mode=ParseMode.MARKDOWN)
    except Exception as e:
        logger.error(f"UI Error: {e}")
        # Last resort fallback
        try:
            await update.effective_chat.send_message(text=text, reply_markup=kb, parse_mode=ParseMode.MARKDOWN)
        except Exception:
            pass

# ============================================================================
# COMMAND HANDLERS
# ============================================================================
async def cmd_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await upsert_user(update)
    await log_action(update, "command", "/start")
    await update.effective_chat.send_message(TEXTS["start"], reply_markup=main_menu_kb(), parse_mode=ParseMode.MARKDOWN)

async def cmd_menu(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await upsert_user(update)
    await log_action(update, "command", "/menu")
    await update.effective_chat.send_message(TEXTS["menu_title"], reply_markup=main_menu_kb())

async def cmd_help(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await upsert_user(update)
    await log_action(update, "command", "/help")
    txt = (
        "**Команды:**\n"
        "/start — запуск\n"
        "/menu — главное меню\n"
        "/cancel — отмена действия\n"
    )
    if is_admin(update):
        txt += "\n**Admin:**\n/stats YYYY-MM-DD YYYY-MM-DD\n/export YYYY-MM-DD YYYY-MM-DD"
    
    await update.effective_chat.send_message(txt, parse_mode=ParseMode.MARKDOWN)

async def cmd_cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await upsert_user(update)
    await log_action(update, "command", "/cancel")
    await update.effective_chat.send_message(TEXTS["cancelled"], reply_markup=main_menu_kb())
    return ConversationHandler.END

# ============================================================================
# ADMIN HANDLERS
# ============================================================================
async def cmd_stats(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        return
    
    args = context.args
    if not args or len(args) < 2:
        await update.effective_chat.send_message("Usage: /stats YYYY-MM-DD YYYY-MM-DD")
        return
    
    try:
        start_date = args[0]
        end_date = (datetime.strptime(args[1], "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")
        
        users_cnt = (await db.query("SELECT COUNT(*) as c FROM users WHERE first_seen >= ? AND first_seen < ?", (start_date, end_date)))[0]['c']
        actions_cnt = (await db.query("SELECT COUNT(*) as c FROM actions_log WHERE timestamp >= ? AND timestamp < ?", (start_date, end_date)))[0]['c']
        leads_cnt = (await db.query("SELECT COUNT(*) as c FROM leads WHERE created_at >= ? AND created_at < ?", (start_date, end_date)))[0]['c']

        await update.effective_chat.send_message(
            f"📊 **Статистика** ({args[0]} - {args[1]})\n\n"
            f"👤 Новые пользователи: {users_cnt}\n"
            f"🎬 Действия: {actions_cnt}\n"
            f"📝 Заявки: {leads_cnt}",
            parse_mode=ParseMode.MARKDOWN
        )
    except Exception as e:
        await update.effective_chat.send_message(f"Error: {e}")

async def cmd_export(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    if not is_admin(update):
        return

    args = context.args
    if not args or len(args) < 2:
        await update.effective_chat.send_message("Usage: /export YYYY-MM-DD YYYY-MM-DD")
        return

    try:
        start_date = args[0]
        end_date = (datetime.strptime(args[1], "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%d")

        # Export Users
        users = await db.query("SELECT * FROM users WHERE first_seen >= ? AND first_seen < ?", (start_date, end_date))
        if users:
            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=users[0].keys())
            writer.writeheader()
            writer.writerows(users)
            await update.effective_chat.send_document(
                document=io.BytesIO(buf.getvalue().encode('utf-8')),
                filename=f"users_{start_date}_{args[1]}.csv",
                caption="Users Export"
            )
        
        # Export Leads
        leads = await db.query("SELECT * FROM leads WHERE created_at >= ? AND created_at < ?", (start_date, end_date))
        if leads:
            buf = io.StringIO()
            writer = csv.DictWriter(buf, fieldnames=leads[0].keys())
            writer.writeheader()
            writer.writerows(leads)
            await update.effective_chat.send_document(
                document=io.BytesIO(buf.getvalue().encode('utf-8')),
                filename=f"leads_{start_date}_{args[1]}.csv",
                caption="Leads Export"
            )
        else:
            await update.effective_chat.send_message("No leads found for this period.")

    except Exception as e:
        await update.effective_chat.send_message(f"Error: {e}")

# ============================================================================
# MENU HANDLER
# ============================================================================
async def on_menu_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    await upsert_user(update)
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    await log_action(update, "button", data)

    if data == "menu:home":
        await safe_edit_or_send(query, update, TEXTS["start"], main_menu_kb())
        return

    mapping = {
        "menu:how": "how",
        "menu:parking": "parking",
        "menu:bonuses": "bonuses",
        "menu:cases": "cases",
        "menu:faq": "faq",
        "menu:legal": "legal",
        "menu:guide": "guide",
    }
    
    if data in mapping:
        key = mapping[data]
        kb = back_to_menu_kb()
        if key == "how":
            kb = InlineKeyboardMarkup([
                [InlineKeyboardButton("🧭 Пройти квиз", callback_data="quiz:start")],
                [InlineKeyboardButton("✍️ Заявка на консультацию", callback_data="lead:start")],
                [InlineKeyboardButton("⬅️ В меню", callback_data="menu:home")],
            ])
        await safe_edit_or_send(query, update, TEXTS[key], kb)
    else:
        # Fallback for unknown buttons
        await safe_edit_or_send(query, update, TEXTS["start"], main_menu_kb())

# ============================================================================
# QUIZ CONVERSATION
# ============================================================================
async def quiz_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await upsert_user(update)
    query = update.callback_query
    await query.answer()
    await log_action(update, "button", "quiz:start")

    context.user_data["quiz"] = {}
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("Аренда", callback_data="quiz:q1:Аренда"),
         InlineKeyboardButton("Перепродажа", callback_data="quiz:q1:Перепродажа")],
        [InlineKeyboardButton("Пока изучаю", callback_data="quiz:q1:Пока изучаю")],
        [InlineKeyboardButton("⬅️ Отмена", callback_data="quiz:cancel")],
    ])
    await safe_edit_or_send(query, update, TEXTS["quiz_intro"] + "\n\n**Вопрос 1/3:** ваша цель?", kb)
    return QUIZ_Q1

async def quiz_q1(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data
    
    if data == "quiz:cancel":
        await safe_edit_or_send(query, update, TEXTS["cancelled"], main_menu_kb())
        return ConversationHandler.END

    goal = data.split(":")[-1]
    context.user_data["quiz"]["goal"] = goal
    
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("до 2 млн ₽", callback_data="quiz:q2:до 2 млн"),
         InlineKeyboardButton("2–5 млн ₽", callback_data="quiz:q2:2–5 млн")],
        [InlineKeyboardButton("5–10 млн ₽", callback_data="quiz:q2:5–10 млн"),
         InlineKeyboardButton("10+ млн ₽", callback_data="quiz:q2:10+ млн")],
        [InlineKeyboardButton("⬅️ Отмена", callback_data="quiz:cancel")],
    ])
    await safe_edit_or_send(query, update, "**Вопрос 2/3:** ваш бюджет?", kb)
    return QUIZ_Q2

async def quiz_q2(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data
    
    if data == "quiz:cancel":
        await safe_edit_or_send(query, update, TEXTS["cancelled"], main_menu_kb())
        return ConversationHandler.END

    budget = data.split(":")[-1]
    context.user_data["quiz"]["budget"] = budget
    
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("До 2 недель", callback_data="quiz:q3:До 2 недель"),
         InlineKeyboardButton("1 месяц", callback_data="quiz:q3:1 месяц")],
        [InlineKeyboardButton("2–3 месяца", callback_data="quiz:q3:2–3 месяца"),
         InlineKeyboardButton("3+ месяцев", callback_data="quiz:q3:3+ месяцев")],
        [InlineKeyboardButton("⬅️ Отмена", callback_data="quiz:cancel")],
    ])
    await safe_edit_or_send(query, update, "**Вопрос 3/3:** срок решения?", kb)
    return QUIZ_Q3

async def quiz_q3(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data
    
    if data == "quiz:cancel":
        await safe_edit_or_send(query, update, TEXTS["cancelled"], main_menu_kb())
        return ConversationHandler.END

    horizon = data.split(":")[-1]
    context.user_data["quiz"]["horizon"] = horizon
    
    q = context.user_data["quiz"]
    summary = (
        "✅ **Готово. Рекомендованный шаг:**\n\n"
        f"**Цель:** {q.get('goal')}\n"
        f"**Бюджет:** {q.get('budget')}\n"
        f"**Срок:** {horizon}\n\n"
        "Оставьте заявку на консультацию, чтобы мы подобрали лоты под ваши параметры."
    )
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("✍️ Оставить заявку", callback_data="lead:start")],
        [InlineKeyboardButton("⬅️ В меню", callback_data="menu:home")],
    ])
    await safe_edit_or_send(query, update, summary, kb)
    await log_action(update, "quiz_complete", json.dumps(q, ensure_ascii=False))
    return ConversationHandler.END

# ============================================================================
# LEAD FORM CONVERSATION
# ============================================================================
async def lead_start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await upsert_user(update)
    query = update.callback_query
    if query:
        await query.answer()
    await log_action(update, "button", "lead:start")
    
    context.user_data["lead"] = {}
    
    # If starting from callback
    if query:
        await safe_edit_or_send(query, update, TEXTS["lead_intro"] + "\n\n**Введите ваше имя:**", None)
    else:
        await update.effective_chat.send_message(TEXTS["lead_intro"] + "\n\n**Введите ваше имя:**", parse_mode=ParseMode.MARKDOWN)
        
    return LEAD_NAME

async def lead_name_step(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = (update.message.text or "").strip()
    if len(text) < 2:
        await update.effective_chat.send_message("Имя слишком короткое. Попробуйте еще раз:")
        return LEAD_NAME
    
    context.user_data["lead"]["name"] = text[:MAX_NAME_LEN]
    await update.effective_chat.send_message("Введите ваш телефон (например: +79991234567):")
    return LEAD_PHONE

async def lead_phone_step(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    raw_phone = update.message.text or ""
    phone = normalize_phone(raw_phone)
    
    if not phone:
        await update.effective_chat.send_message("❌ Неверный формат. Пожалуйста, введите телефон в формате +7XXXXXXXXXX:")
        return LEAD_PHONE
    
    context.user_data["lead"]["phone"] = phone
    
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("до 2 млн ₽", callback_data="lead:budget:до 2 млн"),
         InlineKeyboardButton("2–5 млн ₽", callback_data="lead:budget:2–5 млн")],
        [InlineKeyboardButton("5–10 млн ₽", callback_data="lead:budget:5–10 млн"),
         InlineKeyboardButton("10+ млн ₽", callback_data="lead:budget:10+ млн")],
        [InlineKeyboardButton("⬅️ Отмена", callback_data="lead:cancel")],
    ])
    await update.effective_chat.send_message("Выберите планируемый бюджет:", reply_markup=kb)
    return LEAD_BUDGET

async def lead_budget_step(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data
    
    if data == "lead:cancel":
        await safe_edit_or_send(query, update, TEXTS["cancelled"], main_menu_kb())
        return ConversationHandler.END
        
    budget = data.split(":")[-1]
    context.user_data["lead"]["budget"] = budget
    
    kb = InlineKeyboardMarkup([
        [InlineKeyboardButton("Аренда", callback_data="lead:goal:Аренда"),
         InlineKeyboardButton("Перепродажа", callback_data="lead:goal:Перепродажа")],
        [InlineKeyboardButton("Пока изучаю", callback_data="lead:goal:Пока изучаю"),
         InlineKeyboardButton("Другое", callback_data="lead:goal:Другое")],
        [InlineKeyboardButton("⬅️ Отмена", callback_data="lead:cancel")],
    ])
    await safe_edit_or_send(query, update, "Основная цель?", kb)
    return LEAD_GOAL

async def lead_goal_step(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    query = update.callback_query
    await query.answer()
    data = query.data
    
    if data == "lead:cancel":
        await safe_edit_or_send(query, update, TEXTS["cancelled"], main_menu_kb())
        return ConversationHandler.END

    goal = data.split(":")[-1]
    context.user_data["lead"]["goal"] = goal
    
    lead_data = context.user_data["lead"]
    meta = {}
    if "quiz" in context.user_data:
        meta["quiz_results"] = context.user_data["quiz"]
        
    await save_lead_db(
        update.effective_user.id,
        lead_data["name"],
        lead_data["phone"],
        lead_data["budget"],
        lead_data["goal"],
        meta
    )
    
    # Notify Admin
    if ADMIN_CHAT_ID:
        try:
            admin_text = (
                "🔔 **Новая заявка!**\n\n"
                f"👤: {lead_data['name']} (@{update.effective_user.username})\n"
                f"📞: {lead_data['phone']}\n"
                f"💰: {lead_data['budget']}\n"
                f"🎯: {lead_data['goal']}\n"
            )
            await context.bot.send_message(chat_id=ADMIN_CHAT_ID, text=admin_text, parse_mode=ParseMode.MARKDOWN)
        except Exception as e:
            logger.error(f"Failed to notify admin: {e}")

    await safe_edit_or_send(
        query, 
        update, 
        "✅ **Заявка принята!**\nМы свяжемся с вами в ближайшее время.",
        main_menu_kb()
    )
    return ConversationHandler.END

# ============================================================================
# MAIN
# ============================================================================
async def on_error(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    logger.error("Exception while handling an update:", exc_info=context.error)
    if isinstance(update, Update) and update.effective_chat:
        try:
            await update.effective_chat.send_message(TEXTS["tech_error"])
        except Exception:
            pass

def main() -> None:
    # Проверка токена
    if not BOT_TOKEN or "123" in BOT_TOKEN:
        logger.error("BOT_TOKEN is missing or invalid!")
        return

    # Persistence сохраняет состояния диалогов (Conversations) между перезапусками
    persistence = PicklePersistence(filepath="bot_states.pickle")

    app = Application.builder().token(BOT_TOKEN).persistence(persistence).build()

    # Handlers
    app.add_handler(CommandHandler("start", cmd_start))
    app.add_handler(CommandHandler("menu", cmd_menu))
    app.add_handler(CommandHandler("help", cmd_help))
    app.add_handler(CommandHandler("cancel", cmd_cancel))
    
    # Admin Handlers
    app.add_handler(CommandHandler("stats", cmd_stats))
    app.add_handler(CommandHandler("export", cmd_export))

    # Quiz Handler
    quiz_handler = ConversationHandler(
        entry_points=[CallbackQueryHandler(quiz_start, pattern=r"^quiz:start$")],
        states={
            QUIZ_Q1: [CallbackQueryHandler(quiz_q1, pattern=r"^quiz:q1:|^quiz:cancel$")],
            QUIZ_Q2: [CallbackQueryHandler(quiz_q2, pattern=r"^quiz:q2:|^quiz:cancel$")],
            QUIZ_Q3: [CallbackQueryHandler(quiz_q3, pattern=r"^quiz:q3:|^quiz:cancel$")],
        },
        fallbacks=[CommandHandler("cancel", cmd_cancel), CallbackQueryHandler(quiz_start, pattern=r"^quiz:cancel$")],
        name="quiz_conversation",
        persistent=True,
    )
    app.add_handler(quiz_handler)

    # Lead Handler
    lead_handler = ConversationHandler(
        entry_points=[
            CallbackQueryHandler(lead_start, pattern=r"^lead:start$"),
            CommandHandler("consult", lead_start) # Альтернативный вход
        ],
        states={
            LEAD_NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, lead_name_step)],
            LEAD_PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, lead_phone_step)],
            LEAD_BUDGET: [CallbackQueryHandler(lead_budget_step, pattern=r"^lead:budget:|^lead:cancel$")],
            LEAD_GOAL: [CallbackQueryHandler(lead_goal_step, pattern=r"^lead:goal:|^lead:cancel$")],
        },
        fallbacks=[CommandHandler("cancel", cmd_cancel), CallbackQueryHandler(lead_start, pattern=r"^lead:cancel$")],
        name="lead_conversation",
        persistent=True,
    )
    app.add_handler(lead_handler)

    # General Menu Handler
    app.add_handler(CallbackQueryHandler(on_menu_callback, pattern=r"^menu:"))

    # Error Handler
    app.add_error_handler(on_error)

    # Start
    logger.info("Bot started...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
