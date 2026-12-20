"""Unit upgrades and looks: oaths, Neural Upgrade, calibration, Coalition and fairy upgrades,
skins, favourites and special effects.

Reply formats (from the client's handlers); every reply is "1" unless shown:
  Gun/contract           {"soul_bond_time"} (guarded)  {"gun_with_user_id"}  GF.Battle.Gun$$RequestContract
  Sangvis/contract       {"soul_bond_time"}            {"sangvis_with_user_id"}  RequestSangvisContract
  Gun/mindupdate         {"prize_info": {} (a reward Package), "equip_load": {} (unguarded; the
                         exclusive gear of the last step), optional adjutant_skin_item}
                         {"gun_with_user_id"}            RequestGunMindupdate
  Equip/adjust           {"<stat>": calibration 0-10000, ...} for each stat the equipment has
                         (ResearchEquipmentCalibrationController$$GetBounsTypeAfterDict);
                         applied immediately with one opportunity to restore the prior attributes
  Equip/resumeAdjust     {"<stat>": prior calibration 0-10000, ...}  {"equip_with_user_id"}
  Fairy/adjust           {"passive_skill"}  {"fairy_with_user_id"}  RequestFairyCalibration; kept in
                         last_adjust until Fairy/adjustConfirm
  Fairy/modUpdate        {"fairy_with_user_id"}
  Sangvis/advance        {"status": true} (get_Bool)  {"sangvis_with_user_id"}
  Sangvis/resolution     {"sangvis_with_user_id", "sangvis_list": [duplicates used]}
  Sangvis/skillUpgrade   {"sangvis_with_user_id", "upgrade_slot", "skill", "if_quick", "to_level"},
                         finished by Sangvis/finishUpgrade {"upgrade_slot", "if_quick"}
  Gun/setCollect, Fairy/setCollect, Sangvis/setCollect  {"<kind>_with_user_id", "is_collect"}
  Dorm/changeSkin        {"gun_with_user_id", "skin_id"}    Fairy/changeSkin {"fairy_with_user_id", "skin_id"}
  Sangvis/changeSkin     {"sangvis_with_user_id", "skin"}   Sangvis/setSign {"sangvis_with_user_id", "sign"}
  Gun/onSpecialEffect    {"gun_with_user_id", "special_effect_id"}   Gun/offSpecialEffect {"gun_with_user_id"}
  Sangvis/setSpecialEffect {"sangvis_with_user_id", "special_effect"}
The equipment calibration callback mirrors the debit locally. The server settles the
four resources and the calibration vouchers before saving the pending roll.
"""
import random
import time
from functools import lru_cache

from . import stc, tactics
from .factory import BUILD_RESOURCES, _add
from .inventory import _remove_keyed, start_skill_training
from .workshop import (coalition_hp, sync_coalition_hp, STAT_KEYS, _find, _talents, _values,
                       equips, fairies, owned_instances, valid_materials)

MAX_MOD = 3
MOD_OFFSET = 20000      # a doll's Neural Upgrade row: the save holds this id from the first step on
MAX_ADVANCE = 5
MAX_RESOLUTION = 4


@lru_cache(maxsize=1)
def _config():
    return {r["parameter_name"]: r["parameter_value"] for r in stc.catch("game_config_info")}


def _favor_cap(modded):
    key = "favor_mindupdate_toplimit" if modded else "favor_soulbind_toplimit"
    return str(int(_config().get(key) or (2000000 if modded else 1500000)))


def _unit(state, kind, body):
    return _find(state.get(f"{kind}_with_user_info"), (body or {}).get(f"{kind}_with_user_id") or 0)


# --- oaths and Neural Upgrade

def gun_contract(state, body):
    g = _unit(state, "gun", body)
    if g is None:
        return None
    now = int(time.time())
    g["soul_bond"], g["soul_bond_time"] = "1", str(now)
    g["max_favor"] = g["favor_toplimit"] = _favor_cap(int(g.get("if_modification") or 0) > 0)
    return {"soul_bond_time": now}


def sangvis_contract(state, body):
    s = _unit(state, "sangvis", body)
    if s is None:
        return None
    now = int(time.time())
    s["soul_bond"], s["soul_bond_time"] = "1", str(now)
    s["max_favor"] = s["favor_toplimit"] = _favor_cap(False)
    return {"soul_bond_time": now}


def mod_gun_id(gun_id, mod):
    """The gun row a doll at Neural Upgrade step mod uses: its upgrade row (id + 20000) once upgraded.
    The client switches to that row itself (RequestGunMindupdate sets info = gunInfoOtherMod) and on
    login takes skills, art and the upgrade list from the gun_id the save holds."""
    from .factory import guns
    gun_id = int(gun_id)
    if int(mod or 0) > 0 and gun_id < MOD_OFFSET and gun_id + MOD_OFFSET in guns():
        return gun_id + MOD_OFFSET
    return gun_id


def plain_upgrades():
    """Ids of Neural Upgrade rows whose code has no "Mod": mod-made upgrades on the base doll's art. The game's
    own upgrade rows all have one (M4A1Mod), and the base doll's bundles carry its "<code>_mod" step 1-2
    pictures; these dolls have none (client_patch/mod_upgrade_art.lua)."""
    from .factory import guns
    rows = guns()
    return sorted(i for i, r in rows.items()
                  if MOD_OFFSET < i < MOD_OFFSET + 10000 and i - MOD_OFFSET in rows and "Mod" not in str(r.get("code") or ""))


def plain_codes():
    """The art codes of the mod-made upgrades (their base dolls' codes), for client_patch/mod_upgrade_art.lua."""
    from .factory import guns
    rows = guns()
    return sorted({str(rows[i].get("code")) for i in plain_upgrades() if rows[i].get("code")})


def fix_mod_ids(state):
    """Upgraded dolls saved under their base id (by older builds) moved to their upgrade row. Returns the count."""
    n = 0
    for g in state.get("gun_with_user_info") or []:
        new = mod_gun_id(g.get("gun_id") or 0, g.get("if_modification"))
        if new != int(g.get("gun_id") or 0):
            g["gun_id"] = str(new)
            n += 1
    return n


def mindupdate(state, body):
    g = _unit(state, "gun", body)
    if g is None or int(g.get("if_modification") or 0) >= MAX_MOD:
        return None
    g["if_modification"] = str(int(g.get("if_modification") or 0) + 1)
    g["gun_id"] = str(mod_gun_id(g["gun_id"], g["if_modification"]))
    if str(g.get("skill2") or "0") == "0":
        g["skill2"] = "1"       # the first Neural Upgrade step unlocks the second skill
    if g.get("soul_bond") == "1":
        g["max_favor"] = g["favor_toplimit"] = _favor_cap(True)
    return {"prize_info": {}, "equip_load": {}}


# --- calibration

CALIBRATION_VOUCHER = "44"
EQUIP_FULL_CALIBRATION_PERCENT = 80


def _equip_calibration_cost(adjust_count):
    """CN 30810 uses the next attempt, with the fifth rectify_cost value as fallback."""
    resources = _config()["rectify_cost"].split(",")
    if len(resources) != 5:
        return None
    mp, ammo, mre, part, default_vouchers = map(int, resources)
    tiers = {}
    for entry in _config()["rectify_voucher_cost"].split(","):
        attempt, vouchers = map(int, entry.split("-"))
        if attempt < 1 or vouchers < 1 or attempt in tiers:
            return None
        tiers[attempt] = vouchers
    if min(mp, ammo, mre, part) < 0 or default_vouchers < 1 or adjust_count < 0:
        return None
    return {"mp": mp, "ammo": ammo, "mre": mre, "part": part,
            "voucher_44": tiers.get(adjust_count + 1, default_vouchers)}


def _calibration_stock(state, costs):
    user = state["user_info"]
    stock = next((item for item in _values(state.get("item_with_user_info") or [])
                  if str(item["item_id"]) == CALIBRATION_VOUCHER), {})
    if (int(stock.get("number") or 0) < costs["voucher_44"]
            or any(int(user.get(key) or 0) < costs[key] for key in BUILD_RESOURCES)):
        return None
    return stock


def _pay_calibration(state, stock, costs):
    if costs["voucher_44"]:
        _add(stock, "number", -costs["voucher_44"])
    for key in BUILD_RESOURCES:
        if costs[key]:
            _add(state["user_info"], key, -costs[key])


def equip_adjust(state, body, rng=random):
    e = _unit(state, "equip", body)
    if e is None:
        return None
    try:
        row = equips()[int(e["equip_id"])]
        if (int(row["rank"]) not in (2, 3, 4, 5) or int(row["is_show"]) != 1
                or int(row.get("skill_level_up") or 0)):
            return None
        keys = [key for key in STAT_KEYS if str(row.get(key) or "").strip()]
        # Only charge for models with a native variable stat. Fixed fields on the
        # same model are still included in the reply expected by the client.
        ranges = {key: tuple(map(int, str(row[key]).split(","))) for key in keys}
        if any(len(bounds) != 2 or bounds[0] > bounds[1] for bounds in ranges.values()):
            return None
        variable = [key for key, (low, high) in ranges.items() if low < high]
        previous = {key: int(e.get(key) or 0) for key in keys}
        if (not variable or any(not 0 <= value <= 10000 for value in previous.values())
                or all(previous[key] == 10000 for key in variable)):
            return None
        count = int(e.get("adjust_count") or 0)
        costs = _equip_calibration_cost(count)
        if costs is None:
            return None
        if tactics.value("free_workshop"):
            costs = dict.fromkeys(costs, 0)
        stock = _calibration_stock(state, costs)
        if stock is None:
            return None
    except (KeyError, TypeError, ValueError):
        return None

    # One chance per item, independent of its number of stats. Reserve the
    # maximum for a successful roll so even single-stat gear has the exact rate.
    if rng.randint(1, 100) <= EQUIP_FULL_CALIBRATION_PERCENT:
        roll = dict.fromkeys(keys, 10000)
    else:
        roll = {key: rng.randint(0, 9999) for key in keys}
    _pay_calibration(state, stock, costs)
    # The native page keeps the roll on exit without sending a confirm request.
    # Its “restore” button is optional and does not refund the paid attempt.
    e.update({key: str(value) for key, value in roll.items()}, adjust_count=str(count + 1), last_adjust="0")
    state["_equip_calibration_pending"] = {"instance": str(e["id"]), "before": previous, "roll": roll}
    return {"roll": roll, "costs": costs, "attempt": count + 1}


def equip_resume_adjust(state, body):
    e = _unit(state, "equip", body)
    pending = state.get("_equip_calibration_pending") or {}
    if e is None or pending.get("instance") != str(e["id"]):
        return None
    if any(str(e.get(key)) != str(value) for key, value in pending["roll"].items()):
        return None
    previous = pending["before"]
    e.update({key: str(value) for key, value in previous.items()})
    del state["_equip_calibration_pending"]
    return previous


def _calibration_fairy(state, body):
    f = _unit(state, "fairy", body)
    if not f:
        return None
    kind = int(f["fairy_id"])
    if (kind not in fairies()
            or str(f.get("user_id", state["user_info"]["user_id"])) != str(state["user_info"]["user_id"])):
        return None
    return f


def fairy_adjust(state, body, rng=random):
    # CN GetCostResourceNum reads five flat prices, independent of attempt number.
    try:
        f = _calibration_fairy(state, body)
        if not f:
            return None
        count = int(f.get("adjust_count") or 0)
        price = list(map(int, _config()["fairy_rectify_cost"].split(",")))
        if count < 0 or len(price) != 5 or min(price) < 0 or price[-1] == 0:
            return None
        free = bool(tactics.value("free_workshop"))
        costs = dict(zip((*BUILD_RESOURCES, "voucher_44"), [0] * 5 if free else price))
        stock = _calibration_stock(state, costs)
        pool = _talents()
        if stock is None or not pool:
            return None
    except (KeyError, TypeError, ValueError):
        return None
    talent = rng.choice(pool)
    _pay_calibration(state, stock, costs)
    f["last_adjust"] = str(talent)
    f["adjust_count"] = str(count + 1)
    return {"passive_skill": talent, "calibration_free": int(free)}


def fairy_adjust_confirm(state, body):
    try:
        f = _calibration_fairy(state, body)
        if not f or int(f.get("last_adjust") or 0) not in _talents():
            return None
    except (KeyError, TypeError, ValueError):
        return None
    f["passive_skill"], f["last_adjust"] = f["last_adjust"], "0"
    seen = [x for x in str(f.get("passive_skill_collect") or "").split(",") if x]
    if f["passive_skill"] not in seen:
        f["passive_skill_collect"] = ",".join(seen + [f["passive_skill"]])
    return "1"


def fairy_mod(state, body):
    f = _unit(state, "fairy", body)
    if f is None or int(f.get("mod") or 0) >= MAX_MOD:
        return None
    f["mod"] = str(int(f.get("mod") or 0) + 1)
    return "1"


# --- Coalition upgrades

def sangvis_advance(state, body):
    s = _unit(state, "sangvis", body)
    if s is None:
        return None
    previous = coalition_hp(s)
    s["sangvis_advance"] = str(min(MAX_ADVANCE, int(s.get("sangvis_advance") or 1) + 1))
    sync_coalition_hp(state, s, previous)
    return {"status": True}


def sangvis_resolution(state, body):
    body = body or {}
    s = _unit(state, "sangvis", body)
    used = body.get("sangvis_list", [])
    if s is None or not valid_materials(state, "sangvis", s["id"], used):
        return None
    if int(s.get("sangvis_resolution") or 0) >= MAX_RESOLUTION:
        return None
    level = str(min(MAX_RESOLUTION, int(s.get("sangvis_resolution") or 0) + max(1, len(used))))
    previous = coalition_hp(s)
    s["sangvis_resolution"] = s["sangvis_resolution_level"] = level
    sync_coalition_hp(state, s, previous)
    if not tactics.value("free_workshop"):
        state["sangvis_with_user_info"] = _remove_keyed(state.get("sangvis_with_user_info") or [], used)
    return "1"


def sangvis_skill_upgrade(state, body):
    body = body or {}
    s = _unit(state, "sangvis", body)
    if s is None:
        return None
    skill = int(body.get("skill") or 1)
    field = "skill_advance" if skill == 4 else f"skill{skill}"
    model = next((row for row in stc.table("sangvis") if int(row["id"]) == int(s["sangvis_id"])), {})
    group = int(model.get(field) or 0)
    skill_type = int(model.get("skill2_type") or 0) if skill == 2 else 0
    if skill_type == 3:
        # The second skill references an assist squad, whose first skill owns the training rows.
        from .squads import squad_rows
        group = int(squad_rows().get(group, {}).get("skill1") or 0)
    table = "mission_skill_config" if skill_type == 2 else "battle_skill_config"
    return start_skill_training(state, body, "sangvis", s, skill, field, group, table)


# --- looks and favourites

def set_collect(state, body):
    body = body or {}
    for kind in ("gun", "fairy", "sangvis"):
        unit = _unit(state, kind, body)
        if unit is not None:
            unit["is_collect"] = str(int(body.get("is_collect") or 0))
            return "1"
    return None


def _set_field(kind, field, key):
    def change(state, body):
        unit = _unit(state, kind, body)
        if unit is None or key not in (body or {}):
            return None
        unit[field] = str(body[key])
        return "1"
    return change


def gun_skin(state, body):
    # Gallery preview is read-only. A skin belongs to its original doll or
    # the corresponding neural upgrade. Upgrade-only aliases stay restricted.
    if not isinstance(body, dict):
        return None
    gun = _unit(state, "gun", body)
    skin = str(body.get("skin_id"))
    if not gun or not skin.isascii() or not skin.isdecimal() or len(skin) > 10 or str(int(skin)) != skin:
        return None
    if skin != "0":
        owned = state.get("skin_with_user_info") or {}
        records = owned.values() if isinstance(owned, dict) else owned
        if not any(str(r.get("skin_id")) == skin for r in records):
            return None
        model = int(gun["gun_id"])
        row = next((r for r in stc.table("skin") if int(r["id"]) == int(skin)), None)
        if not row:
            return None
        owner = int(row["fit_gun"])
        if owner <= 0 or (model != owner and not (owner < 20000 and model == 20000 + owner)):
            return None
    gun["skin"] = skin
    return "1"


fairy_skin = _set_field("fairy", "skin", "skin_id")
sangvis_skin = _set_field("sangvis", "skin", "skin")
sangvis_sign = _set_field("sangvis", "sign", "sign")
gun_effect_on = _set_field("gun", "special_effect", "special_effect_id")
sangvis_effect = _set_field("sangvis", "special_effect", "special_effect")


def gun_effect_off(state, body):
    g = _unit(state, "gun", body)
    if g is None:
        return None
    g["special_effect"] = "0"
    return "1"


# --- chips and memoirs

def squad_chip_lock(state, body):
    """Chip/changeLock {"lock_chips": [ids], "unlock_chips": [ids]} on chip_with_user_info."""
    body = body or {}
    chips = state.get("chip_with_user_info") or {}
    rows = chips.values() if isinstance(chips, dict) else chips
    lock = {str(i) for i in body.get("lock_chips") or []}
    unlock = {str(i) for i in body.get("unlock_chips") or []}
    for row in rows:
        cid = str(row.get("id") or row.get("chip_id"))
        if cid in lock:
            row["is_locked"] = "1"
        elif cid in unlock:
            row["is_locked"] = "0"
    return "1"


def sangvis_equip_chip(state, body):
    """Sangvis/equipChip {"sangvis_with_user_id", "chip_id", "chip_slot", "if_outfit"}: the save keeps
    it in sangvis_chip_with_user_info (sangvis_with_user_id, chip_slot) and the unit's chip<slot>."""
    from . import formation, owned
    if not isinstance(body, dict):
        return None
    s = _unit(state, "sangvis", body)
    slot = formation._index(body.get("chip_slot"))
    chip = str(formation._index(body.get("chip_id", 0)))
    outfit = body.get("if_outfit")
    outfit = int(outfit) if type(outfit) is bool else formation._index(outfit)
    if s is None or slot not in (1, 2) or f"chip{slot}" not in s or outfit not in (0, 1):
        return None
    chips = state.get("sangvis_chip_with_user_info") or []
    if outfit:
        # Reject an invalid replacement before detaching either side.
        target = next((r for r in chips if str(r["chip_id"]) == chip), None)
        if not target:
            return None
        boss = next((r for r in stc.table("sangvis") if str(r["id"]) == str(s["sangvis_id"])), {})
        definition = next((r for r in stc.table("sangvis_chip") if str(r["id"]) == chip), {})
        if owned.chip_fit_error(s, slot, target, boss, definition):
            return None
    for row in chips:
        if str(row.get("sangvis_with_user_id")) == str(s["id"]) and str(row.get("chip_slot")) == str(slot):
            row["sangvis_with_user_id"], row["chip_slot"] = "0", "0"
    s[f"chip{slot}"] = "0"
    if outfit:
        row = target
        if row.get("sangvis_with_user_id") not in (None, "0"):
            other = _find(state.get("sangvis_with_user_info"), row["sangvis_with_user_id"])
            if other is not None and str(other.get(f"chip{row['chip_slot']}")) == chip:
                other[f"chip{row['chip_slot']}"] = "0"
        row["sangvis_with_user_id"], row["chip_slot"] = str(s["id"]), str(slot)
        s[f"chip{slot}"] = chip
    return "1"


def memoir_list(state, body):
    """Gun/memoirList -> [{"gun_id", "stage_id"}] (the save's gun_memoir_list)."""
    return state.get("gun_memoir_list") or []


def unlock_memoir(state, body):
    """Gun/memoir {"gun_id", "stage_id"}: a Neural Upgrade story read. The first read pays its
    mindupdate_story_info prize (Memory Fragments, item 45: 50/50/100/100 for stages 1-4); the reply is
    that package (RequestUnlockMemoir reads it with Package.GetPackage), empty after."""
    from . import quests
    body = body or {}
    gid, stage = str(body.get("gun_id") or 0), str(body.get("stage_id") or 0)
    if gid == "0":
        return None
    rows = state.setdefault("gun_memoir_list", [])
    if any(str(r["gun_id"]) == gid and str(r["stage_id"]) == stage for r in rows):
        return {}
    story = next((r for r in stc.catch("mindupdate_story_info") if str(r["gun_id"]) == gid and str(r["stage_id"]) == stage), None)
    if story is None:
        return None
    rows.append({"gun_id": gid, "stage_id": stage})
    prize = quests.prizes().get(int((story or {}).get("prize_id") or 0))
    return quests.grant(state, quests._reward(prize)) if prize else {}


# --- HOC (squads) outside missions
#
def squad_up_skill(state, body):
    from collections import Counter
    from math import ceil
    from . import squads
    from .account import function_skill_reduction
    from .inventory import TRAINING_CONTRACT, _training_rows

    sid, slot, skill, target = (squads.training_number(body, key) for key in
                               ("squad_with_user_id", "skill_slot", "skill", "to_level"))
    units = owned_instances(state, "squad", [sid])
    q = units.get(str(sid)) if units else None
    if not q or skill not in (1, 2, 3) or int(q.get("rank_end_time") or 0):
        return None
    quick = body.get("if_quick", False)
    if type(quick) not in (int, bool, str) or quick not in (0, 1, "0", "1"):
        return None
    quick = bool(int(quick))
    slots = int(squads._establish(state, "603").get("parameter_1") or 0)
    acts = state.get("squad_skill_act_info") or []
    if not 1 <= slot <= slots or squads.training_busy(state, sid) or any(
            int(a["squad_skill_slot"]) == slot for a in acts):
        return None
    key = f"skill{skill}"
    current = int(q.get(key) or 0)
    row = squads.squad_rows().get(int(q["squad_id"]), {})
    group = int(row.get(key) or 0)
    if not group or not row.get("piece_item_id") or not 1 <= current < target <= 10:
        return None
    rates = dict(pair.split(":") for pair in squads._config()["squad_skill_training_battery"].split(","))
    reduction = function_skill_reduction(state, 112)
    instant = tactics.value("instant")
    charges = Counter()
    delays = []
    table = _training_rows("battle_skill_config")
    for level in range(current + 1, target + 1):
        cfg = table.get((group, level))
        if not cfg or str(cfg["train_coin_type"]) not in rates:
            return None
        kind = str(cfg["train_coin_type"])
        charges["coin" + kind] += int(cfg["train_coin_number"])
        charges[squads.BATTERY] += int(rates[kind])
        delays.append(0 if instant else ceil(int(cfg["skill_up_time"]) * (100 - reduction) / 100))
    if any(delays[:-1]) and not quick:
        return None
    if quick and any(delays):
        charges[TRAINING_CONTRACT] = sum(d > 0 for d in delays)
    if squads.charge_training(state, charges) is None:
        return None
    if quick or not delays[-1]:
        q[key] = str(target)
        # Presence of squad_skill_slot constructs SquadSkillAction, even for a zero value.
        return {}
    q[key] = str(target - 1)
    act = {"squad_with_user_id": str(sid), "squad_skill_slot": slot, "skill": skill,
           "to_level": target, "end_time": int(time.time()) + delays[-1]}
    state["squad_skill_act_info"] = [*acts, act]
    return {k: str(v) for k, v in act.items()}


def squad_finish_skill(state, body, *, quick=False):
    from . import squads
    from .inventory import TRAINING_CONTRACT
    slot = squads.training_number(body, "skill_slot")
    acts = state.get("squad_skill_act_info") or []
    matches = [a for a in acts if squads.training_number(a, "squad_skill_slot") == slot]
    if slot <= 0 or len(matches) != 1:
        return None
    act = matches[0]
    sid = str(act.get("squad_with_user_id"))
    if str(body.get("squad_with_user_id", sid)) != sid or squads.training_number(act, "end_time") <= 0:
        return None
    units = owned_instances(state, "squad", [sid])
    q = units.get(sid) if units else None
    key = "skill" + str(act.get("skill"))
    if not q or key not in ("skill1", "skill2", "skill3"):
        return None
    target = int(q[key]) + 1
    if target > 10 or int(act.get("to_level") or target) != target:
        return None
    if int(act["end_time"]) > int(time.time()):
        if not quick or squads.charge_training(state, {TRAINING_CONTRACT: 1}) is None:
            return None
    elif quick:
        return None
    q[key] = str(target)
    acts.remove(act)
    return "1"


def sangvis_collect_list(state, body):
    """Sangvis/collectList -> {"sangvis_collect_info": ...} (the save's sangvis_capture_collect_info)."""
    return {"sangvis_collect_info": state.get("sangvis_capture_collect_info") or []}


def edit_soul_bond_time(state, body):
    """Gun/edit_soul_bond_time {"gun_with_user_id", "soul_bond_time"} -> {"soul_bond_time"}."""
    g = _unit(state, "gun", body)
    if g is None or g.get("soul_bond") != "1":
        return None
    g["soul_bond_time"] = str(int((body or {}).get("soul_bond_time") or g.get("soul_bond_time") or 0))
    return {"soul_bond_time": int(g["soul_bond_time"])}


# --- Armor (vehicles) outside missions
# Vehicle/changeComponentLock {"lock", "unlock"} on vehicle_component_with_user_info; Vehicle/unlockTechTree
# {"node_id"} -> {} adds the node to the vehicle's unlocked_nodes (node ids are vehicle_id * 10000 + n).
# Vehicle repair (Vehicle/fix -> {}, fixFinish "1") changes nothing: vehicle damage is not saved.

def component_lock(state, body):
    from .formation import _set_locks
    return _set_locks(state.get("vehicle_component_with_user_info"), body)


def unlock_tech_node(state, body):
    from .squads import training_number
    node = training_number(body, "node_id")
    tech = next((t for t in stc.table("vehicle_tech_tree") if int(t["id"]) == node), None)
    if tech is None:
        return None
    vehicles = state.get("vehicle_with_user_info") or {}
    rows = vehicles.values() if isinstance(vehicles, dict) else vehicles
    v = next((r for r in rows if int(r.get("vehicle_id") or 0) == int(tech["vehicle_id"])), None)
    if v is None:
        return None
    nodes = [x for x in str(v.get("unlocked_nodes") or "").split(",") if x]
    if str(node) not in nodes:
        v["unlocked_nodes"] = ",".join(nodes + [str(node)])
    return {}


#   Vehicle/unlock {"vehicle_id"} -> {"vehicle_info": record} (RequestVehicleUnlock); the record has
#     the save's vehicle_with_user_info fields, starting with full energy (stc vehicle.energy_max).
#   Vehicle/upgradeComponent {"component_wu_id", "item_list": {"<item>": n}, "component_list": [ids]}
#     -> the upgraded component record (VehicleComponent$$UpdateInfoAfterStrength reads it): the
#     listed components and items are used up.


def unlock_vehicle(state, body):
    vid = int((body or {}).get("vehicle_id") or 0)
    row = next((r for r in stc.table("vehicle") if r["id"] == vid), None)
    vehicles = state.setdefault("vehicle_with_user_info", {})
    have = vehicles.values() if isinstance(vehicles, dict) else vehicles
    if row is None or any(int(v["vehicle_id"]) == vid for v in have):
        return None
    new_id = str(max((int(v["id"]) for v in have), default=0) + 1)
    rec = {"id": new_id, "user_id": str(state["user_info"].get("user_id", "")), "vehicle_id": str(vid), "exp": "0",
           "life": str(int(row.get("hp") or 0)), "ammo": "0", "mre": "0", "energy": str(int(row.get("energy_max") or 0)),
           "energy_bak": "0", "unlocked_nodes": "", "component": "", "common_component": "", "crew": "", "skin": "0",
           "locked_slots": ""}
    for k in ("basic_effect", "hp", "armor", "dodge", "heavy_damage", "light_damage", "reload", "atk_speed", "precision",
              "hit", "crit", "crit_dmg", "H_armor_piercing", "L_armor_piercing", "def_break"):
        rec[k] = str(int(row.get(k) or 0)) if str(row.get(k) or "0").lstrip("-").isdigit() else "0"
    if isinstance(vehicles, dict):
        vehicles[str(vid)] = rec
    else:
        vehicles.append(rec)
    return {"vehicle_info": rec}


def _component_num(value):
    text = str(value)
    if not (text.isascii() and text.isdecimal() and len(text) <= 18 and text[0] != "0"):
        raise ValueError("invalid component order number")
    return text


@lru_cache(maxsize=1)
def _component_models():
    return {int(x["id"]): x for x in stc.table("vehicle_component")}


def _component_order(state, body, recycle):
    from decimal import Decimal, ROUND_CEILING
    from . import owned, workshop

    if not isinstance(body, dict):
        return None
    raw = body.get("component_list", [])
    items = body.get("item_list", {})
    if not isinstance(raw, list) or not isinstance(items, dict) or (recycle and (not raw or items)):
        return None
    ids = {_component_num(n) for n in raw}
    target = None if recycle else _component_num(body.get("component_wu_id"))
    if len(ids) != len(raw) or target in ids:
        return None
    key = "vehicle_component_with_user_info"
    rows = state.get(key) or {}
    parts = {str(row["id"]): row for row in _values(rows)}
    if len(parts) != len(rows) or not ids <= parts.keys() or (target and target not in parts):
        return None
    if isinstance(rows, dict) and any(str(k) != str(row["id"]) for k, row in rows.items()):
        return None
    for collection in ("vehicle_with_user_info", "vehicle_preset_info"):
        for vehicle in _values(state.get(collection) or []):
            linked = set()
            for field in ("component", "common_component"):
                linked.update(owned.mapping(vehicle.get(field)).values())
            if linked & ids:
                return None
            if (target in linked and collection == "vehicle_with_user_info"
                    and workshop.heavy_repair_pending(state, "vehicle", vehicle)):
                return None

    price = [pair.split(":") for pair in _config()["vehicle_component_exp_item"].split(";")]
    rates = {k: int(v) for k, v in price}
    material = price[0][0]
    ratio = Decimal(str(_config()["vehicle_component_strengthen_ratio"]))
    gained = 0
    for iid in ids:
        part = parts[iid]
        if int(part.get("is_locked") or 0):
            return None
        model = _component_models()[int(part["component_id"])]
        value = int(model["exp_provide"]) + int((int(part["exp"]) * ratio).to_integral_value(rounding=ROUND_CEILING))
        # RequestRetireComponents rounds each part down separately.
        gained += value // rates[material] if recycle else value

    stock = state.get("item_with_user_info") or []
    wallet = {str(x["item_id"]): x for x in stock if str(x["item_id"]) in rates}
    if len(wallet) != sum(str(x["item_id"]) in rates for x in stock):
        return None
    if recycle:
        if gained:
            if material not in wallet:
                state.setdefault("item_with_user_info", []).append(
                    {"item_id": material, "number": str(gained), "last_recover_time": "0"})
            else:
                _add(wallet[material], "number", gained)
        state[key] = _remove_keyed(rows, ids)
        return "1"

    unit = parts[target]
    model = _component_models()[int(unit["component_id"])]
    steps = owned.component_exp_steps(model)
    if not 0 <= int(unit["level"]) < len(steps) - 1 or not 0 <= int(unit["exp"]) < steps[-1]:
        return None
    payments = {}
    for k, value in items.items():
        item, amount = _component_num(k), int(_component_num(value))
        if item not in rates or item in payments or item not in wallet or amount > int(wallet[item]["number"]):
            return None
        payments[item] = amount
        gained += rates[item] * amount
    if gained <= 0:
        return None
    # Real capped components retain the excess from the final feed.
    total = int(unit["exp"]) + gained
    if total > 2147483647:
        return None
    level = max(i for i, threshold in enumerate(steps) if total >= threshold)
    if level < int(unit["level"]):
        return None
    updated = dict(unit)
    owned.component_level(updated, model, level)
    updated["exp"] = str(total)
    for item, amount in payments.items():
        _add(wallet[item], "number", -amount)
    unit.update(updated)
    state[key] = _remove_keyed(rows, ids)
    return dict(unit)


def _checked_component_order(state, body, recycle):
    from .save_versions import SaveError
    try:
        return _component_order(state, body, recycle)
    except (KeyError, TypeError, ValueError, OverflowError, SaveError):
        return None


def upgrade_component(state, body):
    return _checked_component_order(state, body, False)


def disassemble_component(state, body):
    return _checked_component_order(state, body, True)


# --- fairy mod exp
#   Fairy/modExpUpdate {"fairy_with_user_id", "food": [fairy ids], "item_num"} -> {"mod_exp"} (the new
#   total; RequestFairyModExpUpdateController sets the fairy's modExp and takes item_num of the
#   game_config fairy_mindupdate_expitem item). Each fodder fairy gives its stc fairy.mod_exp, each
#   item the exp in fairy_mindupdate_expitem "<item>-<exp>".

def fairy_mod_exp(state, body):
    from . import squads
    body = body or {}
    f = _unit(state, "fairy", body)
    if f is None:
        return None
    rows = {int(r["id"]): r for r in stc.table("fairy")}
    item, _, per = next((r["parameter_value"] for r in stc.catch("game_config_info")
                         if r["parameter_name"] == "fairy_mindupdate_expitem"), "55-500").partition("-")
    food = body.get("food", [])
    amount = str(body.get("item_num", 0))
    if not valid_materials(state, "fairy", f["id"], food):
        return None
    if not amount.isascii() or not amount.isdecimal() or len(amount) > 18:
        return None
    qty = int(amount)
    if not food and not qty:
        return None
    if qty and qty > next((int(i["number"]) for i in state.get("item_with_user_info") or []
                           if str(i.get("item_id")) == item), 0):
        return None
    gained = int(per or 0) * squads._spend(state, item, qty)
    for fid in food:
        eaten = _find(state.get("fairy_with_user_info"), fid)
        if eaten is not None:
            gained += int(rows.get(int(eaten["fairy_id"]), {}).get("mod_exp") or 0)
    state["fairy_with_user_info"] = _remove_keyed(state.get("fairy_with_user_info") or [], food)
    f["mod_exp"] = str(int(f.get("mod_exp") or 0) + gained)
    return {"mod_exp": int(f["mod_exp"])}


# --- Coalition chip research (stc sangvis_chip: dev_battery_num, dev_time seconds). A chip is a
# sangvis_chip_with_user_info row; it is still being researched while its dev_time (the end time)
# is in the future, and the client finishes it by itself when that passes.
#   Sangvis/developChip {"chip_id", "if_quick", "select_item": {item: n}} "1"
#       (RequestSangvisChipStartResearchFinish: the client takes the batteries and the selected items)
#   Sangvis/finishDevelop {"chip_id"} -> {"cost_gem"} (SangvisChipResearchAction quick finish:
#       ceil(seconds left / game_config sangvis_accelerate_chip_dev) gems)

def sangvis_develop_chip(state, body, now=None):
    from . import squads
    body, now = body or {}, int(now or time.time())
    row = next((r for r in stc.table("sangvis_chip") if str(r["id"]) == str(body.get("chip_id"))), None)
    chips = state.get("sangvis_chip_with_user_info") or []
    if row is None or any(str(c["chip_id"]) == str(row["id"]) for c in chips):
        return None
    quick = body.get("if_quick", 0)
    if type(quick) is not bool and str(quick) not in ("0", "1"):
        return None
    selected = body.get("select_item") or {}
    if not isinstance(selected, dict):
        return None
    charges = {}
    battery = int(row.get("dev_battery_num") or 0)
    if battery:
        charges[squads.BATTERY] = battery
    for item in selected:
        count = squads.training_number(selected, item)
        if count < 0 or not str(item).isascii() or not str(item).isdecimal():
            return None
        if str(selected[item]) != str(count):
            return None
        if count:
            charges[str(item)] = charges.get(str(item), 0) + count
    if squads.charge_training(state, charges) is None:
        return None
    end = now if int(quick) or tactics.value("instant") else now + int(row.get("dev_time") or 0)
    state["sangvis_chip_with_user_info"] = chips
    chips.append({"user_id": str(state["user_info"].get("user_id", "")), "chip_id": str(row["id"]),
                  "dev_time": str(end), "sangvis_with_user_id": "0", "chip_slot": "0"})
    return "1"


def sangvis_finish_chip(state, body, now=None):
    now = int(now or time.time())
    chip = next((c for c in state.get("sangvis_chip_with_user_info") or []
                 if str(c["chip_id"]) == str((body or {}).get("chip_id"))), None)
    if chip is None:
        return None
    rate = next((int(r["parameter_value"]) for r in stc.catch("game_config_info")
                 if r["parameter_name"] == "sangvis_accelerate_chip_dev"), 333)
    gems = -(-max(0, int(chip["dev_time"]) - now) // max(1, rate))
    if tactics.value("instant") or tactics.value("free_workshop"):
        gems = 0
    ui = state["user_info"]
    if int(ui.get("gem") or 0) < gems:
        return None
    ui["gem"] = str(int(ui["gem"]) - gems)
    chip["dev_time"] = str(min(int(chip["dev_time"]), now))
    return {"cost_gem": gems}


# --- Coalition transfer
#   Sangvis/trans {"sangvis_with_user_id_from", "sangvis_with_user_id_to", "if_trans_special"} "1"
#   (RequestSangvisTransfer swaps the two units): if_trans_special swaps only the special-unit mark;
#   otherwise level, exp, resolution, HP, advance, affection and the advance skill swap, and skill3
#   too when the unit is stc sangvis type 2. SIMPLIFIED: the transfer's core cost (counted by the
#   client, not sent) is not taken.
TRANS_FIELDS = ("sangvis_level", "sangvis_exp", "sangvis_resolution", "sangvis_resolution_level", "life",
                "sangvis_advance", "favor", "skill_advance")
SANGVIS_TYPE_SKILL3 = 2


def sangvis_transfer(state, body):
    body = body or {}
    a = _find(state.get("sangvis_with_user_info"), body.get("sangvis_with_user_id_from") or 0)
    b = _find(state.get("sangvis_with_user_info"), body.get("sangvis_with_user_id_to") or 0)
    if a is None or b is None or a is b:
        return None
    fields = ["sangvis_is_special"] if int(body.get("if_trans_special") or 0) else list(TRANS_FIELDS)
    if fields != ["sangvis_is_special"]:
        kind = {int(r["id"]): int(r.get("type") or 0) for r in stc.table("sangvis")}.get(int(a["sangvis_id"]))
        if kind == SANGVIS_TYPE_SKILL3:
            fields.append("skill3")
    left, right = coalition_hp(a), coalition_hp(b)
    for f in fields:
        a[f], b[f] = b.get(f, "0"), a.get(f, "0")
    if "life" in fields:
        sync_coalition_hp(state, a, right)
        sync_coalition_hp(state, b, left)
    return "1"


# Vehicle/taskInfo {} -> {"vehicle_unlock_task_info": {task_type: progress}} (RequestVehicleUnlockTask): a number
#   for every task of that type, or "<condition>-<progress>,..." for tasks with a condition.
#   APPROXIMATION: the save has no kill count, so i_kill_enemy_all counts as done; mission_medal_all
#   counts each map's medal1, medal2 and medal4.
def vehicle_task_info(state, body):
    from . import quests
    records = state.get("mission_with_user_info") or []
    guide = str((state.get("guide_info") or {}).get("guide") or "")
    guns_owned = quests._rows(state, "gun_with_user_info")
    squads_owned = quests._rows(state, "squad_with_user_info")
    info = {"commander_level": int(state["user_info"].get("lv") or 0),
            "mission_medal_all": sum(1 for r in records for k in ("medal1", "medal2", "medal4") if str(r.get(k)) == "1"),
            "mission_bestrank5": sum(1 for r in records if str(r.get("bestrank")) == "5")}
    conds = {}
    for row in stc.table("vehicle_unlock_task"):
        kind, cond = row["task_type"], str(row["condition"])
        if kind == "i_gun_level":
            n = sum(1 for g in guns_owned if int(g.get("gun_level") or 0) >= int(cond))
            n += sum(1 for g in quests._rows(state,"sangvis_with_user_info") if int(g.get("sangvis_level") or 0)>=int(cond))
        elif kind == "i_squad_level":
            n = sum(1 for q in squads_owned if int(q.get("squad_level") or 0) >= int(cond))
        elif kind == "c_guide_complete":
            import re
            n = int(int(cond) in quests._cleared(state) or cond in re.findall(r"[0-9]+",guide))
        elif kind == "i_kill_enemy_all":
            n = int((state.get("_quest") or {}).get("counters",{}).get("ares_kill",0))
        else:
            continue
        conds.setdefault(kind, []).append(f"{cond}-{n}")
    info.update({k: ",".join(v) for k, v in conds.items()})
    return {"vehicle_unlock_task_info": info}
