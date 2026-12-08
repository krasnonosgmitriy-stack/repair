import os
from aiogram import Bot
from dotenv import load_dotenv

load_dotenv()
async def send_telegram_message(chat_id, message):
    token = os.getenv("BOT_TOKEN")
    if not token or not chat_id:
        print("Немає токена або Telegram Chat ID")
        return
    bot = Bot(token=token)
    try:
        await bot.send_message(chat_id=chat_id, text=message)
        print("Telegram-повідомлення успішно надіслано")
    except Exception as e:
        print(f"Помилка Telegram: {e}")
    finally:
        await bot.session.close()