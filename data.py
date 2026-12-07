import json
import os
from typing import Any

PLAYERS_FILE = "save_data/users.json"
CUSTOM_MONSTERS_FILE = "save_data/monsters.json"

# ใส่ User ID ของแอดมินบอทที่นี่ (เพิ่มได้หลายคนคั่นด้วยคอมม่า)
ADMIN_IDS: set[int] = {
    1366819996891874028,
    1444981398494726848,
    1495814296885965919,
    1257722193818888767,
}

CLASSES: dict[str, dict[str, Any]] = {
    "warrior": {
        "label": "Warrior (นักรบ)",
        "hp": 140,
        "mp": 40,
        "atk": 18,
        "def": 10,
        "spd": 10,
        "ref": 8,
        "luk": 5,
        "skill": "Heavy Slash",
        "skill_desc": "ฟันอย่างรุนแรงใส่เป้าหมายด้วยพลังโจมตีผสานความชำนาญ",
        "skill_mp": 12,
    },
    "mage": {
        "label": "Mage (จอมเวท)",
        "hp": 95,
        "mp": 110,
        "atk": 24,
        "def": 5,
        "spd": 12,
        "ref": 10,
        "luk": 8,
        "skill": "Arcane Burst",
        "skill_desc": "ระเบิดพลังเวทมนตร์ใส่ศัตรูอย่างรุนแรง",
        "skill_mp": 20,
    },
    "rogue": {
        "label": "Rogue (นักฆ่า)",
        "hp": 110,
        "mp": 65,
        "atk": 21,
        "def": 7,
        "spd": 18,
        "ref": 16,
        "luk": 14,
        "skill": "Shadow Strike",
        "skill_desc": "โจมตีจากเงามืดอย่างรวดเร็วและแม่นยำ",
        "skill_mp": 15,
    },
    "paladin": {
        "label": "Paladin (อัศวินศักดิ์สิทธิ์)",
        "hp": 160,
        "mp": 75,
        "atk": 16,
        "def": 14,
        "spd": 8,
        "ref": 6,
        "luk": 7,
        "skill": "Judgment Smite",
        "skill_desc": "โจมตีด้วยพลังศักดิ์สิทธิ์พร้อมความมั่นคงทางกายภาพ",
        "skill_mp": 15,
    },
}

MONSTERS: list[dict[str, Any]] = [
    {
        "name": "Forest Slime",
        "kind": "monster",
        "is_boss": False,
        "level": 1,
        "min_lvl": 1,
        "hp": 75,
        "atk": 10,
        "def": 3,
        "defense": 3,
        "spd": 7,
        "ref": 5,
        "xp": 40,
        "gold": 45,
        "drop": "HP Potion",
        "image_url": "",
    },
    {
        "name": "Shadow Wolf",
        "kind": "monster",
        "is_boss": False,
        "level": 3,
        "min_lvl": 3,
        "hp": 120,
        "atk": 16,
        "def": 6,
        "defense": 6,
        "spd": 15,
        "ref": 12,
        "xp": 95,
        "gold": 110,
        "drop": "MP Potion",
        "image_url": "",
    },
    {
        "name": "Ruins Guardian",
        "kind": "boss",
        "is_boss": True,
        "level": 5,
        "min_lvl": 5,
        "hp": 320,
        "atk": 26,
        "def": 14,
        "defense": 14,
        "spd": 11,
        "ref": 9,
        "xp": 350,
        "gold": 420,
        "drop": "HP Potion",
        "image_url": "",
    },
]


def _load_json(path: str, default: Any) -> Any:
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(default, dict) and isinstance(data, dict):
                return data
            if isinstance(default, list) and isinstance(data, list):
                return data
            return default
    except Exception:
        return default


def _save_json(path: str, data: Any) -> None:
    folder = os.path.dirname(path)
    if folder:
        os.makedirs(folder, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def load_players() -> dict[str, dict[str, Any]]:
    data = _load_json(PLAYERS_FILE, {})
    if not isinstance(data, dict):
        return {}

    default_spd = {"warrior": 10, "mage": 12, "rogue": 18, "paladin": 8}
    default_ref = {"warrior": 8, "mage": 10, "rogue": 16, "paladin": 6}
    default_luk = {"warrior": 5, "mage": 8, "rogue": 14, "paladin": 7}

    for _, p in data.items():
        if not isinstance(p, dict):
            continue
        ckey = str(p.get("class_key", "warrior")).lower()
        c_info = CLASSES.get(ckey, CLASSES["warrior"])
        p.setdefault("spd", c_info.get("spd", default_spd.get(ckey, 10)))
        p.setdefault("ref", c_info.get("ref", default_ref.get(ckey, 8)))
        p.setdefault("luk", c_info.get("luk", default_luk.get(ckey, 5)))
        p.setdefault("stat_points", 0)
        p.setdefault("skill_level", 1)
        if not isinstance(p.get("inventory"), dict):
            p["inventory"] = {"HP Potion": 3, "MP Potion": 2}

    return data


def save_players(players: dict[str, dict[str, Any]]) -> None:
    _save_json(PLAYERS_FILE, players)


def load_custom_monsters() -> list[dict[str, Any]]:
    data = _load_json(CUSTOM_MONSTERS_FILE, [])
    return data if isinstance(data, list) else []


def save_custom_monsters(monsters: list[dict[str, Any]]) -> None:
    _save_json(CUSTOM_MONSTERS_FILE, monsters)


def get_all_admins() -> set[int]:
    admins: set[int] = set()
    for x in ADMIN_IDS:
        if isinstance(x, int):
            admins.add(x)
        elif isinstance(x, str) and x.strip().isdigit():
            admins.add(int(x.strip()))

    admins.update(load_saved_admins())

    env_ids = os.getenv("BOT_ADMIN_IDS", "")
    for part in env_ids.split(","):
        cleaned = part.strip()
        if cleaned.isdigit():
            admins.add(int(cleaned))
    return admins


def get_total_stats(player: dict[str, Any]) -> tuple[int, int]:
    base_atk = int(player.get("atk", 10))
    base_def = int(player.get("def", 5))
    w_plus = int(player.get("weapon_plus", 0))
    a_plus = int(player.get("armor_plus", 0))
    w_bonus = (4 if player.get("weapon") else 0) + (w_plus * 3)
    a_bonus = (3 if player.get("armor") else 0) + (a_plus * 2)
    return base_atk + w_bonus, base_def + a_bonus


def get_skill_multiplier(player: dict[str, Any]) -> float:
    s_lvl = max(1, int(player.get("skill_level", 1)))
    return round(1.5 + (s_lvl - 1) * 0.3, 2)


def get_reflex_dodge(player: dict[str, Any]) -> float:
    ref = max(0, int(player.get("ref", 8)))
    return round(min(45.0, ref * 1.2), 1)


def get_luck_bonuses(player: dict[str, Any]) -> tuple[float, float]:
    luk = max(0, int(player.get("luk", 5)))
    crit_chance = round(min(60.0, 5.0 + luk * 0.6), 1)
    drop_bonus = round(min(50.0, luk * 0.5), 1)
    return crit_chance, drop_bonus

ITEMS: dict[str, dict[str, Any]] = {
    "HP Potion": {
        "label": "HP Potion",
        "type": "consumable",
        "price": 30,
        "heal_hp": 60,
        "heal_mp": 0,
        "desc": "ฟื้นฟู HP 60 หน่วย",
    },
    "MP Potion": {
        "label": "MP Potion",
        "type": "consumable",
        "price": 35,
        "heal_hp": 0,
        "heal_mp": 50,
        "desc": "ฟื้นฟู MP 50 หน่วย",
    },
    "Iron Sword": {
        "label": "Iron Sword",
        "type": "weapon",
        "price": 150,
        "atk_bonus": 6,
        "desc": "ดาบเหล็กพื้นฐาน เพิ่ม ATK +6",
    },
    "Leather Armor": {
        "label": "Leather Armor",
        "type": "armor",
        "price": 140,
        "def_bonus": 5,
        "desc": "ชุดเกราะหนัง เพิ่ม DEF +5",
    },
}

CRAFT_RECIPES: dict[str, dict[str, Any]] = {
    "Iron Sword": {
        "result": "Iron Sword",
        "gold_cost": 80,
        "materials": {"HP Potion": 1},
        "desc": "หลอมดาบเหล็กสำหรับต่อสู้",
    },
    "Leather Armor": {
        "result": "Leather Armor",
        "gold_cost": 75,
        "materials": {"MP Potion": 1},
        "desc": "ตัดเย็บเกราะหนังสำหรับป้องกันตัว",
    },
}

BOSSES: list[dict[str, Any]] = [
    m for m in MONSTERS if bool(m.get("is_boss")) or str(m.get("kind", "")).lower() == "boss"
]

GUILDS_FILE = "save_data/guilds.json"


def load_guilds() -> dict[str, dict[str, Any]]:
    data = _load_json(GUILDS_FILE, {})
    return data if isinstance(data, dict) else {}


def save_guilds(guilds: dict[str, dict[str, Any]]) -> None:
    _save_json(GUILDS_FILE, guilds)

# ใส่ Channel ID ห้องรับคำร้อง/แจ้งแอดมิน (ถ้ายังไม่มีให้ใส่ 0 ไว้ก่อนได้)
MOD_REQUEST_CHANNEL_ID: int = 0

ADMINS_FILE = "save_data/admins.json"


def load_saved_admins() -> set[int]:
    data = _load_json(ADMINS_FILE, [])
    result: set[int] = set()
    if isinstance(data, list):
        for item in data:
            if isinstance(item, int):
                result.add(item)
            elif isinstance(item, str) and item.strip().isdigit():
                result.add(int(item.strip()))
    return result


def save_saved_admins(admin_ids: set[int]) -> None:
    _save_json(ADMINS_FILE, sorted(admin_ids))


def add_admin(user_id: int) -> bool:
    uid = int(user_id)
    current = get_all_admins()
    if uid in current:
        return False
    saved = load_saved_admins()
    saved.add(uid)
    save_saved_admins(saved)
    ADMIN_IDS.add(uid)
    return True