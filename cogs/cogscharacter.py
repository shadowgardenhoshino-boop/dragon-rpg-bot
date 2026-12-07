from typing import Optional
import discord
from discord import app_commands
from discord.ext import commands

import data


CLASS_CHOICES = [
    app_commands.Choice(name="Warrior (นักรบ) — ถนัด: ดาบ, โล่", value="warrior"),
    app_commands.Choice(name="Mage (จอมเวท) — ถนัด: คฑา", value="mage"),
    app_commands.Choice(name="Rogue (นักฆ่า) — ถนัด: มีดสั้น", value="rogue"),
    app_commands.Choice(name="Paladin (อัศวินศักดิ์สิทธิ์) — ถนัด: ดาบ, โล่", value="paladin"),
    app_commands.Choice(name="Artificer (นักประดิษฐ์) — ถนัด: อุปกรณ์ (ปืน/เครื่องจักร)", value="artificer"),
]

STAT_CHOICES = [
    app_commands.Choice(name="ATK (พลังโจมตี +2)", value="atk"),
    app_commands.Choice(name="DEF (พลังป้องกัน +2)", value="def"),
    app_commands.Choice(name="HP (พลังชีวิตสูงสุด +15)", value="hp"),
    app_commands.Choice(name="MP (มานาสูงสุด +12)", value="mp"),
    app_commands.Choice(name="SPD (ความเร็ว +2)", value="spd"),
    app_commands.Choice(name="REF (ปฏิกิริยาหลบหลีก +2)", value="ref"),
    app_commands.Choice(name="LUK (โชค/คริติคอล +2)", value="luk"),
]

IMPORTANT_COMMANDS_TEXT = (
    "• `/profile` — ดูบัตรตัวละครและข้อมูลโรล\n"
    "• `/edit_profile` — แก้ไขชื่อ ชุด นิสัย หรือรูปตัวโรล\n"
    "• `/equip` / `/unequip` — สวมใส่หรือถอดอาวุธ/เกราะ\n"
    "• `/inventory` / `/use_item` — เปิดกระเป๋าหรือใช้ไอเทม\n"
    "• `/upgrade_stat` — อัปแต้มสเตตัสเมื่อเลเวลอัป\n"
    "• `/shop` / `/buy` — ดูร้านค้าและซื้อของ"
)


class CharacterCog(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @staticmethod
    def _make_bar(current: int, maximum: int, length: int = 10) -> str:
        if maximum <= 0:
            return "░" * length
        ratio = max(0.0, min(1.0, current / maximum))
        filled = round(ratio * length)
        return ("█" * filled) + ("░" * (length - filled))

    def _resolve_avatar(
        self,
        avatar_file: Optional[discord.Attachment],
        avatar_url: Optional[str],
    ) -> tuple[str, Optional[str]]:
        if avatar_file is not None:
            if avatar_file.content_type and not avatar_file.content_type.startswith("image/"):
                return "", "ไฟล์รูปตัวโรลที่แนบต้องเป็นรูปภาพเท่านั้นครับ"
            return avatar_file.url, None
        if avatar_url:
            cleaned = avatar_url.strip()
            if cleaned.startswith(("http://", "https://")):
                return cleaned, None
            return "", "ลิงก์รูปตัวโรลต้องขึ้นต้นด้วย http:// หรือ https:// ครับ"
        return "", None

    def _create_new_player_embed(self, player: dict, c_key: str) -> discord.Embed:
        c_info = data.CLASSES[c_key]
        fav_str = ", ".join(c_info.get("fav_weapons", [])) or "-"
        embed = discord.Embed(
            title=f"สร้างตัวละครสำเร็จ: {player['name']}",
            description=f"สายอาชีพ: **{c_info['label']}** | Lv.1 (XP **0 / 100**)",
            color=discord.Color.from_rgb(138, 43, 226),
        )
        embed.add_field(
            name="ลักษณะการแต่งตัว",
            value=player.get("outfit") or "-",
            inline=False,
        )
        embed.add_field(
            name="นิสัย",
            value=player.get("personality") or "-",
            inline=False,
        )
        embed.add_field(
            name="ค่าสถานะเริ่มต้น",
            value=(
                f"HP **{c_info['hp']}** | MP **{c_info['mp']}**\n"
                f"ATK **{c_info['atk']}** | DEF **{c_info['def']}**\n"
                f"SPD **{c_info['spd']}** | REF **{c_info['ref']}** | LUK **{c_info['luk']}**"
            ),
            inline=True,
        )
        embed.add_field(
            name="ความถนัดและสกิล",
            value=(
                f"อาวุธที่ถนัด: **{fav_str}**\n"
                f"สกิล: **{c_info.get('skill', '-')}** ({c_info.get('skill_mp', 0)} MP)"
            ),
            inline=True,
        )
        embed.add_field(
            name=f"บัพประจำสาย: {c_info.get('perk_name', '-')}",
            value=c_info.get("perk_desc", "-"),
            inline=False,
        )
        embed.add_field(
            name="คำสั่งสำคัญที่ควรรู้",
            value=IMPORTANT_COMMANDS_TEXT,
            inline=False,
        )
        embed.set_footer(text="เห็นเฉพาะคุณ")
        if player.get("avatar_url"):
            embed.set_image(url=player["avatar_url"])
        return embed

    async def _handle_register(
        self,
        interaction: discord.Interaction,
        name: str,
        class_key: str,
        outfit: Optional[str] = None,
        personality: Optional[str] = None,
        avatar_file: Optional[discord.Attachment] = None,
        avatar_url: Optional[str] = None,
    ):
        c_key = class_key.lower()
        if c_key not in data.CLASSES:
            await interaction.response.send_message("ไม่พบสายอาชีพที่เลือกครับ", ephemeral=True)
            return

        players = data.load_players()
        uid = str(interaction.user.id)
        if uid in players:
            await interaction.response.send_message(
                "คุณมีตัวละครอยู่แล้วครับ ใช้ `/profile` เพื่อดูข้อมูลตัวละคร หรือ `/edit_profile` เพื่อแก้ไขได้เลย",
                ephemeral=True,
            )
            return

        resolved_avatar, err = self._resolve_avatar(avatar_file, avatar_url)
        if err:
            await interaction.response.send_message(err, ephemeral=True)
            return

        c_info = data.CLASSES[c_key]
        char_name = name.strip() or interaction.user.display_name
        clean_outfit = (outfit or "").strip() or "ชุดนักผจญภัยทั่วไป"
        clean_personality = (personality or "").strip() or "สุขุม รอบคอบ"

        new_player = {
            "name": char_name,
            "class_key": c_key,
            "outfit": clean_outfit,
            "personality": clean_personality,
            "avatar_url": resolved_avatar,
            "level": 1,
            "xp": 0,
            "total_xp": 0,
            "gold": 250,
            "hp": c_info["hp"],
            "max_hp": c_info["hp"],
            "mp": c_info["mp"],
            "max_mp": c_info["mp"],
            "atk": c_info["atk"],
            "def": c_info["def"],
            "spd": c_info["spd"],
            "ref": c_info["ref"],
            "luk": c_info["luk"],
            "stat_points": 0,
            "skill_level": 1,
            "weapon": None,
            "armor": None,
            "weapon_plus": 0,
            "armor_plus": 0,
            "inventory": {"HP Potion": 3, "MP Potion": 2},
        }
        players[uid] = new_player
        data.save_players(players)

        embed = self._create_new_player_embed(new_player, c_key)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="start", description="ลงทะเบียนสร้างตัวละครโรลเพลย์และเลือกสายอาชีพ")
    @app_commands.describe(
        name="ชื่อตัวละครของคุณ",
        class_key="เลือกสายอาชีพ",
        outfit="ลักษณะการแต่งตัวของตัวละคร",
        personality="นิสัยหรือบุคลิกของตัวละคร",
        avatar_file="แนบไฟล์รูปตัวโรลจากเครื่อง",
        avatar_url="ลิงก์รูปตัวโรล (https://...)",
    )
    @app_commands.choices(class_key=CLASS_CHOICES)
    async def start(
        self,
        interaction: discord.Interaction,
        name: str,
        class_key: str,
        outfit: Optional[str] = None,
        personality: Optional[str] = None,
        avatar_file: Optional[discord.Attachment] = None,
        avatar_url: Optional[str] = None,
    ):
        await self._handle_register(
            interaction, name, class_key, outfit, personality, avatar_file, avatar_url
        )

    @app_commands.command(name="create_char", description="สร้างตัวละครใหม่และเลือกสายอาชีพ")
    @app_commands.describe(
        name="ชื่อตัวละครของคุณ",
        class_key="เลือกสายอาชีพ",
        outfit="ลักษณะการแต่งตัวของตัวละคร",
        personality="นิสัยหรือบุคลิกของตัวละคร",
        avatar_file="แนบไฟล์รูปตัวโรลจากเครื่อง",
        avatar_url="ลิงก์รูปตัวโรล (https://...)",
    )
    @app_commands.choices(class_key=CLASS_CHOICES)
    async def create_char(
        self,
        interaction: discord.Interaction,
        name: str,
        class_key: str,
        outfit: Optional[str] = None,
        personality: Optional[str] = None,
        avatar_file: Optional[discord.Attachment] = None,
        avatar_url: Optional[str] = None,
    ):
        await self._handle_register(
            interaction, name, class_key, outfit, personality, avatar_file, avatar_url
        )

    @app_commands.command(name="edit_profile", description="แก้ไขชื่อ ลักษณะการแต่งตัว นิสัย หรือรูปตัวโรล")
    @app_commands.describe(
        name="ชื่อตัวละครใหม่ (เว้นว่างถ้าไม่เปลี่ยน)",
        outfit="ลักษณะการแต่งตัวใหม่",
        personality="นิสัยใหม่",
        avatar_file="แนบไฟล์รูปตัวโรลใหม่",
        avatar_url="ลิงก์รูปตัวโรลใหม่ (https://...)",
    )
    async def edit_profile(
        self,
        interaction: discord.Interaction,
        name: Optional[str] = None,
        outfit: Optional[str] = None,
        personality: Optional[str] = None,
        avatar_file: Optional[discord.Attachment] = None,
        avatar_url: Optional[str] = None,
    ):
        players = data.load_players()
        uid = str(interaction.user.id)
        player = players.get(uid)

        if not player:
            await interaction.response.send_message(
                "ยังไม่มีข้อมูลตัวละครครับ (ใช้ `/start` เพื่อสร้างก่อน)",
                ephemeral=True,
            )
            return

        if name and name.strip():
            player["name"] = name.strip()
        if outfit and outfit.strip():
            player["outfit"] = outfit.strip()
        if personality and personality.strip():
            player["personality"] = personality.strip()

        if avatar_file is not None or avatar_url:
            resolved_avatar, err = self._resolve_avatar(avatar_file, avatar_url)
            if err:
                await interaction.response.send_message(err, ephemeral=True)
                return
            player["avatar_url"] = resolved_avatar

        data.save_players(players)
        await interaction.response.send_message(
            "อัปเดตข้อมูลตัวโรลเรียบร้อยแล้วครับ! ใช้ `/profile` เพื่อตรวจสอบได้เลย",
            ephemeral=True,
        )

    @app_commands.command(name="profile", description="ดูบัตรประจำตัวตัวละคร XP ข้อมูลโรล และคำสั่งสำคัญ (เห็นเฉพาะคุณ)")
    @app_commands.describe(member="เลือกดูโปรไฟล์ผู้เล่นอื่น (เว้นว่างไว้เพื่อดูของตัวเอง)")
    async def profile(self, interaction: discord.Interaction, member: Optional[discord.Member] = None):
        data.sync_items_with_custom()
        target = member or interaction.user
        players = data.load_players()
        player = players.get(str(target.id))

        if not player:
            await interaction.response.send_message(
                f"ไม่พบข้อมูลตัวละครของ {target.display_name} ครับ (ใช้ `/start` เพื่อสร้างตัวละคร)",
                ephemeral=True,
            )
            return

        c_info = data.get_class_info(player)
        total_atk, total_def = data.get_total_stats(player)
        crit_chance, drop_bonus = data.get_luck_bonuses(player)
        dodge_chance = data.get_reflex_dodge(player)
        skill_mult = data.get_skill_multiplier(player)

        weapon_name = player.get("weapon")
        armor_name = player.get("armor")
        w_cat = data.get_weapon_category(weapon_name)
        fav_list = c_info.get("fav_weapons", [])
        fav_match = data.is_using_fav_weapon(player)

        if weapon_name:
            cat_tag = f" `[{w_cat}]`" if w_cat else ""
            w_plus = int(player.get("weapon_plus", 0))
            plus_tag = f" **+{w_plus}**" if w_plus > 0 else ""
            if fav_match:
                atk_b = c_info.get("fav_weapon_atk_bonus", 0)
                def_b = c_info.get("fav_weapon_def_bonus", 0)
                fav_tag = f"\n└ ✨ **ตรงสายถนัด!** บัพ `+{atk_b} ATK` / `+{def_b} DEF`"
            else:
                fav_tag = "\n└ *ไม่ตรงสายอาวุธที่ถนัด*"
            weapon_text = f"⚔️ **{weapon_name}**{plus_tag}{cat_tag}{fav_tag}"
        else:
            weapon_text = "⚔️ *ไม่ได้สวมใส่*"

        if armor_name:
            a_cat = data.get_weapon_category(armor_name)
            a_cat_tag = f" `[{a_cat}]`" if a_cat else ""
            a_plus = int(player.get("armor_plus", 0))
            a_plus_tag = f" **+{a_plus}**" if a_plus > 0 else ""
            armor_text = f"🛡️ **{armor_name}**{a_plus_tag}{a_cat_tag}"
        else:
            armor_text = "🛡️ *ไม่ได้สวมใส่*"

        lvl = int(player.get("level", 1))
        xp = int(player.get("xp", 0))
        next_xp = max(1, lvl * 100)
        rem_xp = max(0, next_xp - xp)
        total_xp = int(player.get("total_xp", xp))
        xp_pct = round(min(100.0, (xp / next_xp) * 100), 1)
        stat_pts = int(player.get("stat_points", 0))

        hp = int(player.get("hp", 0))
        max_hp = max(1, int(player.get("max_hp", 100)))
        mp = int(player.get("mp", 0))
        max_mp = max(1, int(player.get("max_mp", 50)))

        hp_bar = self._make_bar(hp, max_hp, 10)
        mp_bar = self._make_bar(mp, max_mp, 10)
        xp_bar = self._make_bar(xp, next_xp, 10)

        outfit = (player.get("outfit") or "-").strip()
        personality = (player.get("personality") or "-").strip()
        char_name = player.get("name", target.display_name)
        class_label = c_info.get("label", "Warrior")

        embed = discord.Embed(
            title=f"✦ {char_name} ✦",
            description=(
                f"**{class_label}** • Lv.**{lvl}** • 💰 **{player.get('gold', 0):,} G**\n"
                f"━━━━━━━━━━━━━━━━━━━━"
            ),
            color=discord.Color.from_rgb(138, 43, 226),
        )
        embed.set_author(name=f"ผู้เล่น: {target.display_name}", icon_url=target.display_avatar.url)

        embed.add_field(
            name="🎭 ข้อมูลตัวละครโรลเพลย์",
            value=(
                f"> **การแต่งตัว:** {outfit}\n"
                f"> **นิสัย:** {personality}"
            ),
            inline=False,
        )

        embed.add_field(
            name="📊 พลังชีวิต • มานา • XP",
            value=(
                f"❤️ **HP** `{hp_bar}` **{hp}/{max_hp}**\n"
                f"💧 **MP** `{mp_bar}` **{mp}/{max_mp}**\n"
                f"✨ **XP** `{xp_bar}` **{xp}/{next_xp}** ({xp_pct}%)\n"
                f"*(อีก **{rem_xp} XP** เลเวลอัป • สะสมทั้งหมด **{total_xp:,}** XP)*"
            ),
            inline=False,
        )

        embed.add_field(
            name="⚔️ พลังรบรวม",
            value=(
                f"• **ATK:** **{total_atk}** *(ฐาน {player.get('atk', 10)})*\n"
                f"• **DEF:** **{total_def}** *(ฐาน {player.get('def', 5)})*\n"
                f"• **SPD:** **{player.get('spd', 10)}** • **REF:** **{player.get('ref', 8)}** • **LUK:** **{player.get('luk', 5)}**"
            ),
            inline=True,
        )

        embed.add_field(
            name="🎯 ค่าโบนัส & สกิล",
            value=(
                f"• **CRIT:** **{crit_chance}%**\n"
                f"• **หลบหลีก:** **{dodge_chance}%**\n"
                f"• **ดรอป:** **+{drop_bonus}%**\n"
                f"• **สกิล:** **x{skill_mult}** *(Lv.{player.get('skill_level', 1)})*"
            ),
            inline=True,
        )

        embed.add_field(
            name="🎒 อุปกรณ์ที่สวมใส่",
            value=f"{weapon_text}\n{armor_text}",
            inline=False,
        )

        fav_display = ", ".join(fav_list) if fav_list else "-"
        embed.add_field(
            name=f"🔮 บัพประจำสาย: {c_info.get('perk_name', '-')}",
            value=f"**สายที่ถนัด:** `{fav_display}`\n{c_info.get('perk_desc', '-')}",
            inline=False,
        )

        embed.add_field(
            name="📌 คำสั่งสำคัญ",
            value=IMPORTANT_COMMANDS_TEXT,
            inline=False,
        )

        role_avatar = str(player.get("avatar_url") or "")
        if role_avatar:
            embed.set_image(url=role_avatar)

        weapon_img = data.get_item_image(weapon_name)
        if weapon_img:
            embed.set_thumbnail(url=weapon_img)

        footer_parts = ["เห็นเฉพาะคุณ"]
        if stat_pts > 0:
            footer_parts.append(f"มีแต้มอัปสเตตัส {stat_pts} แต้ม (/upgrade_stat)")
        embed.set_footer(text=" • ".join(footer_parts))

        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="equip", description="สวมใส่อาวุธหรือชุดเกราะจากกระเป๋า (เห็นเฉพาะคุณ)")
    @app_commands.describe(item_name="ชื่ออาวุธหรือเกราะในกระเป๋า")
    async def equip(self, interaction: discord.Interaction, item_name: str):
        data.sync_items_with_custom()
        players = data.load_players()
        uid = str(interaction.user.id)
        player = players.get(uid)

        if not player:
            await interaction.response.send_message("ยังไม่มีข้อมูลตัวละครครับ", ephemeral=True)
            return

        inv: dict[str, int] = player.setdefault("inventory", {})
        matched_key = next(
            (k for k in inv.keys() if k.lower() == item_name.strip().lower() and int(inv.get(k, 0)) > 0),
            None,
        )
        if not matched_key:
            await interaction.response.send_message(
                f"ไม่พบ `{item_name}` ในกระเป๋าของคุณครับ",
                ephemeral=True,
            )
            return

        item_info = data.ITEMS.get(matched_key, {})
        item_type = str(item_info.get("type", "")).lower()

        if item_type not in ("weapon", "armor"):
            await interaction.response.send_message(
                f"`{matched_key}` ไม่ใช่อาวุธหรือชุดเกราะที่สวมใส่ได้ครับ",
                ephemeral=True,
            )
            return

        inv[matched_key] = int(inv[matched_key]) - 1
        if inv[matched_key] <= 0:
            del inv[matched_key]

        old_item = player.get(item_type)
        if old_item:
            inv[old_item] = int(inv.get(old_item, 0)) + 1

        player[item_type] = matched_key
        data.save_players(players)

        c_info = data.get_class_info(player)
        w_cat = data.get_weapon_category(matched_key)
        total_atk, total_def = data.get_total_stats(player)

        desc_lines = [f"สวมใส่ **{matched_key}** เรียบร้อยแล้ว!"]
        if w_cat:
            desc_lines.append(f"หมวดอาวุธ: **{w_cat}**")
        if item_type == "weapon":
            if data.is_using_fav_weapon(player):
                desc_lines.append(
                    f"✅ **ตรงสายที่ถนัด ({c_info['label']})!** ได้รับโบนัส +{c_info.get('fav_weapon_atk_bonus', 0)} ATK / +{c_info.get('fav_weapon_def_bonus', 0)} DEF"
                )
            else:
                fav_str = ", ".join(c_info.get("fav_weapons", []))
                desc_lines.append(f"ℹ️ สายของคุณถนัดหมวด: **{fav_str}**")
        desc_lines.append(f"พลังรบรวมปัจจุบัน: ATK **{total_atk}** | DEF **{total_def}**")

        embed = discord.Embed(
            title="เปลี่ยนอุปกรณ์สวมใส่",
            description="\n".join(desc_lines),
            color=discord.Color.green(),
        )
        embed.set_footer(text="เห็นเฉพาะคุณ")
        img_url = data.get_item_image(matched_key)
        if img_url:
            embed.set_thumbnail(url=img_url)

        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="unequip", description="ถอดอาวุธหรือชุดเกราะเก็บเข้ากระเป๋า (เห็นเฉพาะคุณ)")
    @app_commands.describe(slot="เลือกช่องที่ต้องการถอด")
    @app_commands.choices(
        slot=[
            app_commands.Choice(name="อาวุธ (Weapon)", value="weapon"),
            app_commands.Choice(name="ชุดเกราะ/โล่ (Armor)", value="armor"),
        ]
    )
    async def unequip(self, interaction: discord.Interaction, slot: str):
        players = data.load_players()
        uid = str(interaction.user.id)
        player = players.get(uid)

        if not player:
            await interaction.response.send_message("ยังไม่มีข้อมูลตัวละครครับ", ephemeral=True)
            return

        current_item = player.get(slot)
        if not current_item:
            await interaction.response.send_message("ช่องนี้ไม่ได้สวมใส่อะไรอยู่ครับ", ephemeral=True)
            return

        inv: dict[str, int] = player.setdefault("inventory", {})
        inv[current_item] = int(inv.get(current_item, 0)) + 1
        player[slot] = None
        data.save_players(players)

        await interaction.response.send_message(
            f"ถอด **{current_item}** เก็บเข้ากระเป๋าเรียบร้อยแล้วครับ",
            ephemeral=True,
        )

    @app_commands.command(name="inventory", description="เปิดดูกระเป๋าไอเทมและอุปกรณ์ทั้งหมด (เห็นเฉพาะคุณ)")
    async def inventory(self, interaction: discord.Interaction):
        data.sync_items_with_custom()
        players = data.load_players()
        player = players.get(str(interaction.user.id))

        if not player:
            await interaction.response.send_message("ยังไม่มีข้อมูลตัวละครครับ", ephemeral=True)
            return

        inv: dict[str, int] = player.get("inventory", {})
        if not inv:
            await interaction.response.send_message("กระเป๋าของคุณว่างเปล่าครับ", ephemeral=True)
            return

        lines = []
        for item_name, qty in inv.items():
            if int(qty) <= 0:
                continue
            info = data.ITEMS.get(item_name, {})
            cat = f" [{info['weapon_type']}]" if info.get("weapon_type") else ""
            lines.append(f"• **{item_name}**{cat} x{qty}")

        embed = discord.Embed(
            title=f"กระเป๋าของ {player.get('name', interaction.user.display_name)}",
            description="\n".join(lines) if lines else "กระเป๋าว่างเปล่า",
            color=discord.Color.gold(),
        )
        embed.set_footer(text=f"เห็นเฉพาะคุณ • Gold คงเหลือ: {player.get('gold', 0)}G | ใช้ /equip หรือ /use_item")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="use_item", description="ใช้ไอเทมฟื้นฟูจากกระเป๋า (เห็นเฉพาะคุณ)")
    @app_commands.describe(item_name="ชื่อไอเทม เช่น HP Potion หรือ MP Potion")
    async def use_item(self, interaction: discord.Interaction, item_name: str):
        data.sync_items_with_custom()
        players = data.load_players()
        uid = str(interaction.user.id)
        player = players.get(uid)

        if not player:
            await interaction.response.send_message("ยังไม่มีข้อมูลตัวละครครับ", ephemeral=True)
            return

        inv: dict[str, int] = player.setdefault("inventory", {})
        matched_key = next(
            (k for k in inv.keys() if k.lower() == item_name.strip().lower() and int(inv.get(k, 0)) > 0),
            None,
        )
        if not matched_key:
            await interaction.response.send_message(f"ไม่มี `{item_name}` ในกระเป๋าครับ", ephemeral=True)
            return

        info = data.ITEMS.get(matched_key, {})
        if str(info.get("type", "")).lower() != "consumable":
            await interaction.response.send_message(
                f"`{matched_key}` ไม่ใช่ไอเทมกดใช้ฟื้นฟูครับ (ถ้าเป็นอาวุธ/เกราะให้ใช้ `/equip`)",
                ephemeral=True,
            )
            return

        heal_hp = int(info.get("heal_hp", 0))
        heal_mp = int(info.get("heal_mp", 0))

        player["hp"] = min(int(player.get("max_hp", 100)), int(player.get("hp", 0)) + heal_hp)
        player["mp"] = min(int(player.get("max_mp", 50)), int(player.get("mp", 0)) + heal_mp)

        inv[matched_key] = int(inv[matched_key]) - 1
        if inv[matched_key] <= 0:
            del inv[matched_key]

        data.save_players(players)

        await interaction.response.send_message(
            f"ใช้ **{matched_key}** สำเร็จ! ตอนนี้ HP **{player['hp']}/{player['max_hp']}** | MP **{player['mp']}/{player['max_mp']}**",
            ephemeral=True,
        )

    @app_commands.command(name="upgrade_stat", description="ใช้แต้ม Stat Points อัปเกรดค่าสถานะตัวละคร (เห็นเฉพาะคุณ)")
    @app_commands.describe(stat="เลือกค่าสถานะที่ต้องการอัป", points="จำนวนแต้มที่ใช้")
    @app_commands.choices(stat=STAT_CHOICES)
    async def upgrade_stat(self, interaction: discord.Interaction, stat: str, points: int = 1):
        players = data.load_players()
        uid = str(interaction.user.id)
        player = players.get(uid)

        if not player:
            await interaction.response.send_message("ยังไม่มีข้อมูลตัวละครครับ", ephemeral=True)
            return

        pts = max(1, int(points))
        available = int(player.get("stat_points", 0))
        if available < pts:
            await interaction.response.send_message(
                f"แต้มอัปสเตตัสไม่พอครับ (มี {available} แต้ม)",
                ephemeral=True,
            )
            return

        if stat == "hp":
            player["max_hp"] = int(player.get("max_hp", 100)) + (15 * pts)
            player["hp"] = int(player.get("hp", 100)) + (15 * pts)
        elif stat == "mp":
            player["max_mp"] = int(player.get("max_mp", 50)) + (12 * pts)
            player["mp"] = int(player.get("mp", 50)) + (12 * pts)
        elif stat in ("atk", "def", "spd", "ref", "luk"):
            player[stat] = int(player.get(stat, 5)) + (2 * pts)
        else:
            await interaction.response.send_message("ค่าสถานะไม่ถูกต้องครับ", ephemeral=True)
            return

        player["stat_points"] = available - pts
        data.save_players(players)

        await interaction.response.send_message(
            f"อัปเกรด **{stat.upper()}** ใช้ไป {pts} แต้มเรียบร้อย! (คงเหลือ {player['stat_points']} แต้ม)",
            ephemeral=True,
        )


async def setup(bot: commands.Bot):
    await bot.add_cog(CharacterCog(bot))