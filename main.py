import os
from pathlib import Path

import discord
from discord.ext import commands
from dotenv import load_dotenv

load_dotenv()
TOKEN = os.getenv("DISCORD_TOKEN")

if not TOKEN:
    raise RuntimeError("ไม่พบ DISCORD_TOKEN ในตัวแปรระบบ หรือไฟล์ .env")

intents = discord.Intents.default()
intents.message_content = True
intents.members = True


class RPGBot(commands.Bot):
    def __init__(self):
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self):
        cogs_dir = Path("cogs")
        for file in sorted(cogs_dir.glob("*.py")):
            if file.name.startswith("_"):
                continue
            ext_name = f"cogs.{file.stem}"
            try:
                await self.load_extension(ext_name)
                print(f"[OK] Loaded {ext_name}")
            except Exception as e:
                print(f"[ERR] Failed to load {ext_name}: {e}")

        # ซิงก์คำสั่ง Global และแสดงรายชื่อที่ Discord รับไว้จริง
        try:
            synced = await self.tree.sync()
        except discord.HTTPException as e:
            print(f"[SYNC][ERR] ซิงก์ไม่สำเร็จ: {e}")
            return
        print(f"[SYNC] Synced {len(synced)} slash commands")
        print("[SYNC] " + ", ".join(sorted(c.name for c in synced)))

    async def on_ready(self):
        print(f"Logged in as {self.user} (ID: {self.user.id})")
        await self.change_presence(
            activity=discord.Game(name="Dragon RPG | /start หรือ !start")
        )


bot = RPGBot()


@bot.command(name="sync")
@commands.is_owner()
async def sync_commands(ctx: commands.Context):
    # 1. ลบคำสั่งระดับ Guild ของเซิร์ฟเวอร์นี้ทิ้ง (แก้ปัญหาขึ้นซ้ำ 2 อัน)
    if ctx.guild is not None:
        await ctx.bot.http.bulk_upsert_guild_commands(ctx.bot.user.id, ctx.guild.id, [])
    # 2. ซิงก์เฉพาะคำสั่ง Global ชุดเดียวให้ครบทั้งหมด
    synced = await ctx.bot.tree.sync()
    names = ", ".join(sorted(c.name for c in synced))
    await ctx.send(
        f"✅ ล้างคำสั่งซ้ำในเซิร์ฟเวอร์นี้ และซิงก์ Global ชุดเดียวแล้ว **{len(synced)}** คำสั่งครับ\n"
        f"`{names[:1500]}`"
    )


bot.run(TOKEN)