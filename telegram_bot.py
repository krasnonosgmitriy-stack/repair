import os
import asyncio
from aiogram import Bot, Dispatcher
from aiogram.filters import CommandStart
from aiogram.types import Message
from dotenv import load_dotenv
from database import SessionLocal
from models import User, RepairRequest
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
load_dotenv(BASE_DIR / ".env")
BOT_TOKEN = os.getenv("BOT_TOKEN")

if not BOT_TOKEN:
    raise ValueError("Не знайдено BOT_TOKEN у файлі .env")
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

@dp.message(CommandStart())
async def start_handler(message: Message):
    chat_id = str(message.chat.id)
    with SessionLocal() as db:
        user = db.query(User).filter(User.telegram_chat_id == chat_id).first()
        if not user:
            await message.answer("Ваш Telegram ще не прив'язаний до акаунта.\n\n"f"Ваш Chat ID: {chat_id}\n\n""Додайте цей ID у профіль на сайті ""та збережіть зміни. Потім натисніть /start ще раз.")
            return
        requests = db.query(RepairRequest).filter(RepairRequest.user_id == user.id).order_by(RepairRequest.created_at.desc()).all()
        if not requests:
            await message.answer(f"Вітаємо, {user.username}!\n\n""У вас поки немає заявок на ремонт.")
            return
        text = f"Вітаємо, {user.username}!\n\nВаші заявки:\n\n"
        for item in requests:
            text += (f"Заявка №{item.id}\n"f"Назва: {item.title}\n"f"Пристрій: {item.device_type}\n"f"Статус: {item.status}\n\n")
        await message.answer(text)
async def main():
    await dp.start_polling(bot)

if __name__ == "__main__":
    asyncio.run(main())
