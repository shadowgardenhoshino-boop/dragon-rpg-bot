import json
from pathlib import Path

SAVE_DIR = Path("save_data")
SAVE_DIR.mkdir(exist_ok=True)

PLAYERS_FILE = SAVE_DIR / "players.json"
GUILDS_FILE = SAVE_DIR / "guilds.json"
MOD_REQUESTS_FILE = SAVE_DIR / "mod_requests.json"
ADMINS_FILE = SAVE_DIR / "admins.json"
CUSTOM_MONSTERS_FILE = SAVE_DIR / "custom_monsters.json"

# ใส่ Discord User ID ของเจ้าของบอท/ผู้ดูแลหลักตรงนี้ (เช่น [123456789012345678])
OWNER_IDS: list[int] = [1366815596091674828,1444581350454726840,1495014296805965915,1257221930180808767]

# ใส่ Channel ID ห้องแจ้งเตือนคำขอผู้ดูแล (ถ้าเว้น None จะส่งเข้า DM ของผู้ดูแลแทน)
MOD_REQUEST_CHANNEL_ID: int | None = None

CLASSES = {
    "warrior": {
        "label": "Warrior",
        "hp": 140,
        "mp": 35,
        "atk": 18,
        "def": 13,
        "spd": 9,
        "ref": 8,
        "luk": 5,
        "skill": "Power Slash",
        "skill_mp": 12,
        "skill_mult": 1.65,
        "skill_desc": "ฟันพลังมหาศาลใส่เป้าหมาย",
    },
    "mage": {
        "label": "Mage",
        "hp": 90,
        "mp": 100,
        "atk": 24,
        "def": 6,
        "spd": 11,
        "ref": 10,
        "luk": 8,
        "skill": "Dragon Flare",
        "skill_mp": 20,
        "skill_mult": 2.05,
        "skill_desc": "ระเบิดเปลวเพลิงมังกรสร้างความเสียหายรุนแรง",
    },
    "rogue": {
        "label": "Rogue",
        "hp": 105,
        "mp": 55,
        "atk": 20,
        "def": 8,
        "spd": 17,
        "ref": 16,
        "luk": 14,
        "skill": "Shadow Strike",
        "skill_mp": 15,
        "skill_mult": 1.80,
        "skill_desc": "โจมตีจากเงาอย่างว่องไวและแม่นยำ",
    },
    "paladin": {
        "label": "Paladin",
        "hp": 155,
        "mp": 60,
        "atk": 16,
        "def": 16,
        "spd": 8,
        "ref": 6,
        "luk": 7,
        "skill": "Holy Smite",
        "skill_mp": 16,
        "skill_mult": 1.60,
        "skill_desc": "พิพากษาด้วยแสงศักดิ์สิทธิ์",
    },
}

ITEMS = {
    # ยาฟื้นฟู
    "HP Potion": {"type": "consumable", "price": 60, "sell": 30, "hp": 70, "mp": 0, "desc": "ฟื้นฟู HP 70 หน่วย"},
    "Mega HP Potion": {"type": "consumable", "price": 180, "sell": 90, "hp": 220, "mp": 0, "desc": "ฟื้นฟู HP 220 หน่วย"},
    "MP Potion": {"type": "consumable", "price": 60, "sell": 30, "hp": 0, "mp": 45, "desc": "ฟื้นฟู MP 45 หน่วย"},
    "Elixir": {"type": "consumable", "price": 320, "sell": 160, "hp": 99999, "mp": 99999, "desc": "ฟื้นฟู HP และ MP เต็ม 100%"},
    # อาวุธ
    "Iron Sword": {"type": "weapon", "price": 250, "sell": 125, "atk": 8, "def": 0, "desc": "ดาบเหล็กมาตรฐาน (+8 ATK)"},
    "Arcane Staff": {"type": "weapon", "price": 300, "sell": 150, "atk": 11, "def": 0, "desc": "คทาเวทมนตร์ (+11 ATK)"},
    "Dragon Slayer": {"type": "weapon", "price": 1500, "sell": 750, "atk": 28, "def": 4, "desc": "ดาบสังหารมังกร (+28 ATK, +4 DEF)"},
    # ชุดเกราะ
    "Leather Armor": {"type": "armor", "price": 220, "sell": 110, "atk": 0, "def": 6, "desc": "เกราะหนังเบา (+6 DEF)"},
    "Knight Plate": {"type": "armor", "price": 650, "sell": 325, "atk": 0, "def": 14, "desc": "เกราะอัศวินเหล็กกล้า (+14 DEF)"},
    "Dragon Scale Mail": {"type": "armor", "price": 1600, "sell": 800, "atk": 5, "def": 26, "desc": "เกราะเกล็ดมังกร (+26 DEF, +5 ATK)"},
    # วัตถุดิบ
    "Iron Ore": {"type": "material", "price": 80, "sell": 40, "desc": "แร่เหล็กสำหรับตีบวกและคราฟต์"},
    "Magic Crystal": {"type": "material", "price": 150, "sell": 75, "desc": "ผลึกเวทมนตร์สำหรับตีบวกขั้นสูง"},
    "Dragon Scale": {"type": "material", "price": 500, "sell": 250, "desc": "เกล็ดมังกรหายากจากบอส"},
}

CRAFT_RECIPES = {
    "Dragon Slayer": {"gold": 500, "materials": {"Iron Ore": 3, "Magic Crystal": 2, "Dragon Scale": 2}},
    "Dragon Scale Mail": {"gold": 550, "materials": {"Iron Ore": 2, "Magic Crystal": 2, "Dragon Scale": 3}},
    "Elixir": {"gold": 80, "materials": {"Magic Crystal": 1}},
}

MONSTERS = [
    {"name": "Slime", "min_lvl": 1, "hp": 55, "atk": 10, "def": 3, "xp": 35, "gold": 45, "drop": "Iron Ore"},
    {"name": "Goblin Raider", "min_lvl": 1, "hp": 85, "atk": 15, "def": 6, "xp": 60, "gold": 80, "drop": "Iron Ore"},
    {"name": "Shadow Wolf", "min_lvl": 3, "hp": 125, "atk": 20, "def": 9, "xp": 95, "gold": 120, "drop": "Magic Crystal"},
    {"name": "Stone Golem", "min_lvl": 5, "hp": 190, "atk": 26, "def": 15, "xp": 150, "gold": 190, "drop": "Magic Crystal"},
]

BOSSES = [
    {"name": "🔥 Crimson Drake", "min_lvl": 3, "hp": 280, "atk": 30, "def": 14, "xp": 260, "gold": 380, "drop": "Dragon Scale"},
    {"name": "❄️ Frost Wyvern", "min_lvl": 6, "hp": 460, "atk": 42, "def": 22, "xp": 480, "gold": 680, "drop": "Dragon Scale"},
    {"name": "👑 Abyssal Dragon Lord", "min_lvl": 10, "hp": 750, "atk": 58, "def": 30, "xp": 900, "gold": 1300, "drop": "Dragon Scale"},
]


def load_json(path: Path) -> dict:
    if not path.exists():
        return {}
    with path.open("r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path: Path, data: dict) -> None:
    with path.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_players() -> dict:
    return load_json(PLAYERS_FILE)


def save_players(data: dict) -> None:
    save_json(PLAYERS_FILE, data)


def load_guilds() -> dict:
    return load_json(GUILDS_FILE)


def save_guilds(data: dict) -> None:
    save_json(GUILDS_FILE, data)


def load_mod_requests() -> dict:
    return load_json(MOD_REQUESTS_FILE)


def save_mod_requests(data: dict) -> None:
    save_json(MOD_REQUESTS_FILE, data)


def get_all_admins() -> set[int]:
    data = load_json(ADMINS_FILE)
    saved_ids = {int(uid) for uid in data.get("admins", [])}
    return set(OWNER_IDS) | saved_ids


def add_admin(user_id: int) -> None:
    admins = sorted(get_all_admins() | {int(user_id)})
    save_json(ADMINS_FILE, {"admins": admins})


def remove_admin(user_id: int) -> None:
    admins = sorted(get_all_admins() - {int(user_id)})
    save_json(ADMINS_FILE, {"admins": admins})


def load_custom_monsters() -> dict:
    data = load_json(CUSTOM_MONSTERS_FILE)
    if "monsters" not in data:
        data["monsters"] = []
    if "bosses" not in data:
        data["bosses"] = []
    return data


def save_custom_monsters(data: dict) -> None:
    save_json(CUSTOM_MONSTERS_FILE, data)


def get_all_monsters() -> list[dict]:
    custom = load_custom_monsters().get("monsters", [])
    return MONSTERS + custom


def get_all_bosses() -> list[dict]:
    custom = load_custom_monsters().get("bosses", [])
    return BOSSES + custom


def get_skill_multiplier(p: dict) -> float:
    c_info = CLASSES.get(p.get("class_key", "warrior"), CLASSES["warrior"])
    skill_lvl = max(1, int(p.get("skill_level", 1)))
    return round(c_info["skill_mult"] + (skill_lvl - 1) * 0.12, 2)


def get_total_stats(p: dict) -> tuple[int, int]:
    atk = p["atk"]
    defense = p["def"]

    weapon = p.get("weapon")
    if weapon and weapon in ITEMS:
        atk += ITEMS[weapon].get("atk", 0) + p.get("weapon_plus", 0) * 3
        defense += ITEMS[weapon].get("def", 0)

    armor = p.get("armor")
    if armor and armor in ITEMS:
        atk += ITEMS[armor].get("atk", 0)
        defense += ITEMS[armor].get("def", 0) + p.get("armor_plus", 0) * 2

    guilds = load_guilds()
    g_name = p.get("guild")
    if g_name and g_name in guilds:
        g_lvl = guilds[g_name].get("level", 1)
        atk += g_lvl * 2
        defense += g_lvl * 2

    return atk, defense


def get_luck_bonuses(player: dict) -> tuple[float, float]:
    luk = int(player.get("luk", 5))
    crit_chance = min(60.0, 5.0 + (luk * 0.6))
    drop_bonus = min(50.0, luk * 0.5)
    return round(crit_chance, 1), round(drop_bonus, 1)


def get_reflex_dodge(player: dict) -> float:
    ref = int(player.get("ref", 8))
    dodge_chance = min(55.0, 3.0 + (ref * 0.55))
    return round(dodge_chance, 1)