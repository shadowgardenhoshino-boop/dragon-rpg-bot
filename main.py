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

        synced = await self.tree.sync()
        print(f"[SYNC] Synced {len(synced)} slash commands")

    async def on_ready(self):
        print(f"Logged in as {self.user} (ID: {self.user.id})")
        await self.change_presence(
            activity=discord.Game(name="Dragon RPG | /start หรือ !start")
        )


bot = RPGBot()


@bot.command(name="sync")
@commands.is_owner()
async def sync_guild(ctx: commands.Context):
    ctx.bot.tree.clear_commands(guild=ctx.guild)
    await ctx.bot.tree.sync(guild=ctx.guild)
    ctx.bot.tree.copy_global_to(guild=ctx.guild)
    synced = await ctx.bot.tree.sync(guild=ctx.guild)
    await ctx.send(f"✅ ล้างและซิงก์เข้าเซิร์ฟเวอร์นี้แล้ว เหลือ {len(synced)} คำสั่งครับ")


@bot.command(name="sync_global")
@commands.is_owner()
async def sync_global_clear(ctx: commands.Context):
    ctx.bot.tree.clear_commands(guild=None)
    await ctx.bot.tree.sync(guild=None)
    synced = await ctx.bot.tree.sync(guild=None)
    await ctx.send(f"🌐 ล้างและซิงก์ Global ใหม่แล้ว {len(synced)} คำสั่งครับ")


bot.run(TOKEN)