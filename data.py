import json
import os
from typing import Any
from pathlib import Path

PLAYERS_FILE = "save_data/users.json"
CUSTOM_MONSTERS_FILE = "save_data/monsters.json"
GUILDS_FILE = "save_data/guilds.json"
ADMINS_FILE = "save_data/admins.json"
CUSTOM_ITEMS_FILE = "save_data/items.json"

# ใส่ User ID ของแอดมินบอทที่นี่
ADMIN_IDS: set[int] = {1366815596091674828,1495814296885965919,1257221930180808767,1444581350454726840,1392495026650742998}

# ใส่ Channel ID ห้องรับคำร้อง/แจ้งแอดมิน (ถ้ายังไม่มีให้ใส่ 0 ไว้ก่อนได้)
MOD_REQUEST_CHANNEL_ID: int = 0

WEAPON_CATEGORIES: list[str] = [
    "ดาบ",
    "โล่",
    "คฑา",
    "มีดสั้น",
    "อุปกรณ์",
]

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
        "fav_weapons": ["ดาบ", "โล่"],
        "perk_name": "Battle Hardened",
        "perk_desc": "บัพประจำสาย: ถนัด [ดาบ, โล่] เพิ่มพลังโจมตี/ป้องกันเมื่อถืออาวุธตรงสาย และฟื้นฟู MP หลังจบศึก",
        "perk_crit_bonus": 2.0,
        "perk_mp_regen": 5,
        "fav_weapon_atk_bonus": 4,
        "fav_weapon_def_bonus": 4,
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
        "fav_weapons": ["คฑา"],
        "perk_name": "Mana Resonance",
        "perk_desc": "บัพประจำสาย: ถนัด [คฑา] เพิ่มพลังโจมตีเมื่อถือคฑาและฟื้นฟู MP หลังจบการต่อสู้",
        "perk_crit_bonus": 3.0,
        "perk_mp_regen": 14,
        "fav_weapon_atk_bonus": 5,
        "fav_weapon_def_bonus": 1,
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
        "fav_weapons": ["มีดสั้น"],
        "perk_name": "Deadly Precision",
        "perk_desc": "บัพประจำสาย: ถนัด [มีดสั้น] เพิ่มพลังโจมตีเมื่อถือมีดสั้นและเพิ่มโอกาสติดคริติคอล",
        "perk_crit_bonus": 7.0,
        "perk_mp_regen": 6,
        "fav_weapon_atk_bonus": 5,
        "fav_weapon_def_bonus": 1,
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
        "fav_weapons": ["ดาบ", "โล่"],
        "perk_name": "Vow of Protection",
        "perk_desc": "บัพประจำสาย: ถนัด [ดาบ, โล่] เพิ่มความมั่นคงทางป้องกันและโจมตีเมื่อสวมใส่ตรงสาย",
        "perk_crit_bonus": 2.0,
        "perk_mp_regen": 8,
        "fav_weapon_atk_bonus": 3,
        "fav_weapon_def_bonus": 5,
    },
    "artificer": {
        "label": "Artificer (นักประดิษฐ์)",
        "hp": 115,
        "mp": 95,
        "atk": 19,
        "def": 9,
        "spd": 13,
        "ref": 11,
        "luk": 10,
        "skill": "Tesla Coil & Gatling",
        "skill_desc": "ระดมยิงกระสุนเครื่องกลและปล่อยกระแสไฟฟ้าใส่เป้าหมาย",
        "skill_mp": 16,
        "fav_weapons": ["อุปกรณ์"],
        "perk_name": "Overclock Gear",
        "perk_desc": "บัพประจำสาย: ถนัดอาวุธหมวด [อุปกรณ์] (ปืน/เครื่องจักร) ได้โบนัส ATK/DEF เพิ่ม และเพิ่มโอกาสคริติคอล",
        "perk_crit_bonus": 6.0,
        "perk_mp_regen": 10,
        "fav_weapon_atk_bonus": 5,
        "fav_weapon_def_bonus": 2,
    },
}

ITEMS: dict[str, dict[str, Any]] = {
    "HP Potion": {
        "label": "HP Potion",
        "type": "consumable",
        "price": 30,
        "heal_hp": 60,
        "heal_mp": 0,
        "desc": "ฟื้นฟู HP 60 หน่วย",
        "image_url": "",
    },
    "MP Potion": {
        "label": "MP Potion",
        "type": "consumable",
        "price": 35,
        "heal_hp": 0,
        "heal_mp": 50,
        "desc": "ฟื้นฟู MP 50 หน่วย",
        "image_url": "",
    },
    "Iron Sword": {
        "label": "Iron Sword (ดาบเหล็ก)",
        "type": "weapon",
        "weapon_type": "ดาบ",
        "price": 150,
        "atk_bonus": 6,
        "desc": "ดาบเหล็กพื้นฐาน หมวด: ดาบ",
        "image_url": "",
    },
    "Aegis Buckler": {
        "label": "Aegis Buckler (โล่บัคเลอร์)",
        "type": "armor",
        "weapon_type": "โล่",
        "price": 180,
        "def_bonus": 7,
        "desc": "โล่ป้องกันการโจมตี หมวด: โล่",
        "image_url": "",
    },
    "Arcane Staff": {
        "label": "Arcane Staff (คฑาอาคม)",
        "type": "weapon",
        "weapon_type": "คฑา",
        "price": 210,
        "atk_bonus": 9,
        "desc": "คฑาเสริมพลังเวท หมวด: คฑา",
        "image_url": "",
    },
    "Night Dagger": {
        "label": "Night Dagger (มีดสั้นรัตติกาล)",
        "type": "weapon",
        "weapon_type": "มีดสั้น",
        "price": 195,
        "atk_bonus": 8,
        "desc": "มีดสั้นว่องไว หมวด: มีดสั้น",
        "image_url": "",
    },
    "Pulse Rifle": {
        "label": "Pulse Rifle (ปืนไรเฟิลพัลส์)",
        "type": "weapon",
        "weapon_type": "อุปกรณ์",
        "price": 260,
        "atk_bonus": 11,
        "desc": "อาวุธปืนพลังงานสำหรับนักประดิษฐ์ หมวด: อุปกรณ์",
        "image_url": "",
    },
    "Clockwork Sawblade": {
        "label": "Clockwork Sawblade (ใบเลื่อยจักรกล)",
        "type": "weapon",
        "weapon_type": "อุปกรณ์",
        "price": 220,
        "atk_bonus": 9,
        "desc": "เครื่องจักรใบเลื่อยเฟือง หมวด: อุปกรณ์",
        "image_url": "",
    },
    "Leather Armor": {
        "label": "Leather Armor (เกราะหนัง)",
        "type": "armor",
        "def_bonus": 5,
        "price": 140,
        "desc": "ชุดเกราะหนัง เพิ่ม DEF +5",
        "image_url": "",
    },
}

CRAFT_RECIPES: dict[str, dict[str, Any]] = {
    "Iron Sword": {
        "result": "Iron Sword",
        "gold_cost": 80,
        "materials": {"HP Potion": 1},
        "desc": "หลอมดาบเหล็ก (หมวด: ดาบ)",
    },
    "Aegis Buckler": {
        "result": "Aegis Buckler",
        "gold_cost": 95,
        "materials": {"HP Potion": 1},
        "desc": "ตีโล่บัคเลอร์ (หมวด: โล่)",
    },
    "Arcane Staff": {
        "result": "Arcane Staff",
        "gold_cost": 110,
        "materials": {"MP Potion": 1},
        "desc": "สร้างคฑาอาคม (หมวด: คฑา)",
    },
    "Night Dagger": {
        "result": "Night Dagger",
        "gold_cost": 100,
        "materials": {"HP Potion": 1},
        "desc": "ลับมีดสั้นรัตติกาล (หมวด: มีดสั้น)",
    },
    "Pulse Rifle": {
        "result": "Pulse Rifle",
        "gold_cost": 140,
        "materials": {"MP Potion": 1},
        "desc": "ประกอบปืนไรเฟิลพัลส์ (หมวด: อุปกรณ์)",
    },
    "Clockwork Sawblade": {
        "result": "Clockwork Sawblade",
        "gold_cost": 120,
        "materials": {"HP Potion": 1},
        "desc": "ประกอบใบเลื่อยจักรกล (หมวด: อุปกรณ์)",
    },
    "Leather Armor": {
        "result": "Leather Armor",
        "gold_cost": 75,
        "materials": {"MP Potion": 1},
        "desc": "ตัดเย็บเกราะหนังสำหรับป้องกันตัว",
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

BOSSES: list[dict[str, Any]] = [
    m for m in MONSTERS if bool(m.get("is_boss")) or str(m.get("kind", "")).lower() == "boss"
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

    default_spd = {"warrior": 10, "mage": 12, "rogue": 18, "paladin": 8, "artificer": 13}
    default_ref = {"warrior": 8, "mage": 10, "rogue": 16, "paladin": 6, "artificer": 11}
    default_luk = {"warrior": 5, "mage": 8, "rogue": 14, "paladin": 7, "artificer": 10}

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


def load_custom_items() -> dict[str, dict[str, Any]]:
    data = _load_json(CUSTOM_ITEMS_FILE, {})
    return data if isinstance(data, dict) else {}


def save_custom_items(items: dict[str, dict[str, Any]]) -> None:
    _save_json(CUSTOM_ITEMS_FILE, items)


def sync_items_with_custom() -> None:
    custom = load_custom_items()
    for name, info in custom.items():
        if isinstance(info, dict):
            ITEMS[name] = info


def get_item_image(item_name: str | None) -> str:
    if not item_name:
        return ""
    info = ITEMS.get(item_name)
    if isinstance(info, dict):
        return str(info.get("image_url") or "")
    return ""


def load_guilds() -> dict[str, dict[str, Any]]:
    data = _load_json(GUILDS_FILE, {})
    return data if isinstance(data, dict) else {}


def save_guilds(guilds: dict[str, dict[str, Any]]) -> None:
    _save_json(GUILDS_FILE, guilds)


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


def remove_admin(user_id: int) -> bool:
    uid = int(user_id)
    saved = load_saved_admins()
    removed = False
    if uid in saved:
        saved.remove(uid)
        save_saved_admins(saved)
        removed = True
    if uid in ADMIN_IDS:
        ADMIN_IDS.discard(uid)
        removed = True
    return removed


def get_class_info(player: dict[str, Any]) -> dict[str, Any]:
    ckey = str(player.get("class_key", "warrior")).lower()
    return CLASSES.get(ckey, CLASSES["warrior"])


def get_weapon_category(item_name: str | None) -> str | None:
    if not item_name:
        return None
    item_data = ITEMS.get(item_name)
    if isinstance(item_data, dict) and item_data.get("weapon_type"):
        return str(item_data["weapon_type"])
    return None


def is_using_fav_weapon(player: dict[str, Any]) -> bool:
    weapon_name = player.get("weapon")
    w_cat = get_weapon_category(weapon_name)
    if not w_cat:
        return False
    fav_list = get_class_info(player).get("fav_weapons", [])
    return w_cat in fav_list


def get_total_stats(player: dict[str, Any]) -> tuple[int, int]:
    base_atk = int(player.get("atk", 10))
    base_def = int(player.get("def", 5))
    w_plus = int(player.get("weapon_plus", 0))
    a_plus = int(player.get("armor_plus", 0))

    weapon_name = player.get("weapon")
    armor_name = player.get("armor")
    w_item = ITEMS.get(weapon_name, {}) if isinstance(weapon_name, str) else {}
    a_item = ITEMS.get(armor_name, {}) if isinstance(armor_name, str) else {}

    item_atk = int(w_item.get("atk_bonus", 4 if weapon_name else 0))
    item_def = int(a_item.get("def_bonus", 3 if armor_name else 0))

    w_bonus = item_atk + (w_plus * 3)
    a_bonus = item_def + (a_plus * 2)

    c_info = get_class_info(player)
    if is_using_fav_weapon(player):
        w_bonus += int(c_info.get("fav_weapon_atk_bonus", 4))
        a_bonus += int(c_info.get("fav_weapon_def_bonus", 2))

    return base_atk + w_bonus, base_def + a_bonus


def get_skill_multiplier(player: dict[str, Any]) -> float:
    s_lvl = max(1, int(player.get("skill_level", 1)))
    return round(1.5 + (s_lvl - 1) * 0.3, 2)


def get_reflex_dodge(player: dict[str, Any]) -> float:
    ref = max(0, int(player.get("ref", 8)))
    return round(min(45.0, ref * 1.2), 1)


def get_luck_bonuses(player: dict[str, Any]) -> tuple[float, float]:
    luk = max(0, int(player.get("luk", 5)))
    perk_crit = float(get_class_info(player).get("perk_crit_bonus", 0.0))
    crit_chance = round(min(70.0, 5.0 + luk * 0.6 + perk_crit), 1)
    drop_bonus = round(min(50.0, luk * 0.5), 1)
    return crit_chance, drop_bonus

MOD_REQUESTS_FILE = "save_data/mod_requests.json"


sync_items_with_custom()

# === MongoDB Atlas Persistence (ต่อท้าย data.py เดิม) ===
import os
from pymongo import MongoClient
from pymongo.errors import PyMongoError

_MONGO_URI = os.getenv("MONGODB_URI", "").strip()
_MONGO_DB = os.getenv("MONGODB_DB_NAME", "dragon_rpg").strip() or "dragon_rpg"
_MONGO_COL = os.getenv("MONGODB_COLLECTION", "save_data").strip() or "save_data"

_mongo_client = None
_mongo_collection = None
_mongo_initialized = False


def _get_mongo_collection():
    global _mongo_client, _mongo_collection, _mongo_initialized
    if _mongo_initialized:
        return _mongo_collection
    _mongo_initialized = True

    if not _MONGO_URI:
        return None

    try:
        _mongo_client = MongoClient(_MONGO_URI, serverSelectionTimeoutMS=5000)
        _mongo_client.admin.command("ping")
        _mongo_collection = _mongo_client[_MONGO_DB][_MONGO_COL]
        print(f"[MongoDB] เชื่อมต่อสำเร็จ -> {_MONGO_DB}.{_MONGO_COL}")
    except PyMongoError as e:
        print(f"[MongoDB] เชื่อมต่อไม่สำเร็จ: {e}")
        _mongo_collection = None

    return _mongo_collection


def mongo_load(key: str, default=None):
    """โหลดข้อมูลจาก MongoDB ตามชื่อคีย์ (เช่น 'users', 'items')"""
    col = _get_mongo_collection()
    if col is None:
        return default
    try:
        doc = col.find_one({"_id": key})
        return doc["data"] if doc and "data" in doc else default
    except PyMongoError as e:
        print(f"[MongoDB] โหลด '{key}' พลาด: {e}")
        return default


def mongo_save(key: str, data) -> bool:
    """บันทึกข้อมูลลง MongoDB ตามชื่อคีย์ (เช่น 'users', 'items')"""
    col = _get_mongo_collection()
    if col is None:
        return False
    try:
        col.update_one({"_id": key}, {"$set": {"data": data}}, upsert=True)
        return True
    except PyMongoError as e:
        print(f"[MongoDB] บันทึก '{key}' พลาด: {e}")
        return False

def _to_mongo_key(target) -> str:
    key = str(target).replace("\\", "/").strip()
    if key.startswith("./"):
        key = key[2:]
    if key.startswith("save_data/"):
        key = key[len("save_data/") :]
    if key.endswith(".json"):
        key = key[: -len(".json")]
    return key


def _load_json(path, default=None):
    key = _to_mongo_key(path)

    # 1. ลองโหลดจาก MongoDB Atlas ก่อน
    cloud_data = mongo_load(key, None)
    if cloud_data is not None:
        return cloud_data

    # 2. ถ้ายังไม่มีบน MongoDB ให้ลองอ่านจากไฟล์ JSON เดิม
    file_path = Path(path)
    if file_path.exists():
        try:
            with file_path.open("r", encoding="utf-8") as f:
                local_data = json.load(f)
            # อัปโหลดข้อมูลเดิมขึ้น MongoDB ให้เลยถ้ามีอยู่จริง
            if local_data is not None:
                mongo_save(key, local_data)
            return local_data
        except (json.JSONDecodeError, OSError):
            pass

    return default


def _save_json(path, data):
    # 1. เซฟสำรองลงไฟล์ JSON ในเครื่องตามเดิม
    file_path = Path(path)
    try:
        file_path.parent.mkdir(parents=True, exist_ok=True)
        with file_path.open("w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except OSError as e:
        print(f"[JSON Backup] เขียนไฟล์ '{path}' ไม่สำเร็จ: {e}")

    # 2. บันทึกทับลง MongoDB Atlas
    key = _to_mongo_key(path)
    mongo_save(key, data)

def load_mod_requests():
    return _load_json(MOD_REQUESTS_FILE, {})


def save_mod_requests(reqs):
    _save_json(MOD_REQUESTS_FILE, reqs)