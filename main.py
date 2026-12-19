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
        self.load_errors = []

    def boss_command_ready(self):
        command = self.tree.get_command("boss_create")
        options = [p.name for p in command.parameters] if command and hasattr(command, "parameters") else []
        print(f"[BOSS] Global /boss_create options: {options}")
        if command and getattr(command, "binding", None):
            print(f"[BOSS] Cog: {type(command.binding).__module__}")
        return command is not None and set(options) == {"image", "image_url"}

    async def setup_hook(self):
        # Resolve cogs relative to this file so the working directory can vary.
        cogs_dir = Path(__file__).resolve().parent / "cogs"
        if not cogs_dir.is_dir():
            self.load_errors.append("cogs")
            print(f"[ERR] ไม่พบโฟลเดอร์ {cogs_dir}")
            return

        for file in sorted(cogs_dir.glob("*.py")):
            if file.name.startswith("_"):
                continue
            ext_name = f"cogs.{file.stem}"
            try:
                await self.load_extension(ext_name)
                print(f"[OK] Loaded {ext_name} -> {file}")
            except Exception as error:
                self.load_errors.append(ext_name)
                print(f"[ERR] Failed to load {ext_name}: {error}")

        boss_ready = self.boss_command_ready()
        if self.load_errors or not boss_ready:
            print("[SYNC] ข้ามการซิงก์ ตรวจไฟล์ที่โหลดไม่สำเร็จและ /boss_create ก่อน")
            return
        try:
            synced = await self.tree.sync()
            print(f"[SYNC] Synced {len(synced)} global slash commands")
        except discord.HTTPException as error:
            print(f"[SYNC][ERR] {error}")

    async def on_ready(self):
        print(f"Logged in as {self.user} (ID: {self.user.id})")
        print(f"[PREFIX] !bosscheck loaded: {self.get_command('bosscheck') is not None}")
        await self.change_presence(activity=discord.Game(name="Dragon RPG | /start หรือ !start"))

    async def on_command_error(self, ctx: commands.Context, error: commands.CommandError):
        if ctx.command and (ctx.command.has_error_handler() or
                            (ctx.cog and ctx.cog.has_error_handler())):
            return
        if isinstance(error, commands.CommandNotFound):
            return
        if isinstance(error, commands.NotOwner):
            return await ctx.send("คำสั่งนี้ใช้ได้เฉพาะเจ้าของบอทครับ")
        print(f"[COMMAND][ERR] {ctx.command}: {error}")
        try:
            await ctx.send("คำสั่งทำงานไม่สำเร็จ ดูข้อผิดพลาดในคอนโซลครับ")
        except discord.HTTPException:
            pass


bot = RPGBot()


@bot.command(name="bosscheck")
async def boss_check(ctx: commands.Context):
    is_server_admin = isinstance(ctx.author, discord.Member) and ctx.author.guild_permissions.administrator
    if not is_server_admin and not await bot.is_owner(ctx.author):
        return await ctx.send("คำสั่งตรวจสอบใช้ได้เฉพาะผู้ดูแลเซิร์ฟเวอร์หรือเจ้าของบอทครับ")
    local = bot.tree.get_command("boss_create")
    lines = [
        "Local global: " + (", ".join(p.name for p in local.parameters) if local and hasattr(local, "parameters") else "ไม่พบ"),
        "ไฟล์ที่โหลดไม่สำเร็จ: " + (", ".join(bot.load_errors) or "ไม่มี"),
    ]
    scopes = [("Discord Global", None)]
    if ctx.guild:
        scopes.append(("Discord Server", ctx.guild))
    try:
        for label, guild in scopes:
            commands_on_discord = await bot.tree.fetch_commands(guild=guild)
            matches = [c for c in commands_on_discord if c.name == "boss_create" and c.type == discord.AppCommandType.chat_input]
            if not matches:
                lines.append(f"{label}: ไม่พบ")
            for command in matches:
                lines.append(f"{label}: " + (", ".join(option.name for option in command.options) or "ไม่มีช่อง"))
    except discord.HTTPException as error:
        lines.append(f"อ่านคำสั่งจาก Discord ไม่สำเร็จ: {error}")
    await ctx.send("\n".join(lines)[:1900], allowed_mentions=discord.AllowedMentions.none())


@bot.command(name="sync")
@commands.is_owner()
async def sync_commands(ctx: commands.Context):
    if bot.load_errors or not bot.boss_command_ready():
        return await ctx.send(
            "❌ ยังซิงก์ไม่ได้ ตรวจข้อความ [ERR] และ [BOSS] ในคอนโซล "
            "ให้ /boss_create มีเฉพาะ image กับ image_url แล้วรีสตาร์ตบอทครับ"
        )
    try:
        synced = await bot.tree.sync()
        if ctx.guild is not None:
            # This bot uses global commands. Remove stale guild commands in this server.
            bot.tree.clear_commands(guild=ctx.guild)
            await bot.tree.sync(guild=ctx.guild)
    except discord.HTTPException as error:
        print(f"[SYNC][ERR] {error}")
        return await ctx.send("❌ ซิงก์ไม่สำเร็จ ดูรายละเอียดในคอนโซลครับ")

    await ctx.send(
        f"✅ ซิงก์ Global {len(synced)} คำสั่งแล้ว "
        "และล้างคำสั่งระดับเซิร์ฟเวอร์นี้เมื่อเรียกในเซิร์ฟเวอร์\n"
        "/boss_create มีช่อง image และ image_url"
    )


bot.run(TOKEN)
