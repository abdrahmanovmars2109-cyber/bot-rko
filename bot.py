import asyncio
import json
import logging
import os
import re
from pathlib import Path

from aiogram import Bot, Dispatcher, F, Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.types import BotCommand, CallbackQuery, Message
from aiogram.utils.keyboard import InlineKeyboardBuilder

BASE = Path(__file__).parent


def load_env() -> None:
    """Читает .env рядом с bot.py (без сторонних библиотек)."""
    env_file = BASE / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip())


load_env()
BOT_TOKEN = os.environ["BOT_TOKEN"]
ADMIN_ID = int(os.environ["ADMIN_ID"])

WELCOME = (
    "👋 Привет! Я помогаю получать выплаты за оформление банковских карт "
    "и услуг, включая РКО.\n\n"
    "Выбери раздел 👇"
)

HOWTO = (
    "⚙️ <b>Как это работает</b>\n\n"
    "1️⃣ Выбираешь предложение в разделе «Предложения»\n"
    "2️⃣ Оформляешь по моей ссылке\n"
    "3️⃣ Выполняешь условия банка\n"
    "4️⃣ Получаешь выплату\n\n"
    "⚠️ Условия и суммы устанавливает банк, они могут меняться. "
    "Выплата приходит только после выполнения всех условий. "
    "Оформляй только по моей ссылке, иначе заявка не засчитается."
)

router = Router()


class Support(StatesGroup):
    waiting = State()


def load_offers() -> list[dict]:
    """offers.json читается при каждом запросе: правки видны без перезапуска."""
    try:
        return json.loads((BASE / "offers.json").read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        logging.exception("Не удалось прочитать offers.json")
        return []


def main_menu():
    kb = InlineKeyboardBuilder()
    kb.button(text="💳 Предложения", callback_data="offers")
    kb.button(text="⚙️ Как это работает", callback_data="howto")
    kb.button(text="📩 Связаться со мной", callback_data="support")
    kb.adjust(1)
    return kb.as_markup()


def back_menu():
    kb = InlineKeyboardBuilder()
    kb.button(text="⬅️ В меню", callback_data="menu")
    return kb.as_markup()


# ---------- меню ----------

@router.message(CommandStart())
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(WELCOME, reply_markup=main_menu())


@router.callback_query(F.data == "menu")
async def cb_menu(call: CallbackQuery, state: FSMContext):
    await state.clear()
    await call.message.edit_text(WELCOME, reply_markup=main_menu())
    await call.answer()


# ---------- как это работает ----------

@router.message(Command("howto"))
async def cmd_howto(message: Message):
    await message.answer(HOWTO, parse_mode="HTML", reply_markup=back_menu())


@router.callback_query(F.data == "howto")
async def cb_howto(call: CallbackQuery):
    await call.message.edit_text(HOWTO, parse_mode="HTML", reply_markup=back_menu())
    await call.answer()


# ---------- предложения ----------

def offers_keyboard(offers: list[dict]):
    kb = InlineKeyboardBuilder()
    for i, offer in enumerate(offers):
        kb.button(text=offer["title"], callback_data=f"offer:{i}")
    kb.button(text="⬅️ В меню", callback_data="menu")
    kb.adjust(1)
    return kb.as_markup()


@router.message(Command("offers"))
async def cmd_offers(message: Message):
    offers = load_offers()
    if not offers:
        await message.answer("Пока нет актуальных предложений. Загляни позже.",
                             reply_markup=back_menu())
        return
    await message.answer("💳 <b>Актуальные предложения</b>", parse_mode="HTML",
                         reply_markup=offers_keyboard(offers))


@router.callback_query(F.data == "offers")
async def cb_offers(call: CallbackQuery):
    offers = load_offers()
    if not offers:
        await call.message.edit_text("Пока нет актуальных предложений. Загляни позже.",
                                     reply_markup=back_menu())
    else:
        await call.message.edit_text("💳 <b>Актуальные предложения</b>", parse_mode="HTML",
                                     reply_markup=offers_keyboard(offers))
    await call.answer()


@router.callback_query(F.data.startswith("offer:"))
async def cb_offer(call: CallbackQuery):
    offers = load_offers()
    index = int(call.data.split(":", 1)[1])
    if index >= len(offers):
        await call.answer("Предложение устарело", show_alert=True)
        return
    offer = offers[index]
    text = (
        f"💳 <b>{offer['title']}</b>\n\n"
        f"💰 Выплата: {offer.get('payout', '—')}\n"
        f"📋 Условия: {offer.get('conditions', '—')}\n"
    )
    if offer.get("description"):
        text += f"\n{offer['description']}\n"
    kb = InlineKeyboardBuilder()
    if offer.get("link"):
        kb.button(text="✅ Оформить по ссылке", url=offer["link"])
    kb.button(text="⬅️ К предложениям", callback_data="offers")
    kb.adjust(1)
    await call.message.edit_text(text, parse_mode="HTML", reply_markup=kb.as_markup())
    await call.answer()


# ---------- связь со мной ----------

SUPPORT_PROMPT = (
    "📩 Напиши свой вопрос одним сообщением, я передам его и отвечу здесь.\n"
    "Чтобы отменить, нажми /start."
)


@router.message(Command("support"))
async def cmd_support(message: Message, state: FSMContext):
    await state.set_state(Support.waiting)
    await message.answer(SUPPORT_PROMPT)


@router.callback_query(F.data == "support")
async def cb_support(call: CallbackQuery, state: FSMContext):
    await state.set_state(Support.waiting)
    await call.message.edit_text(SUPPORT_PROMPT)
    await call.answer()


@router.message(Support.waiting, F.text)
async def receive_support(message: Message, state: FSMContext, bot: Bot):
    user = message.from_user
    username = f"@{user.username}" if user.username else "без username"
    await bot.send_message(
        ADMIN_ID,
        f"📩 Новая заявка\n"
        f"От: {user.full_name} ({username})\n"
        f"ID: {user.id}\n\n"
        f"{message.text}\n\n"
        f"Ответь на это сообщение (reply), и ответ уйдёт человеку.",
    )
    await state.clear()
    await message.answer("✅ Отправил. Отвечу в ближайшее время.", reply_markup=back_menu())


@router.message(Support.waiting)
async def support_text_only(message: Message):
    await message.answer("Пожалуйста, отправь вопрос текстом.")


# ---------- ответ админа пользователю ----------

@router.message(F.from_user.id == ADMIN_ID, F.reply_to_message)
async def admin_reply(message: Message, bot: Bot):
    source = message.reply_to_message.text or ""
    match = re.search(r"ID: (\d+)", source)
    if not match:
        return
    user_id = int(match.group(1))
    try:
        await bot.copy_message(user_id, message.chat.id, message.message_id)
        await message.answer("✅ Ответ отправлен.")
    except Exception as exc:  # человек мог заблокировать бота
        await message.answer(f"Не удалось отправить: {exc}")


# ---------- прочее ----------

@router.message()
async def fallback(message: Message):
    await message.answer("Выбери раздел в меню 👇", reply_markup=main_menu())


async def main() -> None:
    logging.basicConfig(level=logging.INFO)
    bot = Bot(BOT_TOKEN)
    dp = Dispatcher()
    dp.include_router(router)
    await bot.set_my_commands([
        BotCommand(command="start", description="Начать"),
        BotCommand(command="offers", description="Предложения банков"),
        BotCommand(command="howto", description="Как это работает"),
        BotCommand(command="support", description="Связаться со мной"),
    ])
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
