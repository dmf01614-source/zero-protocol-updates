"""Repair, equipment and fairy production, enhancement, retiring and gifts.

Reply formats (from the client's handlers):
  Gun/fixGuns          "1"   {"if_quick", "fix_guns": {"<gun_with_user_id>": fix_slot}}  RequestFixGun
  Gun/fixFinish        "1"   {"fix_slot"}                     RequestGunFixFinish
  Gun/quickFix         "1"   {"fix_slot"}                     RequestGunFixQuickFinish
  Sangvis/fix          "1"   {"fix_sangvis_list", "if_quick"} RequestSangvisFixStart
  Sangvis/fixFinish    "1"   {"fix_slot", "if_quick"}         RequestSangvisFixFinish
  Index/quickFix       "1"   {"gun_with_user_ids", "sangvis_with_user_ids", "squad_with_user_ids",
                             "vehicle_ids"}                   RequestQuickFixAll
  Index/fixUnbrokenTargets  {} (JSON, no keys read)  same body  RequestFixUnbrokenGuns
  Equip/develop        {"equip_id"}  {"mp","ammo","mre","part","build_slot","input_level"}
                                                    RequestStartEquipmentDevelop
  Equip/quickDevelop   "1"   {"build_slot"}           DevelopEquipmentController (CheckONE)
  Equip/finishDevelop  {"equip_with_user": {...}} (read unguarded), optional fairy_with_user (new fairy id)
  Equip/finishAllDevelop {"equip_with_user_add_list": [{"build_slot", "equip_id",
                       "equip_with_user"}], "fairy_with_user_add_list": [{"build_slot", "fairy_id",
                       "fairy_with_user_id"}], "cost_item3_num"}  RequestGetAllDevelopEquipment
  Fairy/develop        {"equip_ids": [{"slot", "info": {"type": 1, "fairy_id", "passive_skill",
                       "quality_lv"}}]} (recorded live reply)  RequestStartFairyDevelop; a quick build
                       (build_quick) is a list at the root instead: [{"fairy_with_user": {...}}]
  Fairy/finishDevelop  {"fairy_with_user": new fairy id}  {"build_slot", "if_quick"}
  Fairy/finishAllDevelop {"fairy_with_user_add_list": [...], "cost_item3_num"}  {"if_quick"}
  Equip/eatEquip       {"equip_add_exp", "cost_item50_num"}  {"equip_with_user_id", "food"}
  Fairy/eatFairy       {"add_fairy_exp"}  {"fairy_with_user_id", "food"}
  Equip/retire         "1"   {"equips": [...]}
  Sangvis/retireSangvis "1"  {"sangvises": [...]}
  Fairy/skillUpgrade   "1"   {"fairy_with_user_id", "upgrade_slot", "if_quick", "to_level"}
  Dorm/giftToGun       {"fairy_with_user_id", "fairy_exp"}
                             {"item_id", "fairy_with_user_id", "num"}  RequestGiveGiftToFairy
  Dorm/giftToGun       {"gun_with_user_id", "gun_exp", "skin_add_favor"}
                             {"item_id", "gun_with_user_id", "num", "new"}  RequestGiveGiftToGun
Battle damage is saved (missions.battle_finish), so repairs restore it. The observed maximum or the calculated Coalition cap
is kept in the save's "_max_life" (stripped from Index/index): the gun formula
(factory.gun_life) uses both level ranges, including Neural Upgrades.
Index/quickFix settles the home repair quote from the CN 30810 client. Other repair
routes retain their existing accounting. Enhancement exp uses the tables below.
"""
import math
import random
import time
from ctypes import c_float
from decimal import Decimal
from functools import lru_cache

from . import rate_up, stc, tactics
from .factory import (BUILD_RESOURCES, EQUIP_CONTRACT_ITEM, _add, _use_item, build_items, heavy_quick_price,
                      build_ready, gun_life, guns, model_life, pay_build)
from .inventory import _remove_keyed, training_material

EQUIP_OBTAIN = "3001"      # "Obtainable from Equipment Productions"
FAIRY_OBTAIN = "39"        # "Obtain from Fairy Production"
EQUIP_RARITY = {"standard": {2: 50, 3: 30, 4: 15, 5: 5}, "heavy": {3: 40, 4: 40, 5: 20}}
EQUIP_PARTS_ITEM = "50"     # enhancement parts (UserInfo.equipCapsule)
PROTOTYPE_FAIRY = 26
STAT_KEYS = ("pow", "hit", "dodge", "speed", "rate", "critical_harm_rate", "critical_percent",
             "armor_piercing", "armor", "shield", "damage_amplify", "damage_reduction",
             "night_view_percent", "bullet_number_up")


def _values(collection):
    return collection.values() if isinstance(collection, dict) else collection


def _find(collection, uid):
    if isinstance(collection, dict):
        # (vehicle_with_user_info is keyed by position, not id, in the recorded account)
        hit = collection.get(str(uid))
        if hit is not None and str(hit.get("id", uid)) == str(uid):
            return hit
        return next((x for x in collection.values() if isinstance(x, dict) and str(x.get("id")) == str(uid)), None)
    return next((x for x in collection or [] if str(x["id"]) == str(uid)), None)


def _new_id(collection):
    return str(max((int(x["id"]) for x in _values(collection or {})), default=0) + 1)


def _put(state, key, row):
    col = state.setdefault(key, {})
    if isinstance(col, dict):
        col[row["id"]] = row
    else:
        col.append(row)
    return row


# --- life and repair ---------------------------------------------------------------------

@lru_cache(maxsize=1)
def _coalition_rules():
    config = {row["parameter_name"]: row["parameter_value"] for row in stc.catch("game_config_info")}
    sizes = dict(pair.split(":") for pair in config["sangvis_shape_val"].split(","))
    resolution = {(int(r["group_id"]), int(r["lv"])): r for r in stc.table("sangvis_resolution")}
    return int(config["sangvis_base_lv"]), sizes, resolution


def coalition_hp(unit):
    """SangvisGun.UpdateData. Apply the link count before the final ceiling."""
    try:
        base, sizes, resolutions = _coalition_rules()
        row = _repair_table("sangvis")[int(unit["sangvis_id"])]
        cls = _repair_table("sangvis_type")[int(row["type"])]
        adv = _repair_table("sangvis_advance", "lv")[int(unit["sangvis_advance"])]
        res = resolutions[int(row["resolution"]), int(unit["sangvis_resolution_level"])]
        size = sizes[str(unit["sangvis_shape_n"])]
        value = int(unit["sangvis_level"]) + base - 1
        for factor in (row["ratio_hp"], row["eat_ratio"], size, adv["advance_hp"], cls["basic_hp"]):
            value = _single(value * _single(float(factor)))
        per = _single(_single(value / 1e8) / int(row["formation"]))
        full = math.ceil(_single(_single(per + int(res["resolution_hp"])) * int(res["resolution_number"])))
        return full if full > 0 else None
    except (KeyError, TypeError, ValueError, OverflowError, ZeroDivisionError):
        return None  # A legacy or removed definition has no reliable computed maximum.


def sync_coalition_hp(state, unit, previous=None):
    """Retain damage across changes of level, grade or resolution. Never revive a casualty."""
    full = coalition_hp(unit)
    if full is None:
        return
    life = int(unit.get("life") or 0)
    if previous:
        adjust_edited_life(state, "sangvis", unit, previous, life)
        return
    if life > full:
        unit["life"] = str(full)
    key = "sangvis:" + str(unit["id"])
    if key in (state.get("_max_life") or {}):
        state["_max_life"][key] = full


def _defined_life(state, kind, unit):
    if kind == "sangvis":
        return coalition_hp(unit)
    if kind == "gun" and int(unit.get("gun_id") or 0) in guns():
        return gun_life(int(unit["gun_id"]), int(unit.get("gun_level") or 1), int(unit.get("number") or 1))
    if kind == "squad" and unit.get("squad_level"):
        from . import squads
        if int(unit.get("squad_id") or 0) in squads.squad_rows():
            return squads.panel_attribute(state, unit, "hp")
    if kind == "vehicle" and "hp" in unit:
        model = _repair_table("vehicle").get(int(unit.get("vehicle_id") or 0))
        if model:
            return int(model["basic_hp"]) + int(unit["hp"] or 0)
    return None


def max_life(state, kind, unit):
    """Use the current definition before falling back to older observed HP."""
    return (_defined_life(state, kind, unit)
            or int((state.get("_max_life") or {}).get(f"{kind}:{unit.get('id')}") or unit.get("life") or 0))


def set_life(state, kind, unit, life):
    """Record damage using the active level, links and model."""
    key = f"{kind}:{unit['id']}"
    full = _defined_life(state, kind, unit) or max(max_life(state, kind, unit), int(unit.get("life") or 0))
    state.setdefault("_max_life", {})[key] = full
    unit["life"] = str(max(0, min(int(life), full)))


def adjust_edited_life(state, kind, unit, old_full, old_life):
    """A GM level or link change must not erase a wound or revive a unit."""
    full = _defined_life(state, kind, unit)
    if full:
        missing = max(0, old_full - old_life)
        unit["life"] = str(max(1, full - missing) if old_life > 0 else 0)
        key = f"{kind}:{unit['id']}"
        if key in (state.get("_max_life") or {}):
            state["_max_life"][key] = full


def _heal(state, kind, uid):
    unit = _find(state.get(f"{kind}_with_user_info"), uid)
    if unit is not None:
        unit["life"] = str(max_life(state, kind, unit))
    return unit


def _fix_pairs(state, kind, raw):
    """fix_guns / fix_sangvis_list as [(slot, unit id)]: the client sends {"<unit id>": slot}; a key that
    is no unit of the save is read the other way round ({"slot": id}); a list is [id, ...]."""
    if isinstance(raw, dict):
        units = state.get(f"{kind}_with_user_info")
        out = []
        for k, v in raw.items():
            if not str(k).isdigit() or not str(v).isdigit():
                continue
            out.append((int(k), v) if _find(units, k) is None and _find(units, v) is not None else (int(v), k))
        return out
    return [(i, v) for i, v in enumerate(raw or [], 1)]


def settle_fix_slots(state):
    """Repairs saved by an older version with slot and unit swapped: the client can't find the unit and
    refuses the login ("account data has anomalies"). Each is put the right way round."""
    for a in state.get("fix_act_info") or []:
        for kind in ("gun", "sangvis"):
            key, units = f"{kind}_with_user_id", state.get(f"{kind}_with_user_info")
            uid = str(a.get(key) or "0")
            if uid != "0" and _find(units, uid) is None and _find(units, a.get("fix_slot")) is not None:
                a["fix_slot"], a[key] = int(uid), str(a["fix_slot"])


def _start_fix(state, kind, raw, quick):
    from .quests import _config
    if not isinstance(raw, (dict, list)) or not raw or quick not in (0, 1):
        return None
    acts = state.get("fix_act_info") or []
    slots = {int(a["fix_slot"]) for a in acts}
    owners = {str(a.get(kind + "_with_user_id")) for a in acts}
    config = _config()
    plan = []
    try:
        pairs = _fix_pairs(state, kind, raw)
        if len(pairs) != len(raw):
            return None
        limit = int(state["user_info"]["max_fix_slot"])
        for slot, uid in pairs:
            uid = str(int(uid))
            if uid in owners or not 1 <= slot <= limit or slot in slots:
                return None
            unit = _find(state[kind + "_with_user_info"], uid)
            full, tickets, mp, part = _repair_quote(state, kind, unit, config)
            if not tickets:
                return None
            owners.add(uid)
            slots.add(slot)
            plan.append((slot, unit, full, tickets, mp, part))
    except (IndexError, KeyError, StopIteration, TypeError, ValueError, OverflowError, ZeroDivisionError):
        return None
    # Charge the entire order once. Instant completion changes only the
    # clock. F9 excludes repairs, as does the home quick-fix action.
    if not _pay_repairs(state, sum(p[3] for p in plan) if quick else 0,
                        sum(p[4] for p in plan), sum(p[5] for p in plan)):
        return None
    now = tactics.start_time(int(time.time()))
    for slot, unit, full, _, _, _ in plan:
        if quick:
            unit["life"] = str(full)
        else:
            uid = str(unit["id"])
            acts.append({"fix_slot": slot, "gun_with_user_id": uid if kind == "gun" else "0",
                         "sangvis_with_user_id": uid if kind == "sangvis" else "0", "start_time": now})
    if not quick:
        state["fix_act_info"] = acts
    return "1"


def fix_guns(state, body):
    body = body or {}
    return _start_fix(state, "gun", body.get("fix_guns"), int(body.get("if_quick") or 0))


def fix_sangvis(state, body):
    body = body or {}
    return _start_fix(state, "sangvis", body.get("fix_sangvis_list"), int(body.get("if_quick") or 0))


def fix_finish(state, body):
    from .quests import _config
    body = body or {}
    slot = int(body.get("fix_slot") or 0)
    acts = state.get("fix_act_info") or []
    act = next((a for a in acts if int(a["fix_slot"]) == slot), None)
    if not act:
        return None
    kind = "gun" if int(act.get("gun_with_user_id") or 0) else "sangvis"
    unit = _find(state.get(kind + "_with_user_info"), act.get(kind + "_with_user_id"))
    try:
        full, tickets, _, _ = _repair_quote(state, kind, unit, _config())
    except (IndexError, KeyError, StopIteration, TypeError, ValueError, ZeroDivisionError):
        return None
    if int(body.get("if_quick") or 0):
        if int(act.get("start_time") or 0) == 0 or not _pay_repairs(state, tickets, 0, 0):
            return None
        if kind == "gun":
            # Gun/quickFix advances the timer. The client then collects
            # the same slot with Gun/fixFinish, including after a relog.
            act["start_time"] = 0
            return "1"
    unit["life"] = str(full)
    acts.remove(act)
    return "1"


QUICK_FIX_ITEM = "4"
QUICK_FIX_TARGETS = {
    "gun": "gun_with_user_ids",
    "sangvis": "sangvis_with_user_ids",
    "squad": "squad_with_user_ids",
    "vehicle": "vehicle_ids",
}


def repair_targets(body):
    """IDs are instances except for vehicle_ids, which contains unique model IDs."""
    if not isinstance(body, dict):
        return None
    targets = {}
    for kind, field in QUICK_FIX_TARGETS.items():
        ids = body.get(field, [])
        if not isinstance(ids, list):
            return None
        ids = [str(i) for i in ids]
        if any(not i.isascii() or not i.isdecimal() or len(i) > 10 or int(i) == 0 for i in ids):
            return None
        targets[kind] = sorted({str(int(i)) for i in ids})
    return targets


def _single(value):
    """Unity's quote arithmetic rounds intermediate results to System.Single."""
    return c_float(value).value


def _repair_config(config, key):
    return tuple(_single(float(v)) for v in config[key].replace(";", ",").split(","))


@lru_cache(maxsize=None)
def _repair_table(table, id_field="id"):
    return {int(row[id_field]): row for row in stc.table(table)}


def _repair_hp(state, kind, unit, model, config):
    if kind == "gun":
        level = int(unit.get("gun_level") or 1)
        return model_life(model, level, int(unit.get("number") or 1), config)
    full = _defined_life(state, kind, unit)
    if full:
        return full
    recorded = int((state.get("_max_life") or {}).get(f"{kind}:{unit['id']}") or 0)
    if recorded:
        return recorded

    # These older records may predate damage tracking. A damaged unit's saved
    # current HP alone cannot establish its full HP.
    return 0


def _quick_repair_price(kind, unit, model, life, full, config):
    """GetFixInformation/GetFixCost and the contract count for home repairs."""
    if life >= full:
        return 0, 0, 0
    if kind in ("gun", "sangvis"):
        damage = full - life
        if life >= _single(full * _single(float(config["damaged_life_percentage"]) / 100)):
            return 0, 0, 0
        if kind == "gun":
            row = next(r for r in stc.catch("gun_type_info") if int(r["id"]) == int(model["type"]))
            scale, extra, base, threshold, slope = _repair_config(config, "fix_cost_damage")
            excess = _single(_single(damage - _single(full * threshold)) / full)
            rate = _single(base + _single(excess * slope))
            scaled = _single(_single(damage / full) * scale)
            amount = _single(_single(scaled * _single(int(unit.get("number") or 1) + extra)) * rate)
            tickets = 1
        else:
            row = _repair_table("sangvis_type")[int(model["type"])]
            scale, threshold, slope = _repair_config(config, "fix_cost_sangvis2")
            excess = _single(_single(damage - _single(full * threshold)) * slope)
            amount = _single(_single(_single(scale * damage) / full) + _single(excess / full))
            tickets = int(row["repair_cost"])
        return (tickets, math.ceil(_single(amount * _single(float(row["mp_fix_ratio"])))),
                math.ceil(_single(amount * _single(float(row["part_fix_ratio"])))))
    if kind == "vehicle":
        row = _repair_table("vehicle_type")[int(model["type"])]
        amount = (full - life) // full * _repair_config(config, "fix_cost_vehicle")[1]
        tickets = int(config["vehicle_repair_cost"])
        return tickets, math.ceil(_single(amount * row["mp_fix"])), math.ceil(_single(amount * row["part_fix"]))
    row = _repair_table("squad_type", "type_id")[int(model["type"])]
    if int(row["fix_type"]) != 1:
        raise ValueError("unverified squad repair type")
    bonus, scale = _repair_config(config, "fix_cost_squad1")
    level = int(unit.get("squad_level") or 1)
    cap = int(config["squad_lv_max"])
    tickets = int(config["squad_repair_cost"].split(",")[int(model["type"]) - 1])
    amount = _single(level + bonus)
    return (
        tickets,
        math.ceil(_single(_single(_single(amount * row["mp_fix"]) / cap) * scale)),
        math.ceil(_single(_single(_single(amount * row["part_fix"]) / cap) * scale)),
    )


def _repair_quote(state, kind, unit, config):
    model = _repair_table(kind)[int(unit[f"{kind}_id"])]
    full = _repair_hp(state, kind, unit, model, config)
    life = int(unit["life"])
    if full <= 0 or life < 0:
        raise ValueError("invalid repair health")
    return (full, *_quick_repair_price(kind, unit, model, life, full, config))


def _pay_repairs(state, tickets, mp, part):
    user = state["user_info"]
    bag = _values(state.get("item_with_user_info") or [])
    stock = next((row for row in bag if str(row["item_id"]) == QUICK_FIX_ITEM), {})
    if (min(tickets, mp, part) < 0 or int(stock.get("number") or 0) < tickets
            or int(user.get("mp") or 0) < mp or int(user.get("part") or 0) < part):
        return False
    if tickets:
        _add(stock, "number", -tickets)
    if mp:
        _add(user, "mp", -mp)
    if part:
        _add(user, "part", -part)
    return True


def heavy_repair_pending(state, kind, unit):
    # Deployment carries the save instance ID. Vehicle repair uses its model ID.
    if kind == "squad":
        field, target = "squad_with_user_id", unit.get("id")
    elif kind == "vehicle":
        field, target = "vehicle_id", unit.get("vehicle_id")
    else:
        return False
    return bool(target) and any(str(a.get(field)) == str(target)
                                for a in state.get("squad_fix_act_info") or [])


def _heavy_repair_duration(kind, unit, full, config):
    model = _repair_table(kind)[int(unit[kind + "_id"])]
    if kind == "vehicle":
        info = _repair_table("vehicle_type")[int(model["type"])]
        _, ratio, base = _repair_config(config, "fix_time_vehicle_HP")
        # The 30810 quote computes the HP fraction by integer division.
        value = _single((full - int(unit["life"])) // full * ratio)
        variable = _single(value * info["fix_time"])
    else:
        info = _repair_table("squad_type", "type_id")[int(model["type"])]
        if int(info["fix_type"]) != 1:
            raise ValueError("unknown squad repair schedule")
        bonus, ratio, base = _repair_config(config, "fix_time_squad_noHP")
        value = _single(_single(int(unit["squad_level"]) + bonus) * info["fix_time"])
        variable = _single(_single(value / int(config["squad_lv_max"])) * ratio)
    return math.ceil(_single(variable + base))


def _heavy_id(value):
    text = str(value)
    if not (text.isascii() and text.isdecimal() and len(text) <= 18 and str(int(text)) == text):
        raise ValueError("invalid repair identifier")
    return int(text)


def _heavy_target(state, kind, target):
    field = "vehicle_id" if kind == "vehicle" else "id"
    return next(u for u in _values(state[kind + "_with_user_info"]) if str(u[field]) == str(target))


def heavy_repair(state, body, route):
    """Shared HOC/vehicle slots. Validate the entire order before payment or mutation."""
    from . import squads
    from .quests import _config

    if not isinstance(body, dict) or state.get("_mission"):
        return None
    cfg = _config()
    limit = int(cfg["squad_fix_slots"])
    now = int(time.time())
    queue = state.get("squad_fix_act_info") or []
    if not isinstance(queue, list):
        return None
    occupied = {int(r["squad_fix_slot"]): r for r in queue}
    if len(occupied) != len(queue):
        return None
    start = route in ("Squad/fixSquads", "Vehicle/fix")
    flag = body.get("if_quick", 0)
    quick = int(flag) if type(flag) is bool else _heavy_id(flag)
    if quick not in (0, 1):
        return None
    tasks = []
    if start:
        kind = "squad" if route == "Squad/fixSquads" else "vehicle"
        field = "squad_with_user_id" if kind == "squad" else "vehicle_id"
        raw = body.get("fix_squads" if kind == "squad" else "fix_vehicle_list")
        if not isinstance(raw, dict) or not 1 <= len(raw) <= limit:
            return None
        targets = {str(r[field]) for r in queue if field in r}
        slots = set(occupied)
        for key, value in raw.items():
            target, slot = _heavy_id(key), _heavy_id(value)
            if target <= 0 or str(target) in targets or slot in slots or not 1 <= slot <= limit:
                return None
            targets.add(str(target))
            slots.add(slot)
            unit = _heavy_target(state, kind, target)
            if kind == "squad" and (squads.training_busy(state, target) or int(unit.get("rank_end_time") or 0)):
                return None
            full, tickets, mp, part = _repair_quote(state, kind, unit, cfg)
            if not tickets:
                return None
            duration = _heavy_repair_duration(kind, unit, full, cfg)
            end = now if tactics.value("instant") else now + duration
            act = {field: str(target), "squad_fix_slot": slot, "end_time": end}
            tasks.append((unit, full, tickets if quick else 0, mp, part, act))
    else:
        if route == "Vehicle/fixFinish":
            raw = body.get("fix_slot_list")
        elif route == "Squad/quickFix":
            raw, quick = [body.get("fix_slot")], 1
        elif route == "Squad/fixFinish":
            raw, quick = body.get("fix_slot"), 0
        else:
            return None
        if not isinstance(raw, list) or not 1 <= len(raw) <= limit:
            return None
        slots = {_heavy_id(value) for value in raw}
        if len(slots) != len(raw) or not slots <= occupied.keys():
            return None
        for slot in sorted(slots):
            act = occupied[slot]
            if not quick and now < int(act["end_time"]):
                return None
            kind = "vehicle" if "vehicle_id" in act else "squad"
            if kind == "vehicle" and route.startswith("Squad/"):
                return None
            target = act["vehicle_id" if kind == "vehicle" else "squad_with_user_id"]
            unit = _heavy_target(state, kind, target)
            full, tickets, _, _ = _repair_quote(state, kind, unit, cfg)
            tasks.append((unit, full, tickets if quick else 0, 0, 0, act))
    if not _pay_repairs(state, *(sum(t[j] for t in tasks) for j in (2, 3, 4))):
        return None
    if start and not quick:
        serial = max([int(state.get("_heavy_repair_id") or 0)] + [int(r["id"]) for r in queue])
        reply = []
        for *_, act in tasks:
            serial += 1
            reply.append(dict(act, id=str(serial)))
        state["_heavy_repair_id"] = serial
        state["squad_fix_act_info"] = queue + reply
        return reply
    for unit, full, *_ in tasks:
        unit["life"] = str(full)
    if not start:
        state["squad_fix_act_info"] = [a for n, a in occupied.items() if n not in slots]
    return "1"


def quick_fix_all(state, targets):
    from .quests import _config

    config = _config()
    repairs = []
    totals = {"tickets": 0, "mp": 0, "part": 0}
    try:
        for kind, ids in targets.items():
            if not ids:
                continue
            collection = _values(state.get(f"{kind}_with_user_info") or {})
            key = "vehicle_id" if kind == "vehicle" else "id"
            units = {str(unit[key]): unit for unit in collection}
            for uid in ids:
                unit = units[uid]
                full, tickets, mp, part = _repair_quote(state, kind, unit, config)
                if any(str(act.get(kind + "_with_user_id")) == uid for act in state.get("fix_act_info") or []):
                    mp = part = 0  # already paid when queued
                if kind in ("squad", "vehicle"):
                    field = "vehicle_id" if kind == "vehicle" else "squad_with_user_id"
                    if any(str(a.get(field)) == uid for a in state.get("squad_fix_act_info") or []):
                        mp = part = 0
                if tickets:
                    totals["tickets"] += tickets
                    totals["mp"] += mp
                    totals["part"] += part
                    repairs.append((kind, unit, full))
    except (IndexError, KeyError, StopIteration, TypeError, ValueError, ZeroDivisionError):
        return None

    if repairs:
        if not _pay_repairs(state, **totals):
            return None
        for _, unit, full in repairs:
            _add(unit, "life", full - int(unit["life"]))
        repaired = {(kind, str(unit["id"])) for kind, unit, _ in repairs}
        if state.get("squad_fix_act_info"):
            completed = {(kind, str(unit["vehicle_id" if kind == "vehicle" else "id"]))
                         for kind, unit, _ in repairs if kind in ("vehicle", "squad")}
            state["squad_fix_act_info"] = [
                a for a in state["squad_fix_act_info"]
                if ("squad", str(a.get("squad_with_user_id"))) not in completed
                and ("vehicle", str(a.get("vehicle_id"))) not in completed
            ]
        if state.get("fix_act_info"):
            state["fix_act_info"] = [
                act for act in state["fix_act_info"]
                if all((kind, str(act.get(f"{kind}_with_user_id"))) not in repaired
                       for kind in ("gun", "sangvis"))
            ]
    return {"targets": targets, "restored": len(repairs), **totals}


def fix_unbroken(state, body):
    body = body or {}
    for kind in ("gun", "sangvis"):
        for uid in body.get(QUICK_FIX_TARGETS[kind]) or []:
            _heal(state, kind, uid)
    # HomeController reports surviving HOCs by instance ID on return from a map.
    # A destroyed or already queued unit must still use the paid repair path.
    if not state.get("_mission"):
        for sid in body.get("squad_with_user_ids") or []:
            unit = _find(state.get("squad_with_user_info"), sid)
            if not unit or heavy_repair_pending(state, "squad", unit):
                continue
            full = _defined_life(state, "squad", unit)
            if full and 0 < int(unit.get("life") or 0) < full:
                unit["life"] = str(full)
    return {}


# --- equipment and fairy production ------------------------------------------------------

@lru_cache(maxsize=1)
def equips():
    return {int(e["id"]): e for e in stc.table("equip")}


@lru_cache(maxsize=1)
def fairies():
    return {int(f["id"]): f for f in stc.table("fairy")}


@lru_cache(maxsize=1)
def _equip_pool():
    out = {}
    for e in equips().values():
        if EQUIP_OBTAIN in str(e["obtain_ids"]).split(",") and int(e["develop_duration"] or 0):
            out.setdefault(int(e["rank"]), []).append(int(e["id"]))
    return out


@lru_cache(maxsize=1)
def _fairy_pool():
    return [f["id"] for f in fairies().values() if FAIRY_OBTAIN in str(f["obtain_ids"]).split(",")]


def _fairy_recipe_pool(body):
    """The fairies the spent resources can make: every recommended fairy recipe (stc recommended_formula
    develop_type 6, "<category>:<fairy ids>|..." in its preview) the spend covers. 500 each makes the basic 13;
    2000/2000/2000/1000 adds the rest (Reinforcement, Shield, ...)."""
    keys = ("mp", "ammo", "mre", "part")
    spend = [int((body or {}).get(k) or 0) for k in keys]
    have = {int(f) for f in _fairy_pool()}
    pool = set()
    for r in _formulas().values():
        if str(r.get("develop_type")) != "6" or any(s < int(r.get(k) or 0) for s, k in zip(spend, keys)):
            continue
        for group in str(r.get("preview") or "").split("|"):
            _, _, ids = group.partition(":")
            pool.update(int(x) for x in ids.split(",") if x.strip().isdigit() and int(x) in have)
    return sorted(pool) or sorted(have)


@lru_cache(maxsize=1)
def _talents():
    return [int(t["id"]) for t in stc.table("fairy_talent") if int(t["rank"] or 0) in (1, 2)]


def equip_weights(kind):
    return {r: w * rate_up.equip_weight(r, kind) for r, w in EQUIP_RARITY[kind].items() if _equip_pool().get(r)}


def roll_equip(kind, rng=random):
    pool = _equip_pool()
    weights = equip_weights(kind)
    return rng.choice(pool[rng.choices(list(weights), weights=list(weights.values()))[0]])


def new_equip(state, equip_id, rng=random):
    eqs = state.setdefault("equip_with_user_info", {})
    row = {"id": _new_id(eqs), "user_id": str(state["user_info"].get("user_id", "")), "gun_with_user_id": "0",
           "equip_id": str(equip_id), "equip_exp": "0", "equip_level": "0"}
    row.update({k: str(rng.randint(0, 10000)) for k in STAT_KEYS})     # calibration, per 10000
    row.update({"adjust_count": "0", "is_locked": "0", "last_adjust": "0"})
    return _put(state, "equip_with_user_info", row)


def equip_thresholds(definition):
    """CN applies the rarity and exclusive multipliers to cumulative thresholds."""
    from .quests import _config
    rates = dict(x.split(":") for x in _config()["equip_exp_rate"].split(",") if ":" in x)
    scale = Decimal(rates.get(str(int(definition.get("rank") or 3)), "1"))
    scale *= Decimal(str(definition.get("exclusive_rate") or 1))
    return [{"level": int(r["level"]), "exp": math.ceil(int(r["exp"]) * scale)}
            for r in stc.catch("equip_exp_info")]


def equip_level_exp(definition, level):
    return max((r["exp"] for r in equip_thresholds(definition) if r["level"] <= level), default=0)


def max_equip(row):
    """An equipment record at its top enhancement level with full calibration."""
    e = equips().get(int(row["equip_id"]), {})
    cap = int(e.get("max_level") or 0) or 10
    row.update({k: "10000" for k in STAT_KEYS})
    row.update(equip_level=str(cap), equip_exp=str(equip_level_exp(e, cap)))
    return row


def new_fairy(state, fairy_id, talent):
    fs = state.setdefault("fairy_with_user_info", {})
    row = {"id": _new_id(fs), "user_id": str(state["user_info"].get("user_id", "")), "fairy_id": str(fairy_id),
           "team_id": "0", "fairy_lv": "1", "fairy_exp": "0", "quality_lv": "1", "quality_exp": "0",
           "skill_lv": "1", "passive_skill": str(talent), "is_locked": "0", "equip_id": "0",
           "adjust_count": "0", "last_adjust": "0", "passive_skill_collect": str(talent), "skin": "0",
           "mod": "0", "mod_exp": "0", "is_collect": "0"}
    return _put(state, "fairy_with_user_info", row)


def _equip_slots(state, heavy=None):
    """Gear and fairies share the workshop. Ordinary gear uses odd slots, fairies use even slots."""
    busy = {int(a["build_slot"]) for k in ("develop_equip_act_info", "develop_fairy_act_info")
            for a in state.get(k) or []}
    top = int(state["user_info"].get("max_equip_build_slot") or state["user_info"].get("max_build_slot") or 16)
    return [s for s in range(1, top + 1) if s not in busy and (heavy is None or (s % 2 == 0) == heavy)]


def _set_act(state, key, act):
    acts = [a for a in state.get(key) or [] if int(a["build_slot"]) != int(act["build_slot"])]
    acts.append(act)
    state[key] = acts


def equip_develop(state, body, rng=random):
    body = body or {}
    kind = "heavy" if int(body.get("input_level") or 0) > 0 else "standard"
    heavy = kind == "heavy"
    slot = int(body.get("build_slot") or 0)
    if slot not in _equip_slots(state, heavy):
        return None
    if not pay_build(state, body, 1, build_items(None if heavy else EQUIP_CONTRACT_ITEM),
                     (1, 9999) if heavy else (10, 999)):
        return None
    equip_id = roll_equip(kind, rng)
    _set_act(state, "develop_equip_act_info", {"build_slot": slot,
                                               "start_time": tactics.start_time(int(time.time())), "equip_id": equip_id,
                                               "passive_skill": 0, "quality_lv": 0, "is_produce": 0})
    return {"equip_id": str(equip_id)}


def _quick_slot(state, key, body):
    slot = int((body or {}).get("build_slot") or 0)
    for a in state.get(key) or []:
        if int(a["build_slot"]) == slot:
            duration = equips()[int(a["equip_id"])]["develop_duration"]
            if build_ready(a, duration) or not pay_build(state, {}, 1, build_items(quick=True)):
                return None
            a["start_time"] = 0
            return "1"
    return None


def equip_quick_develop(state, body):
    return _quick_slot(state, "develop_equip_act_info", body)


def _get_act(state, key, slot):
    return next((a for a in state.get(key) or [] if int(a["build_slot"]) == slot), None)


def _take_act(state, key, slot):
    acts = state.get(key) or []
    act = _get_act(state, key, slot)
    if act is not None:
        state[key] = [a for a in acts if a is not act]
    return act


def _collect_fairy(state, act):
    from . import quests
    fairy = new_fairy(state, int(act["fairy_id"]), int(act.get("passive_skill") or 0) or _talents()[0])
    if int(act["fairy_id"]) != PROTOTYPE_FAIRY:
        quests.record(state, "special_develop_fairy_notexp")
    return fairy


def equip_finish_develop(state, body, rng=random):
    slot = int((body or {}).get("build_slot") or 0)
    act = _get_act(state, "develop_equip_act_info", slot)
    if act is not None:
        if not build_ready(act, equips()[int(act["equip_id"])]["develop_duration"]):
            return None
        _take_act(state, "develop_equip_act_info", slot)
        return {"equip_with_user": new_equip(state, int(act["equip_id"]), rng)}
    act = _get_act(state, "develop_fairy_act_info", slot)
    if act is None or not build_ready(act, fairies()[int(act["fairy_id"])]["develop_duration"]):
        return None
    _take_act(state, "develop_fairy_act_info", slot)
    return {"equip_with_user": {}, "fairy_with_user": int(_collect_fairy(state, act)["id"])}


def _finished(state, act, duration, quick, price):
    if build_ready(act, duration):
        return 0
    return price if quick and pay_build(state, {}, 1, build_items(quick=price)) else None


def _finish_all_fairies(state, quick):
    out, keep, cost = [], [], 0
    for a in state.get("develop_fairy_act_info") or []:
        paid = _finished(state, a, fairies()[int(a["fairy_id"])]["develop_duration"], quick, heavy_quick_price())
        if paid is None:
            keep.append(a)
            continue
        cost += paid
        f = _collect_fairy(state, a)
        out.append({"build_slot": int(a["build_slot"]), "fairy_id": f["fairy_id"], "fairy_with_user_id": f["id"]})
    state["develop_fairy_act_info"] = keep
    return out, cost


def equip_finish_all(state, body, rng=random):
    quick = bool(int((body or {}).get("is_cost_item3") or 0))
    out, keep, cost = [], [], 0
    for a in state.get("develop_equip_act_info") or []:
        paid = _finished(state, a, equips()[int(a["equip_id"])]["develop_duration"], quick, 1)
        if paid is None:
            keep.append(a)
            continue
        cost += paid
        e = new_equip(state, int(a["equip_id"]), rng)
        out.append({"build_slot": int(a["build_slot"]), "equip_id": e["equip_id"], "equip_with_user": e})
    state["develop_equip_act_info"] = keep
    fairy_out, fairy_cost = _finish_all_fairies(state, quick)
    return {"equip_with_user_add_list": out, "fairy_with_user_add_list": fairy_out,
            "cost_item3_num": cost + fairy_cost}


def fairy_develop(state, body, rng=random):
    """One fairy per slot: the given build_slot, or build_multi free slots. A quick build is finished at once and
    takes no slot (the client makes no build for it; one kept here held its slot unseen, and with all of them held
    nothing could be built). Its reply is a list at the root, one {"fairy_with_user"} per fairy: for a quick build
    RequestStartFairyDevelop reads the root, not equip_ids, and shows each fairy's result screen."""
    body = body or {}
    if int(body.get("input_level") or 1) != 1:
        return None
    count = int(body.get("build_multi", 1))
    quick = bool(int(body.get("build_quick") or 0))
    free = _equip_slots(state, heavy=True)
    chosen = int(body.get("build_slot") or 0)
    if quick:
        slots = [chosen] if count == 1 else range(count)
    else:
        if count == 1 and chosen not in free and chosen:
            return None
        slots = [chosen] if count == 1 and chosen else free[:count]
    speedup = heavy_quick_price() if quick else 0
    if len(slots) != count or not pay_build(state, body, count, build_items(EQUIP_CONTRACT_ITEM, speedup),
                                          (500, 9999), cores=2):
        return None
    out = []
    pool = _fairy_recipe_pool(body)
    # The dedicated workshop already guarantees a fairy. Only favor extra models
    # unlocked by the actual spend, never include an ineligible fairy or change talents.
    extra = set(pool).difference(_fairy_recipe_pool(dict.fromkeys(BUILD_RESOURCES, 500)))
    for slot in slots:
        fairy_id, talent = rate_up.pick(pool, extra, rng, "fairy"), rng.choice(_talents())
        info = {"type": 1, "fairy_id": fairy_id, "passive_skill": talent, "quality_lv": 1}
        if quick:
            rec = _collect_fairy(state, info)
            out.append({"slot": slot, "info": info, "fairy_with_user": {"fairy_with_user_id": int(rec["id"]),
                                                                        "fairy_id": fairy_id, "passive_skill": talent}})
            continue
        _set_act(state, "develop_fairy_act_info", {"build_slot": slot, "start_time": max(1, tactics.start_time(int(time.time()))),
                                                   "fairy_id": fairy_id, "passive_skill": talent,
                                                   "quality_lv": 1, "is_produce": 0})
        out.append({"slot": slot, "info": info})
    return out if quick else {"equip_ids": out}


def settle_quick_fairies(state):
    """Quick fairy builds this server kept as finished builds (start_time 0): the client never had them, and they
    held their slots. Each goes to the fairy list."""
    acts = state.get("develop_fairy_act_info") or []
    for a in [a for a in acts if not int(a.get("start_time") or 0)]:
        _collect_fairy(state, a)
    state["develop_fairy_act_info"] = [a for a in acts if int(a.get("start_time") or 0)]


def fairy_finish_develop(state, body):
    """The reply is the new fairy's id: the client builds it from its own slot record (RequestFairyDevelopFinish)."""
    body = body or {}
    slot = int(body.get("build_slot") or 0)
    act = next((a for a in state.get("develop_fairy_act_info") or [] if int(a["build_slot"]) == slot), None)
    if act is None or _finished(state, act, fairies()[int(act["fairy_id"])]["develop_duration"],
                                bool(int(body.get("if_quick") or 0)), heavy_quick_price()) is None:
        return None
    _take_act(state, "develop_fairy_act_info", slot)
    return {"fairy_with_user": int(_collect_fairy(state, act)["id"])}


def fairy_finish_all(state, body):
    out, cost = _finish_all_fairies(state, bool(int((body or {}).get("if_quick") or 0)))
    return {"fairy_with_user_add_list": out, "cost_item3_num": cost}


# --- enhancement, retiring, skills, gifts ----------------------------------------------------

def _level_for(exp, table, level_key, cap):
    """Highest level whose cumulative exp requirement is met."""
    need = sorted((int(r[level_key]), int(r["exp"])) for r in table)
    return min(cap, sum(1 for _, e in need if exp >= e))


def eat_equip(state, body):
    """Validate the entire recipe before booking either materials or the four resources."""
    from .quests import _config
    if not isinstance(body, dict) or not isinstance(body.get("food", []), list):
        return None
    eqs = state.get("equip_with_user_info") or {}
    try:
        target_id = str(int(body["equip_with_user_id"]))
        parts = int(body.get("cost_item50_num") or 0)
        food = [str(int(i)) for i in body.get("food", [])]
    except (ValueError, TypeError, KeyError):
        return None
    target = _find(eqs, target_id)
    if not target or parts < 0 or target_id in food or len(food) != len(set(food)):
        return None
    materials = [_find(eqs, i) for i in food]
    if any(not f or int(f.get("is_locked") or 0) or int(f.get("gun_with_user_id") or 0) for f in materials):
        return None
    definition = equips().get(int(target["equip_id"]))
    cap = int((definition or {}).get("max_level") or 0)
    if int(target.get("equip_level") or 0) >= cap:
        return None
    gained = equip_food_exp(target, materials, parts)
    if gained <= 0:
        return None
    # CN charges the target's powerup rate on aggregate experience. Each
    # resource is rounded up once, even when the recipe has several feeds.
    costs = {k: math.ceil(Decimal(str(definition["powerup_" + k])) * gained) for k in BUILD_RESOURCES}
    free = tactics.value("free_workshop")
    wallet = state["user_info"]
    stock = next((row for row in _values(state.get("item_with_user_info") or [])
                  if str(row["item_id"]) == EQUIP_PARTS_ITEM), None)
    if not free and (parts > int((stock or {}).get("number") or 0)
                     or any(int(wallet.get(k) or 0) < amount for k, amount in costs.items())):
        return None
    need = equip_thresholds(definition)
    exp = int(target.get("equip_exp") or 0) + gained
    level = _level_for(exp, need, "level", cap)
    if not free:
        for k, amount in costs.items():
            _add(wallet, k, -amount)
        if parts:
            _add(stock, "number", -parts)
        state["equip_with_user_info"] = _remove_keyed(eqs, food)
    target.update(equip_exp=str(exp), equip_level=str(level))
    return {"equip_add_exp": gained, "cost_item50_num": 0 if free else parts,
            "keep_equipment": int(free)}


def equip_food_exp(target, food, parts):
    """Exp the client previews (ResearchEquipmentStrengthenController.CalculateExpFromList, OnClickCapsule):
    equip_intensive_exp per enhancement part; per equipment eaten, basic_equip_exp by its rarity
    (times same_equip_exp_rate for the same equipment) plus equipment_strengthen_ratio of its own exp."""
    from .quests import _config
    cfg = _config()
    basic = {int(a): int(b) for a, b in (x.split(":") for x in str(cfg.get("basic_equip_exp") or "").split(",") if ":" in x)}
    same = int(cfg.get("same_equip_exp_rate") or 1)
    ratio = float(cfg.get("equipment_strengthen_ratio") or 0)
    exp = parts * int(cfg.get("equip_intensive_exp") or 0)
    for f in food:
        e = basic.get(int(equips().get(int(f["equip_id"]), {}).get("rank") or 2), 0)
        exp += e * same if f["equip_id"] == target["equip_id"] else e
        exp += math.ceil(int(f.get("equip_exp") or 0) * ratio)
    return exp


def eat_fairy(state, body):
    if not isinstance(body, dict) or not isinstance(body.get("food"), list) or not 1 <= len(body["food"]) <= 50:
        return None
    fs = state.get("fairy_with_user_info") or {}
    target = _find(fs, body.get("fairy_with_user_id") or 0)
    if target is None:
        return None
    food = [str(i) for i in body["food"]]
    if (str(target["id"]) in food or len(food) != len(set(food))
            or any(not i.isascii() or not i.isdecimal() or len(i) > 20 for i in food)
            or training_material(state, "fairy", food)):
        return None
    materials = [_find(fs, i) for i in food]
    try:
        owner = str(state["user_info"]["user_id"])
        if any(not f or str(f.get("user_id", owner)) != owner or int(f["fairy_id"]) not in fairies()
               for f in [target, *materials]):
            return None
        if any(int(f.get("is_locked") or 0) or int(f.get("team_id") or 0) for f in materials):
            return None
        kind = int(target["fairy_id"])
        need = _quality_need(kind)
        before = int(target.get("quality_exp") or 0)
        if (not need or int(target.get('quality_lv') or 0) >= max(need)
                or not 0 <= before < max(need.values())):
            return None
        from .account import function_skill_reduction
        gained = _upgrade_exp(sum(fairy_food_exp(target, f) for f in materials),
                              function_skill_reduction(state, 114))
        exp = min(max(need.values()), before + gained)
        free = bool(tactics.value("free_workshop"))
        costs = {key: int(fairies()[kind]["powerup_" + key]) * gained for key in BUILD_RESOURCES}
        if gained <= 0 or any(n < 0 or (not free and int(state["user_info"][key]) < n)
                              for key, n in costs.items()):
            return None
        stars = fairy_quality(kind, int(target["fairy_lv"]), exp)
    except (KeyError, TypeError, ValueError):
        return None
    if not free:
        for key, amount in costs.items():
            _add(state["user_info"], key, -amount)
        state["fairy_with_user_info"] = _remove_keyed(fs, food)
    target.update(quality_exp=str(exp), quality_lv=str(stars))
    return {"add_fairy_exp": exp - before, "keep_fairies": int(free),
            "fairy_cost": dict.fromkeys(costs, 0) if free else costs}


def _upgrade_exp(raw, bonus):
    return math.floor(_single(_single(raw) * _single((100 + bonus) / 100)))


def fairy_food_exp(target, food):
    """Read both CN multipliers and the actual material's feed value."""
    from .quests import _config
    same = int(food["fairy_id"]) == int(target["fairy_id"])
    matching = str(food.get("passive_skill")) == str(target.get("passive_skill"))
    m = float(_config()["fairy_quality_exp_M"].split(",")[0 if same else 1])
    n = float(_config()["fairy_quality_exp_N"].split(",")[0 if matching else 1])
    base = int(fairies()[int(food["fairy_id"])]["quality_exp"])
    return math.ceil(_single(_single(base * _single(m)) * _single(n)))


def fairy_quality_levels():
    from .quests import _config
    return {int(a): int(b) for a, b in (pair.split(":") for pair in _config()["fairy_quality_need_level"].split(","))}


def fairy_quality(fairy_id, level, exp):
    """Fairy.SetQuality applies both model-specific experience and level limits."""
    levels = fairy_quality_levels()
    return max(star for star, n in _quality_need(fairy_id).items() if exp >= n and level >= levels[star])


def _quality_need(fairy_id):
    """{rarity level: total exp}, from fairy.quality_need_number "1:0,2:100,..."."""
    raw = str(fairies().get(fairy_id, {}).get("quality_need_number") or "")
    return {int(a): int(b) for a, b in (x.split(":") for x in raw.split(",") if ":" in x)}


def owned_instances(state, kind, ids):
    """Reject ambiguous instances and explicit foreign owners, including in old list saves."""
    if not ids:
        return None
    wanted = {str(i) for i in ids}
    if len(wanted) != len(ids) or any(not i.isascii() or not i.isdecimal() or i.startswith("0") for i in wanted):
        return None
    owner = str(state["user_info"]["user_id"])
    collection = state.get(kind + "_with_user_info") or []
    selected = {}
    for row in _values(collection):
        iid = str(row.get("id"))
        if iid not in wanted:
            continue
        if iid in selected or str(row.get("user_id", owner)) != owner:
            return None
        if isinstance(collection, dict) and collection.get(iid) is not row:
            return None
        selected[iid] = row
    return selected if selected.keys() == wanted else None


def can_retire(state, kind, ids):
    if not isinstance(ids, list):
        return False
    rows = owned_instances(state, kind, ids)
    if not rows or any(str(row.get(key) or 0) != "0" for row in rows.values()
                       for key in ("is_locked", "if_locked", "team_id", "gun_with_user_id")):
        return False
    if kind == "sangvis":
        for team in _values(state.get("sangvis_team_with_user_info") or []):
            if any(str(slot.get("sangvis_with_user_id")) in rows for slot in _values(team.get("info") or []) if slot):
                return False
    if kind == "equip":
        if any(str(g.get("equip" + str(i))) in rows for g in state.get("gun_with_user_info") or [] for i in range(1, 5)):
            return False
        if any(str(f.get("equip_id")) in rows for f in _values(state.get("fairy_with_user_info") or [])):
            return False
    return True


def valid_materials(state, kind, target, ids):
    if not isinstance(ids, list) or str(target) in map(str, ids):
        return False
    if not owned_instances(state, kind, [target]):
        return False
    return not ids or (can_retire(state, kind, ids) and not training_material(state, kind, ids))


def combine_gun(state, body):
    from . import inventory
    target = body.get("gun_with_user_id")
    food = body.get("combine", [])
    if not valid_materials(state, "gun", target, food):
        return None
    units = state["gun_with_user_info"]
    gun = _find(units, target)
    if int(gun.get("number") or 1) >= 5:
        return None
    if food:
        # A neural upgrade changes the model id but not the original doll.
        def base_model(unit):
            mid = int(unit["gun_id"])
            return mid - 20000 if int(unit.get("if_modification") or 0) and mid - 20000 in guns() else mid
        if any(base_model(_find(units, i)) != base_model(gun) for i in food):
            return None
    else:
        rank = int(guns().get(int(gun["gun_id"]), {}).get("rank") or 5)
        if int(state["user_info"].get("core") or 0) < inventory._link_core_cost().get(rank, 15):
            return None
    return inventory.combine_gun(state, body)


def feed_gun(state, body):
    from . import inventory
    target = body.get("gun_with_user_id")
    food = body.get("food", [])
    qty = _gift_number(body.get("item9_num", 0), allow_zero=True)
    if qty is None or not (food or qty) or not valid_materials(state, "gun", target, food):
        return None
    if qty and qty > next((int(i["number"]) for i in state.get("item_with_user_info") or []
                           if str(i.get("item_id")) == "9"), 0):
        return None
    return inventory.eat_gun(state, body)


def retire_equip(state, body):
    raw = body.get("equips") if isinstance(body, dict) else None
    if not can_retire(state, "equip", raw):
        return None
    ids = {str(i) for i in raw}
    eqs = state.get("equip_with_user_info") or {}
    for e in [_find(eqs, i) for i in ids]:
        row = equips().get(int(e["equip_id"]), {}) if e else {}
        for res in ("mp", "ammo", "mre", "part"):
            _add(state["user_info"], res, int(row.get("retire_" + res) or 0))
    state["equip_with_user_info"] = _remove_keyed(eqs, ids)
    return "1"


def retire_sangvis(state, body):
    ids = body.get("sangvises") if isinstance(body, dict) else None
    if not can_retire(state, "sangvis", ids) or training_material(state, "sangvis", ids):
        return None
    # the Coalition cores refunded (SangvisGun basic type data) are added client-side only
    state["sangvis_with_user_info"] = _remove_keyed(state["sangvis_with_user_info"], ids)
    return "1"


def fairy_skill_upgrade(state, body):
    from .inventory import _training_rows, start_skill_training
    body = body or {}
    f = _find(state.get("fairy_with_user_info"), body.get("fairy_with_user_id") or 0)
    if f is None:
        return None
    model = fairies().get(int(f["fairy_id"]), {})
    mod_skill = model.get("skill_id_mod") if int(f.get("mod") or 0) else None
    # The CN fairy table marks mission skills with a single leading '*'.
    # Use the marker even if the two tables contain overlapping group IDs.
    raw = str(mod_skill or model.get("skill_id") or "")
    mission = raw.startswith("*")
    number = raw[1:] if mission else raw
    if not number.isascii() or not number.isdecimal() or len(number) > 18:
        return None
    group = int(number)
    table = "mission_skill_config" if mission else "battle_skill_config"
    if not mission and (group, 1) not in _training_rows(table):
        # Preserve unprefixed mission IDs from older data.
        table = "mission_skill_config"
    if not group or (group, 1) not in _training_rows(table):
        return None
    return start_skill_training(state, body, "fairy", f, 1, "skill_lv", group, table)


@lru_cache(maxsize=1)
def _gifts():
    return {int(g["id"]): g for g in stc.table("gift_item")}


def gain_favor(unit, amount):
    """Use the actual ceiling. Starter records store a smaller historical peak."""
    old = int(unit.get("favor") or 0)
    peak = int(unit.get("max_favor") or 0)
    ceiling = int(unit.get("favor_toplimit") or 0) or max(1000000, peak)
    current = max(old, min(ceiling, old + int(amount)))
    if current > old:
        unit["favor"] = str(current)
        if current > peak:
            unit["max_favor"] = str(current)
    return current - old


def _gift_number(value, allow_zero=False):
    text = str(value)
    if text.isascii() and text.isdecimal() and len(text) <= 18 and str(int(text)) == text:
        if allow_zero or text != "0":
            return int(text)
    return None


def _gift_order(state, body, kind):
    """Validate the gift, recipient and entire quantity before taking a single item."""
    if not isinstance(body, dict):
        return None
    gift = _gifts().get(_gift_number(body.get("item_id")))
    num = _gift_number(body.get("num", 1))
    if not gift or not num:
        return None
    stock = [r for r in state.get("gift_with_user_info") or [] if str(r["item_id"]) == str(gift["id"])]
    if len(stock) != 1 or int(stock[0].get("number") or 0) < num:
        return None
    skin = int(gift.get("skin") or 0)
    recipient = None
    if kind != "npc":
        family = kind if kind in ("sangvis", "fairy") else "gun"
        iid = _gift_number(body.get(family + "_with_user_id", 0), allow_zero=kind == "costume")
        if iid is None:
            return None
        if iid:
            recipient = _find(state.get(family + "_with_user_info") or [], iid)
            if not recipient:
                return None
    if kind in ("costume", "npc"):
        owner = int(_skins().get(skin, {}).get("fit_gun") or 0)
        if not skin or not owner or int(gift.get("fit_gun") or 0) != owner or num != 1:
            return None
        if (kind == "npc") != (owner < 0):
            return None
        if recipient and int(recipient["gun_id"]) not in (owner, owner + 20000):
            return None
        if not isinstance(state.get("skin_with_user_info", {}), dict):
            return None
    elif skin:
        return None
    if kind == "fairy":
        # RequestGiveGiftToFairy shares the gun endpoint. Only EXP reports
        # belong here, never affection gifts or Coalition growth disks.
        if ("gun_with_user_id" in body or "sangvis_with_user_id" in body or "num" not in body
                or int(gift.get("type") or 0) != 3 or int(gift.get("exp") or 0) <= 0):
            return None
        level = int(recipient.get("fairy_lv") or 1)
        have = int(recipient.get("fairy_exp") or 0)
        thresholds = {int(r["id"]): int(r["exp"]) for r in stc.catch("fairy_exp_info")}
        if level not in thresholds or level >= 100 or have < thresholds[level] or 100 not in thresholds:
            return None
        # Permit the final book to cross the cap, never spend whole unused books.
        per_book = int(gift["exp"])
        if have + (num - 1) * per_book >= thresholds[100]:
            return None
        fairy_exp = min(have + num * per_book, thresholds[100])
    if kind == "sangvis" and int(gift.get("exp") or 0) > 0:
        from .missions import _sangvis_levels
        levels = _sangvis_levels()
        if not levels:
            return None
        if (int(recipient.get("sangvis_level") or 1) >= max(levels)
                or int(recipient.get("sangvis_exp") or 0) >= levels[max(levels)]) and not int(gift.get("favor") or 0):
            return None
    stock[0]["number"] = str(int(stock[0]["number"]) - num)
    if kind == "fairy":
        from .missions import _sync_fairy_level
        recipient["fairy_exp"] = str(fairy_exp)
        _sync_fairy_level(recipient)
    return recipient, gift, num


def gift_to_gun(state, body):
    if isinstance(body, dict) and "fairy_with_user_id" in body:
        order = _gift_order(state, body, "fairy")
        if order is None:
            return None
        fairy, _, _ = order
        return {"fairy_with_user_id": str(fairy["id"]), "fairy_exp": fairy["fairy_exp"]}
    order = _gift_order(state, body, "gun")
    if order is None:
        return None
    g, gift, num = order
    gain_favor(g, int(gift["favor"] or 0) * num)
    if int(gift.get("exp") or 0):
        from .missions import add_gun_exp
        add_gun_exp(g, int(gift["exp"]) * num)
    # the client takes the new affection from all_favorup_gun (DormController.SettleDormFavor)
    return {"gun_with_user_id": str(g["id"]), "gun_exp": str(g.get("gun_exp") or 0), "skin_add_favor": 0,
            "all_favorup_gun": [{"gun_with_user_id": int(g["id"]), "favor_afteradd": int(g["favor"])}]}


BLACK_CARD_EXCHANGE = "43"


def skin_to_gun(state, body):
    """Dorm/skinToGun {"item_id", "gun_with_user_id", "num"} -> {"skin_add_favor", "dorm_with_user_id",
    "furniture_id"} (RequestSendGift). A costume gift (gift_item with a skin) unlocks the skin (a skin
    already owned adds one item 43 instead, as the client does), adds the gift's affection and
    gives its poster furniture (gift_item.poster) as a new piece in storage. The client adds the
    skin and the affection itself and needs a real furniture id. gun_with_user_id 0 (the costume's
    doll is not owned) unlocks the skin and gives the poster with no affection."""
    order = _gift_order(state, body, "costume")
    if order is None:
        return None
    g, gift, num = order
    from . import account, squads
    g = g or {}
    skins = state.setdefault("skin_with_user_info", {})
    sid = str(gift["skin"])
    if sid in skins:
        squads._item(state, BLACK_CARD_EXCHANGE)["number"] = str(int(squads._item(state, BLACK_CARD_EXCHANGE)["number"]) + 1)
    else:
        skins[sid] = {"user_id": str(state["user_info"].get("user_id", "")), "skin_id": sid, "is_read": "0"}
    before = int(g.get("favor") or 0)
    if g:
        gain_favor(g, gift["favor"] or 0)
    pieces = account.furniture(state)
    piece = {"id": str(max((int(f["id"]) for f in pieces), default=0) + 1), "dorm": "0",
             "furniture_id": str(int(gift.get("poster") or 0)), "x": "0", "y": "0"}
    if int(piece["furniture_id"]):
        pieces.append(piece)
    return {"skin_add_favor": int(g.get("favor") or 0) - before, "dorm_with_user_id": int(piece["id"]),
            "furniture_id": int(piece["furniture_id"])}


def skin_to_npc(state, body):
    """Dorm/skinToNpc {"item_id"} -> {"adjutant_skin_item": [], "item_info": {...}} (RequestSendGiftToNpc).
    An NPC costume gift (gift_item whose skin fits an NPC: fit_gun -1 Kalina, -5 Persica) unlocks the
    skin; the client adds the skin itself. A skin already owned pays game_config npc_skin_repeat
    ("4001-1000;4002-1000;..."), which the client shows from item_info {"<item>": n} (sent only then).
    APPROXIMATION: every npc_skin_repeat entry is paid; no adjutant skin items are given."""
    from . import quests, squads
    order = _gift_order(state, body, "npc")
    if order is None:
        return None
    _, gift, num = order
    skin = int(gift["skin"])
    skins = state.setdefault("skin_with_user_info", {})
    info = {}
    if str(skin) in skins:
        for part in str(quests._config().get("npc_skin_repeat") or "").split(";"):
            iid, _, n = part.partition("-")
            if iid.strip().isdigit() and n.strip().isdigit():
                row = squads._item(state, iid.strip())
                row["number"] = str(int(row["number"]) + int(n))
                info[iid.strip()] = int(n)
    else:
        skins[str(skin)] = {"user_id": str(state["user_info"].get("user_id", "")), "skin_id": str(skin), "is_read": "0"}
    reply = {"adjutant_skin_item": []}
    if info:
        reply["item_info"] = info       # its presence makes the client show the repeat reward box
    return reply


@lru_cache(maxsize=1)
def _skins():
    return {int(r["id"]): r for r in stc.table("skin")}


def gift_to_sangvis(state, body):
    """Dorm/giftToSangvis {"item_id", "sangvis_with_user_id", "num"} -> {"add_favor", "sangvis_exp"}
    (RequestSangvisGiveGift)."""
    order = _gift_order(state, body, "sangvis")
    if order is None:
        return None
    s, gift, num = order
    before = int(s.get("favor") or 0)
    gain_favor(s, int(gift["favor"] or 0) * num)
    gain = int(gift.get("exp") or 0) * num
    if gain:
        from .missions import _sangvis_levels
        levels = _sangvis_levels()
        have = int(s.get("sangvis_exp") or 0)
        total = max(have, min(have + gain, levels[max(levels)]))
        old_level = int(s.get("sangvis_level") or 1)
        new_level = max((lv for lv, threshold in levels.items() if threshold <= total), default=old_level)
        s["sangvis_exp"] = str(total)
        if new_level > old_level:
            previous = coalition_hp(s)
            s["sangvis_level"] = str(new_level)
            sync_coalition_hp(state, s, previous)
    return {"add_favor": int(s["favor"]) - before, "sangvis_exp": int(s["sangvis_exp"])}


FAVOR_CLICK = 1000      # APPROXIMATION: 0.1 affection per dorm heart (the live value is server-side)


def dorm_favor(kind):
    """Dorm/receive_favor {"dorm_id", "gun_with_user_id"} / Dorm/receiveSangvisFavor
    {"dorm_id", "sangvis_with_user_id"} -> {"favor_click"} (RequestGunDormPet / RequestSangvisDormPet):
    collecting a unit's heart in the dorm."""
    def collect(state, body):
        unit = _find(state.get(f"{kind}_with_user_info"), (body or {}).get(f"{kind}_with_user_id") or 0)
        if unit is None:
            return None
        return {"favor_click": gain_favor(unit, FAVOR_CLICK)}
    return collect


def equip_develop_multi(state, body, rng=random):
    """Equip/developMulti {"mp", "ammo", "mre", "part", "input_level", "build_quick", "build_multi",
    "build_heavy"} (RequestBatchDevelopEquipment). Like Gun/developMultiGun: build_quick=1 ->
    [{"equip_with_user": {...}}, ...] added at once; otherwise {"equip_ids": [{"slot", "info":
    {"equip_id", "fairy_id": 0, "type": 0, "passive_skill": 0, "quality_lv": 0}}]} with one timed
    build per free slot (info.equip_id and info.fairy_id are both read unguarded)."""
    body = body or {}
    kind = "heavy" if int(body.get("input_level") or 0) > 0 or int(body.get("build_heavy") or 0) else "standard"
    count = int(body.get("build_multi", 1))
    quick = bool(int(body.get("build_quick") or 0))
    heavy = kind == "heavy"
    slots = range(count) if quick else _equip_slots(state, heavy)[:count]
    if len(slots) != count or not pay_build(state, body, count, build_items(None if heavy else EQUIP_CONTRACT_ITEM, quick),
                                          (1, 9999) if heavy else (10, 999)):
        return None
    if quick:
        out = []
        for _ in slots:
            out.append({"equip_with_user": new_equip(state, roll_equip(kind, rng), rng)})
        return out
    out = []
    for slot in slots:
        eid = roll_equip(kind, rng)
        _set_act(state, "develop_equip_act_info", {"build_slot": slot, "start_time": tactics.start_time(int(time.time())), "equip_id": eid,
                                                   "passive_skill": 0, "quality_lv": 0, "is_produce": 0})
        out.append({"slot": slot, "info": {"equip_id": eid, "fairy_id": 0, "type": 0, "passive_skill": 0, "quality_lv": 0}})
    return {"equip_ids": out}


def core_recover_gun(state, body):
    """Gun/coreRecoverGun {"gun_id"} -> {"gun_with_user_id"} (RequestRecoverGun): get back a doll from
    the index for cores (game_config gun_recover_core, by rank)."""
    from . import factory
    from .inventory import _link_core_cost
    gid = _gift_number((body or {}).get("gun_id"))
    if gid not in guns():
        return None
    cost = _link_core_cost().get(int(guns()[gid].get("rank") or 5), 15)
    if int(state["user_info"].get("core") or 0) < cost:
        return None
    _add(state["user_info"], "core", -cost)
    rec = factory.new_gun_record(state, gid, state["user_info"].get("user_id", ""))
    return {"gun_with_user_id": rec["id"]}


def core_recover_equip(state, body, rng=random):
    """Equip/coreRecoverEquip {"equip_id"} -> {"id"} (RequestRecoverEquip): the client pays the cost
    (game_config equip_recover_supplies) itself."""
    eid = _gift_number((body or {}).get("equip_id"))
    if eid not in equips():
        return None
    return {"id": new_equip(state, eid, rng)["id"]}


# A random box (present type 2, the Frontline Protocol Extra Prize) draws one of its drop_package's prizes. The
# table gives no rates; a prize holding a RARE_DRAWS item weighs that much, the others DRAW_WEIGHT (7 Oath
# Certificate about 1 in 110, 605 Aid Commission about 1 in 28).
# APPROXIMATION: the weights (player report: the Oath extremely rare, the Aid Commission rare).
DRAW_WEIGHT = 15
RARE_DRAWS = {7: 1, 605: 4}


def _draw_weight(prize_id):
    from . import quests
    items = [int(p.split("-")[0]) for p in str(quests.prizes().get(prize_id, {}).get("item_ids") or "").split(",")
             if p.split("-")[0].strip().isdigit()]
    return min([RARE_DRAWS[i] for i in items if i in RARE_DRAWS], default=DRAW_WEIGHT)


@lru_cache(maxsize=1)
def _presents():
    return {int(r["item_id"]): r for r in stc.table("present")}


@lru_cache(maxsize=1)
def daily_boxes():
    """The three reusable selectors in the local exploration ladder."""
    from . import quests
    result = {}
    for row in stc.table("daily_pass"):
        for need, prize in zip(row["pt"].split(","), row["gift2"].split(","), strict=True):
            if need not in ("2000", "4000", "6000"):
                continue
            item = int(quests.prizes()[int(prize)]["item_ids"].partition("-")[0])
            box = _presents()[item]
            offered = quests.prizes()[int(box["prize_id"])]["equip_ids"]
            result[item] = frozenset(offered.split(","))
    return result


def _select_daily(state, body, have, allowed):
    from . import quests
    # Each selector buys one item. Reject other fields, negative, mixed and
    # out-of-table picks before either inventory is changed.
    raw = body.get("open_num", 1)
    if not str(raw).isascii() or not str(raw).isdecimal() or len(str(raw)) > 6:
        return None
    count = int(raw)
    capacity = int(state["user_info"].get("maxequip") or 0)
    if capacity and len(state.get("equip_with_user_info") or {}) + count > capacity:
        return None
    if count < 1 or count > int(have["number"]):
        return None
    if set(body) - {"gift_box_id", "open_num", "select_list", "equip_ids"}:
        return None
    if "select_list" in body:
        chosen = body["select_list"]
        if "equip_ids" in body or not isinstance(chosen, dict) or set(chosen) != {"equip_ids"}:
            return None
        picks = chosen["equip_ids"]
    else:
        picks = body.get("equip_ids")
    if not isinstance(picks, dict):
        eid, sep, n = str(picks).partition("-")
        picks = {eid: n if sep else 1}
    parts, total = [], 0
    for eid, amount in picks.items():
        if (str(eid) not in allowed or int(eid) not in equips() or not str(amount).isascii()
                or not str(amount).isdecimal() or len(str(amount)) > 6 or int(amount) < 1):
            return None
        total += int(amount)
        parts.append(f"{eid}-{int(amount)}")
    if total != count:
        return None
    result = quests.grant(state, {"equip_ids": ",".join(parts)})
    result["daily_inventory"] = 1
    collected = str(state["user_info"].get("equip_collect") or "").split(",")
    for entry in result["equips"]:
        if entry["equip_id"] not in collected:
            collected.append(entry["equip_id"])
    state["user_info"]["equip_collect"] = ",".join(filter(None, collected))
    have["number"] = str(int(have["number"]) - count)
    return result


def open_gift_box(state, body, rng=random):
    """Giftbox/open {"gift_box_id", "open_num", "select_list"} -> package (RequestOpenPresentBox builds its reward
    popup from the reply itself, Package$$.ctor(jsonData); "presentBox" is only the source name it passes to
    GetPackage. Nested under a "presentBox" key, the popup had nothing in it and closed at once).
    present.type 1/4: pick from the prize's lists; select_list holds the picks as {field: {id: count}}
    (or {field: id} for gun_id and the like). Type 2: one random drop_content of drop_package_id per box
    (_draw_weight). Type 3: the whole prize per box. Older clients put a pick at the top level."""
    from . import quests
    body = body or {}
    box = _presents().get(int(body.get("gift_box_id") or 0))
    if box is None:
        return None
    have = next((i for i in state.get("item_with_user_info", []) if str(i["item_id"]) == str(box["item_id"])), None)
    if have is None:
        return None
    allowed = daily_boxes().get(int(box["item_id"]))
    if allowed is not None:
        return _select_daily(state, body, have, allowed)
    num = _gift_number(body.get("open_num", 1))
    if not num or int(have["number"]) < num:
        return None
    fields = quests.LISTS + ("gun_id",)
    if int(box.get("drop_package_id") or 0) and not int(box.get("prize_id") or 0):
        options = [int(x) for x in str(_drop_packages().get(int(box["drop_package_id"])) or "").split(",") if x.strip()]
        options = [_drop_contents()[o] for o in options if o in _drop_contents()]
        if not options:
            return None
        weights = [_draw_weight(o) for o in options]
        rows = [quests.prizes().get(rng.choices(options, weights=weights)[0], {}) for _ in range(num)]
        package = _box_grant(state, [quests._reward(r) for r in rows], rng)
        if not package:
            return None
        have["number"] = str(int(have["number"]) - num)
        return package
    one = quests._reward(quests.prizes().get(int(box["prize_id"] or 0), {}))
    if int(box.get("type") or 0) in (1, 4):
        chosen = _box_choice(box, body, one, num, fields)
        if not chosen:
            return None
        entries = [chosen]
    else:
        entries = [one] * num
    package = _box_grant(state, entries, rng)
    if not package:
        return None
    have["number"] = str(int(have["number"]) - num)
    return package


def _box_choice(box, body, offer, count, fields):
    """Expand only prize-table options, including legacy top-level selections."""
    top = {k: body[k] for k in fields if k in body}
    selected = body.get("select_list", top)
    if not isinstance(selected, dict) or not selected or (top and "select_list" in body):
        return None
    remaining = count * (int(box.get("multi_num") or 0) or 1)
    result = {}
    for field, value in selected.items():
        if field not in fields or field not in offer:
            return None
        allowed = {}
        for token in str(offer[field]).replace(";", ",").split(","):
            key, _, amount = token.strip().partition("-")
            allowed[key] = int(amount or 1)
        if isinstance(value, dict):
            parts = value.items()
        elif type(value) in (str, int):
            parts = []
            for token in str(value).replace(";", ",").split(","):
                key, sep, amount = token.strip().partition("-")
                parts.append((key, amount if sep else 1))
        else:
            return None
        chosen = []
        for key, raw in parts:
            key = str(key)
            n = _gift_number(raw)
            if key not in allowed or not n or not _gift_number(key):
                return None
            unit = allowed[key]
            # Some old clients send the bundle quantity rather than a count.
            if unit > 1 and n == unit and remaining < unit:
                n = 1
            remaining -= n
            if remaining < 0:
                return None
            if field == "vehicle_component":
                chosen.extend([key] * n)
            else:
                chosen.append(f"{key}-{n * unit}")
        if not chosen:
            return None
        result[field] = (";" if field == "vehicle_component" else ",").join(chosen)
    return result if remaining == 0 else None


def _box_component(state, token, rng):
    """Resolve the component table's attribute weights and fixed event rolls."""
    from . import upgrades
    code, _, preset = token.partition("-")
    model = upgrades._component_models().get(int(code))
    if not model:
        return False
    weights = next(r for r in stc.table("vehicle_component_roll") if r["id"] == model["att_roll"])
    values = next(r for r in stc.table("vehicle_component_att_value") if r["id"] == model["rank"])
    stats = [k for k in values if k not in ("name", "id") and not k.endswith("_lv")]
    rolls = []
    if preset:
        level, _, fixed = preset.partition("-")
        if level != "0":
            return False
        for name in fixed.split(","):
            if name.isdecimal():
                rolls.append("skill:" + name)
            elif name in stats:
                rolls.append(f"{name}:{values[name]}")
            else:
                return False
    else:
        pool = {k: weights[k] for k in stats if weights[k] > 0}
        for group in ("skill_group1", "skill_group2", "skill_group3"):
            if weights[group + "_weight"] > 0:
                pool[group] = weights[group + "_weight"]
        for _ in range(weights["attr_num"]):
            field = rng.choices(list(pool), weights=list(pool.values()))[0]
            del pool[field]
            if field in stats:
                rolls.append(f"{field}:{values[field]}")
            else:
                choices = [pair.split(",") for pair in weights[field].split(";") if pair]
                skill = rng.choices([k for k, _ in choices], weights=[int(w) for _, w in choices])[0]
                rolls.append("skill:" + skill)
    if len(rolls) != len(model["unlock_lv"].split(",")):
        return False
    rows = state.setdefault("vehicle_component_with_user_info", {})
    iid = str(1 + max((int(row["id"]) for row in _values(rows)), default=0))
    rec = dict.fromkeys(stats, "0")
    rec.update(id=iid, user_id=str(state["user_info"]["user_id"]), component_id=code,
               level="0", exp="0", skin="0", is_locked="0", unlocked_att="", skill="")
    for i in range(5):
        rec[f"roll_{i+1}"] = rolls[i] if i < len(rolls) else ""
    if isinstance(rows, dict):
        rows[iid] = rec
    else:
        rows.append(rec)
    collected = state.setdefault("vehicle_component_collect_info", [])
    if code not in collected:
        collected.append(code)
    return True


def _box_grant(state, entries, rng):
    from . import quests, mods
    # These two inventory families are not created by the generic mail grant.
    for entry in entries:
        for part in str(entry.get("sangvis") or "").split(","):
            if not part:
                continue
            model, _, amount = part.partition("-")
            if int(model) not in mods._sangvis():
                return None
            for _ in range(int(amount or 1)):
                mods.new_sangvis_record(state, int(model), state["user_info"]["user_id"])
        for token in str(entry.get("vehicle_component") or "").split(";"):
            if token and not _box_component(state, token, rng):
                return None
    package = quests._merge(entries)
    if "vehicle_component" in package:
        package["vehicle_component"] = ";".join(t["vehicle_component"] for t in entries if t.get("vehicle_component"))
    if not package:
        return None
    return quests.quiet_records(state, quests.grant(state, package))


@lru_cache(maxsize=1)
def _drop_packages():
    return {int(r["id"]): r["content_ids"] for r in stc.table("drop_package")}


@lru_cache(maxsize=1)
def _drop_contents():
    return {int(r["id"]): int(r["prize_id"]) for r in stc.table("drop_content")}


# --- equipment "produce" builds (targeted, from a recommended formula)
#   Equip/produceDevelop / spProduceDevelop {"build_slots": [..], "recommended_formula_id", "if_quick"}
#     -> [{"slot", "equip_id"}] (timed, into develop_equip_act_info with is_produce 1) or
#        [{"equip_with_user": {...}}] (quick)                    RequestEquipProduceDevelop
#     The equipment is drawn from the formula's produce_preview "equip_id:weight,..." (stc
#     recommended_formula), falling back to the ids in its preview.
#   Equip/produceRecover / spProduceRecover -> {"equip_type_(sp)produce_num",
#     "equip_type_(sp)produce_recover_time"} (RequestEquipProduceRecover): the free targeted productions left
#     this week and when they refill to game_config equip_type_produce_limit (20) / equip_type_spproduce_limit,
#     Monday 00:00 server time (live: 1792396800). Kept in user_record, which the account brings from live;
#     each build uses one (the client counts them down itself: UserRecord.equipTypeProduceFreeNum).

@lru_cache(maxsize=1)
def _formulas():
    return {int(r["id"]): r for r in stc.table("recommended_formula")}


def _produce_pool(formula):
    pool = {}
    for part in str(formula.get("produce_preview") or "").split(","):
        if ":" in part:
            k, w = part.split(":")[:2]
            pool[int(k)] = int(w or 1)
    if not pool:
        for group in str(formula.get("preview") or "").split("|"):
            for x in group.split(":")[-1].split(","):
                if x.split("-")[0].strip().isdigit():
                    pool[int(x.split("-")[0])] = 1
    return {k: w * rate_up.equip_weight(equips()[k]["rank"], "heavy" if int(formula["develop_type"]) == 4 else "standard") for k, w in pool.items() if k in equips()}


PRODUCE_KEYS = {False: ("equip_type_produce_num", "equip_type_produce_recover_time", "equip_type_produce_limit", 20),
                True: ("equip_type_spproduce_num", "equip_type_spproduce_recover_time", "equip_type_spproduce_limit", 10)}


def produce_counts(state, sp=False, now=None):
    """(free builds left, refill time), refilled when the week has turned."""
    from .account import _next_reset
    now = int(now or time.time())
    num_key, time_key, limit_key, default = PRODUCE_KEYS[sp]
    rec = state.setdefault("user_record", {})
    if now >= int(rec.get(time_key) or 0):
        rec[num_key] = str(_config_value(limit_key, default))
        rec[time_key] = str(_next_reset(2, now))
    return int(rec.get(num_key) or 0), int(rec[time_key])


def _use_produce(state, sp, n):
    num_key = PRODUCE_KEYS[sp][0]
    left, _ = produce_counts(state, sp)
    state["user_record"][num_key] = str(max(0, left - n))


def sp_produce_develop(state, body, rng=random):
    return produce_develop(state, body, rng, sp=True)


def produce_develop(state, body, rng=random, sp=False):
    body = body or {}
    formula = _formulas().get(int(body.get("recommended_formula_id") or 0))
    if (not formula or not int(formula["is_produce"])
            or int(formula["develop_type"]) != (4 if sp else 3)):
        return None
    pool = _produce_pool(formula)
    if not pool:
        return None
    quick = bool(int(body.get("if_quick") or 0))
    slots = [int(x) for x in body.get("build_slots") or []]
    if not slots or len(slots) != len(set(slots)):
        return None
    allowed = _equip_slots(state, heavy=False if not sp else None)
    if (not sp or not quick) and any(slot not in allowed for slot in slots):
        return None
    remaining, _ = produce_counts(state, sp)
    resources = {key: formula[f"produce_{key}"] for key in BUILD_RESOURCES} if not sp else {}
    limit = (10, 999) if not sp else None
    items = build_items(EQUIP_CONTRACT_ITEM if not sp else None, quick)
    if len(slots) > remaining or not pay_build(state, resources, len(slots), items, limit):
        return None
    out = []
    for slot in slots:
        eid = rng.choices(list(pool), weights=list(pool.values()))[0]
        if quick:
            out.append({"equip_with_user": new_equip(state, eid, rng)})
        else:
            _set_act(state, "develop_equip_act_info", {"build_slot": slot, "start_time": tactics.start_time(int(time.time())), "equip_id": eid,
                                                       "passive_skill": 0, "quality_lv": 0, "is_produce": 1})
            out.append({"slot": slot, "equip_id": eid})
    _use_produce(state, sp, len(out))
    return out


def _config_value(name, default):
    row = next((r for r in stc.catch("game_config_info") if r["parameter_name"] == name), None)
    return int(row["parameter_value"]) if row else default


def produce_recover(state, body, now=None):
    left, at = produce_counts(state, False, now)
    return {"equip_type_produce_num": left, "equip_type_produce_recover_time": at}


def sp_produce_recover(state, body, now=None):
    left, at = produce_counts(state, True, now)
    return {"equip_type_spproduce_num": left, "equip_type_spproduce_recover_time": at}
