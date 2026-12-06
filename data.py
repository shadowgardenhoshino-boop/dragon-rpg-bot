import json
from pathlib import Path
from typing import Any

# ==========================================
# 1. การตั้งค่าสิทธิ์แอดมินและเส้นทางไฟล์ JSON
# ==========================================
# เปลี่ยนเป็น User ID ของคุณ (ใส่เพิ่มได้หลาย ID คั่นด้วยลูกน้ำ เช่น {111, 222})
ADMIN_IDS: set[int] = {1366815596091674828, 1257221930180808767}

DATA_DIR = Path("save_data")
USERS_FILE = DATA_DIR / "users.json"
MONSTERS_FILE = DATA_DIR / "monsters.json"
PARTIES_FILE = DATA_DIR / "parties.json"

# ==========================================
# 2. ตัวแปรหลักในหน่วยความจำ (Runtime State)
# ==========================================
users: dict[int, dict[str, Any]] = {}
pending_monsters: dict[str, dict[str, Any]] = {}
approved_monsters: dict[str, dict[str, Any]] = {}
parties: dict[str, dict[str, Any]] = {}

DEFAULT_STATS: dict[str, Any] = {
    "hp": 100,
    "max_hp": 100,
    "def": 3,
    "spd": 3,
    "str": 5,
    "acc": 4,
    "mag": 3,
    "weapon": None,
    "level": 1,
    "exp": 0,
    "stat_points": 0,
    "equipped_skills": [],
    "weapon_plus": {},
    "gold": 100,
    "party_id": None,
}

# ==========================================
# 3. ข้อมูลร้านค้าอาวุธทั่วไปและระบบตีบวก
# ==========================================
WEAPONS_SHOP: dict[str, dict[str, Any]] = {
    "iron_sword": {
        "name": "ดาบเหล็กกล้า",
        "price": 120,
        "atk": 6,
        "description": "อาวุธพื้นฐานสมดุล เหมาะกับนักผจญภัยมือใหม่",
    },
    "hunter_bow": {
        "name": "ธนูล่าอสูร",
        "price": 180,
        "atk": 8,
        "description": "เพิ่มพลังโจมตีและเน้นความแม่นยำในการซุ่มโจมตี",
    },
    "arcane_staff": {
        "name": "คทาเวทมนตร์ฝึกหัด",
        "price": 220,
        "atk": 9,
        "description": "ช่วยเสริมพลังโจมตีสายเวทและสกิล",
    },
    "shadow_dagger": {
        "name": "มีดสั้นเงามืด",
        "price": 260,
        "atk": 11,
        "description": "เบาและคล่องตัว เหมาะกับสายหลบหลีกและโจมตีเร็ว",
    },
}

MAX_WEAPON_PLUS = 10


def get_upgrade_cost(current_plus: int) -> int:
    """คำนวณค่า Gold สำหรับตีบวกระดับถัดไป"""
    return 100 + (max(0, current_plus) * 75)


def get_upgrade_success_rate(current_plus: int) -> int:
    """คำนวณโอกาสตีบวกสำเร็จ (เปอร์เซ็นต์)"""
    rate = 95 - (max(0, current_plus) * 8)
    return max(25, min(95, rate))


def get_weapon_info(weapon_id: str | None) -> dict[str, Any] | None:
    """ดึงข้อมูลอาวุธจากรหัส"""
    if not weapon_id:
        return None
    return WEAPONS_SHOP.get(weapon_id)


def get_weapon_plus_level(player: dict[str, Any], weapon_id: str | None) -> int:
    """ดึงระดับตีบวกของอาวุธชิ้นนั้น"""
    if not weapon_id:
        return 0
    return int(player.get("weapon_plus", {}).get(weapon_id, 0))


def get_total_atk(player: dict[str, Any]) -> int:
    """คำนวณพลังโจมตีรวมจาก STR + อาวุธที่สวมใส่ + ระดับตีบวก"""
    base_str = int(player.get("str", 5))
    weapon_id = player.get("weapon")
    w_info = get_weapon_info(weapon_id)
    if not w_info:
        return base_str

    plus_level = get_weapon_plus_level(player, weapon_id)
    return base_str + int(w_info["atk"]) + (plus_level * 2)


# ==========================================
# 4. ฟังก์ชันตรวจสอบสิทธิ์และการบันทึก/โหลด JSON
# ==========================================
def is_admin(user_id: int) -> bool:
    """ตรวจสอบว่า user_id เป็นแอดมินหรือไม่"""
    return user_id in ADMIN_IDS


def save_data() -> None:
    """บันทึกข้อมูลทั้งหมดลงไฟล์ JSON ในโฟลเดอร์ save_data/"""
    DATA_DIR.mkdir(exist_ok=True)

    serializable_users = {str(uid): udata for uid, udata in users.items()}
    with open(USERS_FILE, "w", encoding="utf-8") as f:
        json.dump(serializable_users, f, ensure_ascii=False, indent=2)

    with open(MONSTERS_FILE, "w", encoding="utf-8") as f:
        json.dump(
            {
                "pending": pending_monsters,
                "approved": approved_monsters,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )

    with open(PARTIES_FILE, "w", encoding="utf-8") as f:
        json.dump(parties, f, ensure_ascii=False, indent=2)


def load_data() -> None:
    """โหลดข้อมูลจากไฟล์ JSON ขึ้นมาใช้งาน"""
    global users, pending_monsters, approved_monsters, parties

    if USERS_FILE.exists():
        with open(USERS_FILE, "r", encoding="utf-8") as f:
            raw_users = json.load(f)
            users = {int(uid): ensure_level_fields(udata) for uid, udata in raw_users.items()}

    if MONSTERS_FILE.exists():
        with open(MONSTERS_FILE, "r", encoding="utf-8") as f:
            raw_mon = json.load(f)
            pending_monsters = raw_mon.get("pending", {})
            approved_monsters = raw_mon.get("approved", {})

    if PARTIES_FILE.exists():
        with open(PARTIES_FILE, "r", encoding="utf-8") as f:
            parties = json.load(f)


# ==========================================
# 5. ฟังก์ชันจัดการข้อมูลผู้เล่น / เลเวล / สเตตัส
# ==========================================
def get_user(user_id: int) -> dict[str, Any]:
    """ดึงข้อมูลผู้เล่น หากยังไม่มีให้สร้างค่าเริ่มต้น"""
    if user_id not in users:
        new_player = dict(DEFAULT_STATS)
        new_player["weapon_plus"] = {}
        new_player["equipped_skills"] = []
        users[user_id] = new_player
    return ensure_level_fields(users[user_id])


def ensure_level_fields(player: dict[str, Any]) -> dict[str, Any]:
    """รับประกันว่าข้อมูลผู้เล่นมีคีย์จำเป็นครบถ้วน (ป้องกัน KeyError)"""
    for key, default_val in DEFAULT_STATS.items():
        if key not in player:
            if isinstance(default_val, dict):
                player[key] = {}
            elif isinstance(default_val, list):
                player[key] = []
            else:
                player[key] = default_val

    player["max_hp"] = max(1, int(player.get("max_hp", player.get("hp", 100))))
    player["hp"] = max(0, min(int(player.get("hp", player["max_hp"])), player["max_hp"]))
    player["level"] = max(1, int(player.get("level", 1)))
    player["exp"] = max(0, int(player.get("exp", 0)))
    player["stat_points"] = max(0, int(player.get("stat_points", 0)))
    player["gold"] = max(0, int(player.get("gold", 0)))
    return player


def exp_for_next_level(level: int) -> int:
    """คำนวณ EXP ที่ใช้เลื่อนแต่ละเลเวล (เพิ่มขึ้นเรื่อยๆ และไม่มี Max Level)"""
    lv = max(1, int(level))
    return int(100 + (lv * 50) + (lv ** 2) * 15)


def add_exp(user_id: int, amount: int) -> dict[str, Any]:
    """เพิ่ม EXP ให้ผู้เล่นและอัปเลเวลต่อเนื่องได้ไม่จำกัด (ไม่มี Max Level)"""
    player = ensure_level_fields(get_user(user_id))
    if amount <= 0:
        return {"user": player, "levels_gained": 0, "points_gained": 0}

    player["exp"] += int(amount)
    levels_gained = 0
    points_per_level = 3

    while player["exp"] >= exp_for_next_level(player["level"]):
        needed = exp_for_next_level(player["level"])
        player["exp"] -= needed
        player["level"] += 1
        player["stat_points"] += points_per_level
        player["max_hp"] += 10
        player["hp"] = player["max_hp"]
        levels_gained += 1

    save_data()
    return {
        "user": player,
        "levels_gained": levels_gained,
        "points_gained": levels_gained * points_per_level,
    }


def allocate_stat(user_id: int, stat_name: str, amount: int = 1) -> tuple[bool, str]:
    """กระจายแต้มสเตตัส (str, def, spd, acc, mag, hp)"""
    valid_stats = {"str", "def", "spd", "acc", "mag", "hp"}
    stat_key = stat_name.strip().lower()

    if stat_key not in valid_stats:
        return False, "ชื่อสเตตัสไม่ถูกต้อง เลือกได้เฉพาะ: str, def, spd, acc, mag, hp"

    if amount <= 0:
        return False, "จำนวนแต้มต้องมากกว่า 0"

    player = ensure_level_fields(get_user(user_id))
    if player["stat_points"] < amount:
        return False, f"แต้มสเตตัสไม่พอครับ (มีอยู่ {player['stat_points']} แต้ม)"

    player["stat_points"] -= amount
    if stat_key == "hp":
        player["max_hp"] += amount * 10
        player["hp"] = min(player["max_hp"], player["hp"] + (amount * 10))
    else:
        player[stat_key] = int(player.get(stat_key, 0)) + amount

    save_data()
    return True, f"อัปเกรด **{stat_key.upper()}** เพิ่ม +{amount} เรียบร้อยแล้ว!"


# ==========================================
# 6. ฟังก์ชันจัดการปาร์ตี้และมอนสเตอร์
# ==========================================
def create_party(party_id: str, leader_id: int, name: str) -> tuple[bool, str]:
    """สร้างปาร์ตี้ใหม่"""
    pid = party_id.strip().lower()
    if not pid:
        return False, "รหัสปาร์ตี้ห้ามว่าง"
    if pid in parties:
        return False, f"มีปาร์ตี้นี้ในระบบแล้ว (`{pid}`)"

    leader = ensure_level_fields(get_user(leader_id))
    if leader.get("party_id"):
        return False, "คุณอยู่ในปาร์ตี้อื่นอยู่แล้ว กรุณาออกจากปาร์ตี้เดิมก่อน"

    parties[pid] = {
        "id": pid,
        "name": name.strip() or pid,
        "leader": leader_id,
        "members": [leader_id],
    }
    leader["party_id"] = pid
    save_data()
    return True, f"สร้างปาร์ตี้ **{parties[pid]['name']}** (`{pid}`) เรียบร้อยแล้ว!"


def submit_monster(monster_key: str, data_dict: dict[str, Any], submitted_by: int) -> tuple[bool, str]:
    """ส่งมอนสเตอร์เข้าระบบรออนุมัติ"""
    key = monster_key.strip().lower()
    if not key:
        return False, "รหัสมอนสเตอร์ห้ามว่าง"

    pending_monsters[key] = {
        "name": data_dict.get("name", key),
        "hp": int(data_dict.get("hp", 100)),
        "atk": int(data_dict.get("atk", 10)),
        "def": int(data_dict.get("def", 2)),
        "exp_reward": int(data_dict.get("exp_reward", 30)),
        "gold_reward": int(data_dict.get("gold_reward", 25)),
        "submitted_by": submitted_by,
    }
    save_data()
    return True, f"ส่งมอนสเตอร์ **{pending_monsters[key]['name']}** (`{key}`) เข้าระบบรออนุมัติแล้ว"


def approve_monster(monster_key: str) -> tuple[bool, str]:
    """แอดมินอนุมัติมอนสเตอร์จาก pending ไปยัง approved"""
    key = monster_key.strip().lower()
    if key not in pending_monsters:
        return False, f"ไม่พบมอนสเตอร์รหัส `{key}` ในรายการรออนุมัติ"

    approved_monsters[key] = pending_monsters.pop(key)
    save_data()
    return True, f"อนุมัติมอนสเตอร์ **{approved_monsters[key]['name']}** (`{key}`) เข้าสู่ระบบเรียบร้อยแล้ว!"