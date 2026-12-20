"""Coalition recruitment ("capture"): box draws from the Sangvis gasha pools.

Each gasha (stc sangvis_gasha) has a pool, gasha_reward_ids "reward:count,..."; a draw takes
rewards out of the pool weighted by what is left, and every reward is a Coalition unit
(stc sangvis_gasha_reward.sangvis_id). The pools left are kept in the save's "_sangvis_gasha"
{gasha_id: row}, in the row format the client reads (SanvisCaptureGasha$$SetDynamicData):
  {"id", "user_id", "gasha_id", "draw_type_count", "gasha_content", "gasha_area", "gasha_reward",
   "can_reset", "last_refresh_time", "start_time", "end_time"}

Reply formats (from the client's handlers):
  Sangvis/gasha       {"event_info": [], "item_info": [{"item_id", "item_num", "last_recover_time"}],
                      "sangvis_gasha_list": [row]}   (was a canned recording)
  Sangvis/gashaDraw   {"gasha_id", "draw_type", "draw_param", "if_event"} -> every key guarded:
                      {"gasha_id", "sangvis_gasha_info": row, "sangvis_info": [new unit records],
                      "prize_info": [reward ids]}   RequestSangvisGashaDraw
  Sangvis/gashaRecover {"common_only"} -> {"item_info": [...], "event_info": [], "daily_free",
                      "author_free"}                RequestRecoverGasha
  Sangvis/gashaRefresh {"gasha_id", "refresh_type": 0} -> the row: new targets on show
  Sangvis/gashaReset {"gasha_id"} -> the refilled row, including all counts and the new targets
gasha_area is the three targets on show, "reward,reward,reward" (repeats allowed), picked by what is left in the
pool. The player may pick them again (gashaRefresh, "Search Again") once refresh_rate seconds (72 hours) have passed
since last_refresh_time; SangvisCaptureController$$Count counts down from last_refresh_time + refresh_rate and
enables the button. A capture only replaces its slot and leaves the timer alone. gasha_reward includes targets seen or obtained so far, "reward:sangvis_id".
The client parses each area entry as a number, so an empty area never finishes loading the capture screen.
A capture (recorded live): draw_type 1 spends an electronic impulse (daily_price, item 604) on the target in slot
draw_param (from 0); draw_type 2 spends an Aid Commission (author_price, item 605) per draw_param. Each paid attempt first rolls once for the
remaining boss, regardless of the three displayed targets. Aid otherwise catches a regular unit if available.
The permanent pool has one introductory four-draw trial with if_event=1 and no ticket debit.
A catch takes the reward out of the pool and gives the unit; the impulse chance for regular units is by stars (reward_type 5 1-star, 3 2-star, 1 and 2 3-star; type 2 picks the unit
from sangvis_id by single_num_weight): CATCH_CHANCE. 1- and 2-star units get a size (sangvis_shape_n 1-5, XS-XL)
by SIZE_WEIGHTS; 3-star ones have none (0). A miss leaves the pool and pays one of the Coalition material prizes in
prize_info (a recorded 2-star miss paid prize 4153, item 515 x100).
Impulses come back one per establish 901's parameter_1 seconds ("seconds:1"), up to its parameter_2.
APPROXIMATION: the chances, sizes and the miss prize's kind (FAIL_PRIZES, the amount by the target's stars) come
from player reports and one recorded miss.
Only single-boss boxes are scheduled. Original dated and anniversary windows never append extra boxes.
"""
import datetime
import random
import time
from functools import lru_cache

from . import mods, quests, squads, stc
from .factory import _use_item


@lru_cache(maxsize=1)
def gashas():
    return {int(r["id"]): r for r in stc.table("sangvis_gasha")}


@lru_cache(maxsize=1)
def rewards():
    return {int(r["id"]): r for r in stc.table("sangvis_gasha_reward")}


CATCH_CHANCE = {1: 1.0, 2: 0.5, 3: 0.25}
STARS = {5: 1, 3: 2, 1: 3, 2: 3}                  # sangvis_gasha_reward.reward_type -> stars
SIZE_WEIGHTS = {1: 2, 2: 17, 3: 60, 4: 16, 5: 5}  # XS, S, M, L, XL
# a miss pays one kind (combat reports, 514, 516, 515), the amount by the target's stars (80 / 100 / 120)
FAIL_PRIZES = ((4143, 4144, 4145), (4146, 4147, 4148), (4149, 4150, 4151), (4152, 4153, 4154))
IMPULSE, AID = "604", "605"
TRAINING_POOL, AID_TRIAL_DRAWS = 0, 4
AID_TRIAL_USED = "_sangvis_aid_trial_used"
IMPULSE_ROOM = "901"
LIVE_UNIT = {"sangvis_resolution": "0", "sangvis_resolution_level": "0", "skill1": "0", "skill2": "0",
             "skill_advance": "0", "favor": "500000", "max_favor": "500000"}


def _ts(text):
    try:
        return int(time.mktime(datetime.datetime.strptime(str(text), "%Y-%m-%d %H:%M:%S").timetuple()))
    except ValueError:
        return 0


def _pool(text):
    out = {}
    for part in str(text or "").split(","):
        if ":" in part:
            k, n = part.split(":")[:2]
            out[int(k)] = int(n)
    return out


def _fmt(pool):
    return ",".join(f"{k}:{n}" for k, n in pool.items())


def _row(state, gid, now=None, rng=random, *, window):
    now = int(now or time.time())
    rows = state.setdefault("_sangvis_gasha", {})
    g = gashas()[gid]
    row = rows.get(str(gid))
    if gid:
        # Preserve progress across pauses and extensions, including on first read of legacy saves.
        # Each new appearance after a full rotation gets its original 100 targets.
        epochs = state.setdefault("_sangvis_box_epochs", {})
        serial = window["serial"]
        if str(gid) in epochs and epochs[str(gid)] != serial:
            row = None
        epochs[str(gid)] = serial
    if row is None:
        row = rows[str(gid)] = {
            "id": str(gid + 1), "user_id": str(state["user_info"].get("user_id", "")), "gasha_id": str(gid),
            "draw_type_count": "0,0", "gasha_content": g["gasha_reward_ids"], "gasha_area": "", "gasha_reward": "",
            "can_reset": "0", "last_refresh_time": str(now), "start_time": _ts(g["start_time"]),
            "end_time": _ts(g["end_time"])}
    # Rows from the first fixed-rate build can have a spent boss that never
    # occupied a display slot. Restore only the mapping for this exact box.
    if gid and gid in rotation_pools():
        left = _pool(row["gasha_content"])
        for key, initial in _pool(g["gasha_reward_ids"]).items():
            if initial == 1 and left.get(key) == 0 and _stars(rewards()[key]) == 3:
                _seen(row, (key,))
    _sync_targets(row, rng)
    if gid:
        row["start_time"], row["end_time"] = window["start"], window["end"] - 1
    else:
        row["start_time"], row["end_time"] = _ts(g["start_time"]), 2147483647
    return row


def _area(row):
    return [int(a) for a in str(row.get("gasha_area") or "").split(",") if a.strip().lstrip("-").isdigit()]


def _show(row, rng=random):
    """Pick the three targets on show from what is left in the pool, and add them to the ones seen."""
    left = {k: n for k, n in _pool(row["gasha_content"]).items() if n > 0}
    if not left:
        # The native UI needs three display slots even after the last capture.
        # Keep the last targets for the exhausted view until a real reset.
        row["can_reset"] = "1"
        if not _area(row):
            first = next(iter(_pool(gashas()[int(row["gasha_id"])]["gasha_reward_ids"])))
            row["gasha_area"] = ",".join([str(first)] * 3)
        return
    area = rng.choices(list(left), weights=list(left.values()), k=3)
    row["gasha_area"] = ",".join(str(a) for a in area)
    _seen(row, area)


def _seen(row, ids):
    seen = {}
    for part in str(row.get("gasha_reward") or "").split(","):
        k, _, v = part.partition(":")
        if k.strip().isdigit():
            seen[int(k)] = v
    for r in ids:
        seen.setdefault(int(r), str(rewards().get(int(r), {}).get("sangvis_id", 0)))
    row["gasha_reward"] = ",".join(f"{k}:{v}" for k, v in seen.items())


def _impulse_rule(state):
    """(seconds per impulse, most held) from the impulse facility's level."""
    row = squads._establish(state, IMPULSE_ROOM)
    every = str(row.get("parameter_1") or "60480:1").partition(":")[0]
    return max(1, int(every or 60480)), int(row.get("parameter_2") or 9)


def recover_impulses(state, now=None):
    now = int(now or time.time())
    every, cap = _impulse_rule(state)
    item = squads._item(state, IMPULSE)
    have, last = int(item["number"]), int(item.get("last_recover_time") or 0)
    if have >= cap or not last:
        item["last_recover_time"] = str(now)
        return
    n = (now - last) // every
    if n > 0:
        add = min(n, cap - have)
        item["number"] = str(have + add)
        item["last_recover_time"] = str(now if have + add >= cap else last + n * every)


def _spend(state, item_id, n, now):
    """Spend a ticket; an impulse spent from full starts its recovery clock now."""
    item = squads._item(state, item_id)
    if int(item["number"]) < n:
        return False
    if item_id == IMPULSE and int(item["number"]) >= _impulse_rule(state)[1]:
        item["last_recover_time"] = str(now)
    _use_item(state, item_id, n)
    return True


def _leaders(reward):
    return [int(x) for x in str(reward.get("sangvis_id") or "").split(",") if x.strip().isdigit()]


def _unit_id(reward, rng):
    ids = _leaders(reward)
    weights = {}
    for part in str(reward.get("single_num_weight") or "").split(","):
        k, _, v = part.partition(":")
        if k.strip().isdigit() and v.strip().isdigit():
            weights[int(k)] = int(v)
    if len(ids) > 1:
        return rng.choices(ids, weights=[weights.get(i, 1) for i in ids])[0]
    return ids[0] if ids else 0


def _sync_targets(row, rng, slot=None):
    """Copies can occupy several slots. When the last copy goes, retire every stale slot."""
    left = {k: n for k, n in _pool(row["gasha_content"]).items() if n > 0}
    if not left:
        _show(row, rng)
        return False
    area = (_area(row) + [0, 0, 0])[:3]
    for i, key in enumerate(area):
        if i == slot or key not in left:
            area[i] = rng.choices(list(left), weights=list(left.values()))[0]
    row["gasha_area"] = ",".join(str(a) for a in area)
    _seen(row, area)
    return True


def _stars(reward):
    return STARS.get(int(reward.get("reward_type") or 5), 1)


@lru_cache(maxsize=32)
def _boss_resolution(group):
    """Cumulative copy thresholds, as used by SangvisGun.resolutionValue."""
    levels = sorted((int(row["lv"]), int(row["unlock_num"]))
                    for row in stc.table("sangvis_resolution") if int(row["group_id"]) == group)
    if not levels or levels[0] != (0, 0):
        raise ValueError("Missing leader resolution table")
    total, thresholds = 0, []
    for level, cost in levels:
        total += cost
        thresholds.append((total, level))
    return thresholds


def _repeat_boss(state, owned, model):
    # GetNewSangvis looks up a collected leader by *instance* id. In the
    # netFirst path it expects the response to contain the updated record.
    # Keep legacy extra copies intact. Take the original instance, not the
    # untrained copy created by a previous version.
    rec = min(owned, key=lambda unit: int(unit["id"]))
    thresholds = _boss_resolution(int(model["resolution"]))
    level = int(rec.get("sangvis_resolution_level") or 0)
    copies = int(rec.get("sangvis_resolution") or 0)
    if level >= thresholds[-1][1] or copies >= thresholds[-1][0]:
        # The native client credits this on the exchange branch. Mirror the
        # balance once in the save, never also send it as a separate prize.
        kind = next(t for t in stc.table("sangvis_type") if int(t["id"]) == int(model["type"]))
        item_id, amount = str(kind["exchange_num"]).split(":")
        item = squads._item(state, item_id)
        item["number"] = str(int(item["number"]) + int(amount))
    else:
        copies = max(copies, dict((lv, cost) for cost, lv in thresholds).get(level, 0)) + 1
        from .workshop import coalition_hp, sync_coalition_hp
        previous = coalition_hp(rec)
        rec["sangvis_resolution"] = str(copies)
        rec["sangvis_resolution_level"] = str(max(lv for need, lv in thresholds if need <= copies))
        sync_coalition_hp(state, rec, previous)
    collected = state.setdefault("sangvis_capture_collect_info", [])
    if not any(str(entry) == str(rec["sangvis_id"]) for entry in collected):
        collected.append(str(rec["sangvis_id"]))
    return dict(rec)


def _unit(state, reward, rng):
    sid = _unit_id(reward, rng)
    model = mods._sangvis().get(sid)
    if model is None:
        return None
    stars = _stars(reward)
    if int(model["type"]) == 1:
        owned = [u for u in state.get("sangvis_with_user_info", []) if str(u["sangvis_id"]) == str(sid)]
        if owned:
            return _repeat_boss(state, owned, model)
    rec = mods.new_sangvis_record(state, sid, state["user_info"].get("user_id", ""))
    size = rng.choices(list(SIZE_WEIGHTS), weights=list(SIZE_WEIGHTS.values()))[0] if stars < 3 else 0
    from .workshop import coalition_hp
    rec.update(LIVE_UNIT, sangvis_advance=str(stars), sangvis_shape_n=str(size),
               skill3="1" if int(mods._sangvis()[sid].get("skill3") or 0) else "0")
    rec["life"] = str(coalition_hp(rec) or rec["life"])
    return rec


@lru_cache(maxsize=1)
def rotation_pools():
    """One unmodified native 100-unit box per guaranteed 3-star boss, oldest full run first."""
    chosen = {}
    for gid, zone in sorted(gashas().items()):
        if not gid:
            continue
        box = _pool(zone["gasha_reward_ids"])
        if sum(box.values()) != 100 or any(n <= 0 for n in box.values()):
            continue
        bosses = [(rewards()[k], n) for k, n in box.items() if _stars(rewards()[k]) == 3]
        if len(bosses) != 1:
            continue
        prize, n = bosses[0]
        targets = _leaders(prize)
        if n == 1 and int(prize["reward_type"]) == 1 and len(targets) == 1:
            chosen.setdefault(targets[0], gid)
    if len(chosen) != 30:
        raise ValueError("收归表缺少完整的 30 位单首领池")
    return {gid: boss for boss, gid in chosen.items()}


def _window(now):
    from . import calendar_events as cal, client_settings
    return cal.coalition_window(client_settings.load(), now)


def _active(now):
    return [0, *_window(now)["active"]]


def _tickets(state):
    return [{"item_id": str(i["item_id"]), "item_num": int(i["number"]), "last_recover_time": str(i.get("last_recover_time") or 0)}
            for i in state.get("item_with_user_info", []) if str(i["item_id"]) in ("604", "605")]


def gasha_index(state, body, now=None):
    now = int(time.time() if now is None else now)
    window = _window(now)
    recover_impulses(state, now)
    return {"event_info": [], "item_info": _tickets(state),
            "sangvis_gasha_list": [_row(state, gid, now, window=window) for gid in [0, *window["active"]]]}


def _requested(body, window):
    raw = str((body or {}).get("gasha_id", ""))
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 10:
        return None
    gid = int(raw)
    return gid if gid == 0 or gid in window["active"] else None


def _resolve_capture(pool, area, slot, rng):
    """Return (reward id, caught, slot to refresh). None selects an aid draw."""
    boss = next((k for k, n in pool.items() if n > 0 and _stars(rewards()[k]) == 3), None)
    if boss is not None and rng.random() < CATCH_CHANCE[3]:
        # Off-screen wins do not discard an unrelated target. Visible copies are
        # retired together by _sync_targets once the one boss leaves the box.
        return boss, True, None
    if slot is not None:
        key = area[slot]
        # A displayed boss has already had its only roll, including on a miss.
        return key, key != boss and rng.random() < CATCH_CHANCE[_stars(rewards()[key])], slot
    ordinary = [i for i, key in enumerate(area) if key != boss]
    if ordinary:
        index = rng.choice(ordinary)
        return area[index], True, index
    # Old saves can show the same boss in all three slots. Never roll it twice.
    others = [k for k, n in pool.items() if n > 0 and k != boss]
    if others:
        return rng.choices(others, weights=[pool[k] for k in others])[0], True, None
    # Only the boss remains. A failed attempt pays the usual failure materials.
    return boss, False, 0


def draw(state, body, rng=random, now=None):
    body, now = body or {}, int(now if now is not None else time.time())
    window = _window(now)
    gid = _requested(body, window)
    if gid is None:
        return None
    kind, param = str(body.get("draw_type", 1)), str(body.get("draw_param", 0))
    if kind not in ("1", "2") or not param.isascii() or not param.isdecimal() or len(param) > 2:
        return None
    aid, param = kind == "2", int(param)
    if not (1 <= param <= 10 if aid else 0 <= param < 3):
        return None
    event = str(body.get("if_event") or "0").lower()
    if event not in ("0", "false", "1", "true"):
        return None
    # The native introductory EMP offer uses the event flag in the permanent
    # training pool. Other free event commissions remain unavailable offline.
    trial = event in ("1", "true")
    if trial:
        # CN 30810 shows four EMP trial missiles but submits the selector
        # maximum (10) on confirm. Both encodings mean one four-shot offer.
        if (not aid or gid != TRAINING_POOL or state.get(AID_TRIAL_USED)
                or param not in (AID_TRIAL_DRAWS, 10)):
            return None
        param = AID_TRIAL_DRAWS
    if aid and not trial and not any(str(x["item_id"]) == AID and int(x["number"]) >= param
                       for x in state.get("item_with_user_info", [])):
        return None
    import copy
    target, state = state, copy.deepcopy(state)
    recover_impulses(state, now)
    row = _row(state, gid, now, rng=rng, window=window)
    counts = [int(x) for x in str(row["draw_type_count"] or "0,0").split(",")] + [0, 0]
    if trial and counts[1]:
        # A standard aid capture also closes the introductory offer.
        return None
    tries = [None] * param if aid else [param]
    pool = _pool(row["gasha_content"])
    if sum(n for n in pool.values() if n > 0) < len(tries):
        return None
    units, prizes = [], []
    for slot in tries:
        area = _area(row)
        if len(area) < 3:
            return None
        if not trial and not _spend(state, AID if aid else IMPULSE, 1, now):
            return None
        key, caught, slot = _resolve_capture(pool, area, slot, rng)
        reward = rewards()[key]
        if not caught:
            prize = rng.choice(FAIL_PRIZES)[_stars(reward) - 1]
            quests.grant(state, quests._reward(quests.prizes().get(prize, {})))
            prizes.append(prize)
        else:
            if pool.get(key, 0) < 1:
                return None
            pool[key] -= 1
            rec = _unit(state, reward, rng)
            if rec is None:
                return None
            # A win can be off-screen. Register the actual reward before
            # refreshing the visible targets, including the last capture.
            _seen(row, (key,))
            units.append(rec)
        row["gasha_content"] = _fmt(pool)
        _sync_targets(row, rng, slot)
    if trial:
        state[AID_TRIAL_USED] = True
    counts[1 if aid else 0] += len(tries)
    row["draw_type_count"] = f"{counts[0]},{counts[1]}"
    target.update(state)
    return {"gasha_id": gid, "sangvis_gasha_info": row, "sangvis_info": units, "prize_info": prizes}


def recover(state, body):
    now = int(time.time())
    recover_impulses(state, now)
    return {"event_info": [], "item_info": _tickets(state), "daily_free": 0, "author_free": 0}


def refresh(state, body, rng=random, now=None):
    """New targets on show, once refresh_rate has passed since the last time; the pool stays."""
    now = int(now if now is not None else time.time())
    window = _window(now)
    gid = _requested(body, window)
    if gid is None:
        return None
    row = _row(state, gid, now, rng=rng, window=window)
    if now - int(row.get("last_refresh_time") or 0) >= int(gashas()[gid].get("refresh_rate") or 0):
        _show(row, rng)
        row["last_refresh_time"] = str(now)
    return row


def refill(state, body, now=None):
    now = int(now if now is not None else time.time())
    window = _window(now)
    gid = _requested(body, window)
    if gid is None:
        return None
    row = _row(state, gid, now, window=window)
    row.update({"can_reset": "0", "gasha_content": gashas()[gid]["gasha_reward_ids"], "gasha_reward": "",
                "draw_type_count": f"0,{AID_TRIAL_DRAWS}" if gid == TRAINING_POOL and state.get(AID_TRIAL_USED)
                else "0,0", "last_refresh_time": str(now)})
    _show(row)
    # CN 30810 rebuilds the current box from the reset reply immediately.
    # An ID alone leaves every target at zero until the next gasha index.
    return dict(row, gasha_id=gid)
