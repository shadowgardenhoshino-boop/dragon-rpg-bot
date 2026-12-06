import os
from pathlib import Path
import discord
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()

TOKEN = os.getenv("DISCORD_TOKEN")

intents = discord.Intents.default()
intents.message_content = True


class RPGBot(commands.Bot):

  def __init__(self):
    super().__init__(command_prefix="!", intents=intents)

  async def setup_hook(self):
    cogs_dir = Path(__file__).parent / "cogs"
    # โหลดเฉพาะ Cog ที่มีไฟล์อยู่จริงและพร้อมใช้งานก่อน
    enabled_cogs = [
        "cogs.character",
        # ระบบต่อไปค่อยสร้างไฟล์ในโฟลเดอร์ cogs/ แล้วนำชื่อมาเปิดใช้งานทีละตัว:
        # "cogs.combat",
        # "cogs.armor_craft",
        # "cogs.blacksmith",
        # "cogs.skills",
        # "cogs.level",
        # "cogs.monster",
        # "cogs.spawn_system",
        # "cogs.materials",
        # "cogs.quests",
        # "cogs.zones",
        # "cogs.shop_general",
        # "cogs.guild_party",
    ]

    for ext in enabled_cogs:
      cog_file = cogs_dir / f"{ext.split('.')[-1]}.py"
      if not cog_file.exists():
        print(f"[SKIP] ไม่พบไฟล์ {cog_file} ข้ามการโหลดชั่วคราว")
        continue
      try:
        await self.load_extension(ext)
        print(f"[OK] โหลด {ext} สำเร็จ")
      except Exception as e:
        print(f"[ERR] โหลด {ext} ไม่สำเร็จ: {e}")

    try:
      synced = await self.tree.sync()
      print(f"[OK] ซิงก์ Slash Commands สำเร็จ ({len(synced)} คำสั่ง)")
    except Exception as e:
      print(f"[ERR] ซิงก์ Slash Commands ไม่สำเร็จ: {e}")

  async def on_ready(self):
    print(f"[READY] ออนไลน์ในชื่อ {self.user} (ID: {self.user.id})")


bot = RPGBot()

if __name__ == "__main__":
  if not TOKEN:
    raise RuntimeError("ไม่พบ DISCORD_TOKEN ในไฟล์ .env")
  bot.run(TOKEN)