"""Gray Zone exploration (Daily/*): the server generates each run from the client's daily tables.

A run is one stc daily_map_spot map (map_id). Each cell becomes a hex entry
  {"spot_id", "spot_num": 1 once finished, "spot_type", "mission": "1:<day mission>,2:<night mission>",
   "event", "event_options": "<option>,<option>"}  (DailyMapHexData)
by its spot_type (DailyMapHexType): 1 Battle / 2 Fairy / 3 HOC / 6 Vehicle cells draw a mission from
daily_mission_group (that type, the run's difficulty, the cell's difficulty_group, state_type 1 day
and 2 night; Vehicle cells use difficulty 4), 7 Ex cells a vehicle mission from daily_exmission_group,
4 Chat cells a daily_event offering EVENT_CHOICES of its options at random (two tiers of one buff may both
come up), 5 Obstacle cells nothing; the start cell
(sub_type 1) is finished from the start. Battles are ordinary missions (Mission/startMission); a win
on a cell's mission finishes it (missions._check_win calls on_mission_win), adds its group's daily_pt
to the running daily_pass item and moves the commander there.
Reply formats (from the client's handlers):
  Daily/index {} and Daily/resetMap {"difficulty"} -> {"daily_status_with_user_info", "daily_map_with_user_info",
      "daily_pt_item": {"<item>": pt}, "daily_mail_list": [], "daily_perfect_prize": 0}
      (DailyExploreData$$RefreshAllData). Status: map_id, spot_id, prev_spot_id, total_spot_num,
      total_boss_num, total_complete_num, total_ex_num, difficulty, next_free_time,
      fight_environment_skill ("option,skill,rounds,battles,delay;..."), plan, ex_ticket.
  Daily/startPlan {"plan": "<points>,<ticket flag>|<spot>,<spot>..."} -> {}; the plan stays in the status
      while it runs, and status.mission_drop collects the dolls its battles dropped ({"item": [], "gun":
      {"<gun_id>": count}}); Daily/finishPlan {} -> {"mission_drop"} and both are cleared (the commander stays
      on the last completed cell). A won cell's points are in its mission_win_result.reward_item (live packet log).
  Daily/eventOption {"spot_id", "option_id"} -> the status part of the above (RefreshMapStatus): the
      option's fight environment skill joins the status and the cell is finished
  Daily/getExmissionLog {"mission_id"} -> []
The client reads cumulative points. gift pays once per season, gift2 once per 6000 points.
Both are type 27 mail. A rotating season reuses its item and keeps unfinished progress.
Map, mission and event selection remain approximations of the live server.
"""
import random
import time
from functools import lru_cache

from datetime import datetime

from . import config, quests, squads, stc

BATTLE, FAIRY, SQUAD, CHAT, OBSTACLE, VEHICLE, EX = 1, 2, 3, 4, 5, 6, 7
START, BOSS = 1, 2
POOL_TYPE = {BATTLE: 1, FAIRY: 2, SQUAD: 3, VEHICLE: 6}
VEHICLE_DIFFICULTY = 4
DAY, NIGHT = 1, 2
EVENT_CHOICES = 3       # buffs an event cell offers
MAIL_DAILY_EXPLORE = 27


@lru_cache(maxsize=1)
def _maps():
    out = {}
    for r in stc.table("daily_map_spot"):
        out.setdefault(int(r["map_id"]), []).append(r)
    return out


@lru_cache(maxsize=1)
def _groups():
    return stc.table("daily_mission_group")


@lru_cache(maxsize=1)
def _events():
    return {int(r["id"]): r for r in stc.table("daily_event")}


@lru_cache(maxsize=1)
def _options():
    return {int(r["id"]): r for r in stc.table("daily_event_option")}


def _ids(text):
    return [int(x) for x in str(text or "").split(",") if x.strip().isdigit()]


def _pool(kind, difficulty, band, state_type):
    rows = [g for g in _groups() if int(g["type"]) == kind and int(g["difficulty"]) == difficulty
            and int(g["state_type"]) == state_type]
    if not rows:
        return None
    return min(rows, key=lambda g: abs(int(g["difficulty_group"]) - max(1, band)))


def _event_choices(event, rng=random):
    opts = _ids(event["options"])
    return ",".join(str(o) for o in rng.sample(opts, min(EVENT_CHOICES, len(opts))))


def generate(state, difficulty=1, rng=random, map_id=None):
    """A fresh run on a random map (or map_id)."""
    if map_id is None:
        # Vehicle boards contain type 6 cells that always use the fourth
        # difficulty's pool. Preserve a saved board, but never mix new tiers.
        vehicles = int(difficulty) == VEHICLE_DIFFICULTY
        choices = [mid for mid, cells in _maps().items()
                   if any(int(r["spot_type"]) == VEHICLE for r in cells) == vehicles]
        map_id = rng.choice(sorted(choices or _maps()))
    hexes, start = {}, None
    ex_pool = [r for r in stc.table("daily_exmission_group")]
    for sp in sorted(_maps()[map_id], key=lambda r: int(r["spot_id"])):
        kind, sid = int(sp["spot_type"]), int(sp["spot_id"])
        h = {"spot_id": sid, "spot_num": 0, "spot_type": kind, "mission": "", "event": 0, "event_options": ""}
        if int(sp["sub_type"]) == START:
            h["spot_num"], start = 1, sid
        elif kind in POOL_TYPE:
            level = VEHICLE_DIFFICULTY if kind == VEHICLE else difficulty
            picks = []
            for st in (DAY, NIGHT):
                g = _pool(POOL_TYPE[kind], level, int(sp["difficulty_group"]), st)
                picks.append(f"{st}:{rng.choice(_ids(g['mission_group']))}" if g else "")
            h["mission"] = ",".join(p for p in picks if p)
        elif kind == EX and ex_pool:
            h["mission"] = ",".join(f"{st}:{rng.choice([r for r in ex_pool if int(r['state_type']) == st] or ex_pool)['mission_id']}"
                                    for st in (DAY, NIGHT))
        elif kind == CHAT:
            event = rng.choice(list(_events().values()))
            h["event"], h["event_options"] = int(event["id"]), _event_choices(event, rng)
        hexes[str(sid)] = h
    start = start or int(sorted(_maps()[map_id], key=lambda r: int(r["spot_id"]))[0]["spot_id"])
    content = [h for h in hexes.values() if h["spot_type"] != EX and (h["mission"] or h["event"])]
    status = {"map_id": map_id, "spot_id": start, "prev_spot_id": 0,
              "total_spot_num": len(content),
              "total_boss_num": sum(1 for sp in _maps()[map_id] if int(sp["sub_type"]) == BOSS),
              "total_complete_num": 0, "total_ex_num": 0, "difficulty": int(difficulty), "next_free_time": 0,
              "fight_environment_skill": "", "plan": "", "mission_drop": "",
              "ex_ticket": int(((state.get("_daily_run") or {}).get("status") or {}).get("ex_ticket") or 0)}
    state["_daily_run"] = {"status": status, "hexes": hexes, "groups": _mission_groups(hexes)}
    return state["_daily_run"]


def _mission_groups(hexes):
    """mission id -> daily_pt of its pool, for the run's missions."""
    out = {}
    for g in _groups():
        for mid in _ids(g["mission_group"]):
            out.setdefault(str(mid), int(g["daily_pt"] or 0))
    return {m.split(":")[1]: out.get(m.split(":")[1], 0)
            for h in hexes.values() for m in str(h["mission"]).split(",") if ":" in m}


def _run(state):
    """The current run; the first one keeps the save's map and difficulty (daily_status_with_user_info
    from the live server; its cells were never saved, so they are generated afresh)."""
    if not state.get("_daily_run"):
        old = state.get("daily_status_with_user_info") or {}
        mid = int(old.get("map_id") or 0)
        run = generate(state, int(old.get("difficulty") or 1), map_id=mid if mid in _maps() else None)
        run["status"]["ex_ticket"] = int(old.get("ex_ticket") or 0)
    run = state["_daily_run"]
    # The optional vehicle tower has a separate counter.
    run["status"]["total_spot_num"] = sum(
        1 for h in run["hexes"].values() if h["spot_type"] != EX and (h["mission"] or h["event"]))
    for h in run["hexes"].values():     # event cells made before they offered EVENT_CHOICES options
        if h["event"] and not h["spot_num"] and len(_ids(h["event_options"])) < EVENT_CHOICES and int(h["event"]) in _events():
            h["event_options"] = _event_choices(_events()[int(h["event"])])
    return run


def _season(now):
    # CN times are local to the server, independent of Windows' time zone.
    # Half-open intervals ensure the exact changeover belongs to the next season.
    for row in reversed(stc.table("daily_pass")):
        start, end = (int(datetime.fromisoformat(row[k]).replace(tzinfo=config.SERVER_DAY_TZ).timestamp())
                      for k in ("start_time", "end_time"))
        mode, _, days = str(row.get("rotate_switch") or "").partition(",")
        if mode == "1" and days.isdecimal() and int(days) and now >= end:
            step = int(days) * 86400
            offset = (now - start) // step * step
            start, end = start + offset, end + offset
        if start <= now < end:
            return row, start
    return None, 0


def _track(state, now):
    row, start = _season(now)
    if not row:
        return None, None
    item = squads._item(state, row["item"])
    previous = state.get("_daily_pass") or {}
    value = int(item["number"])
    if previous and start < previous["start"]:
        # A clock adjustment must not open an earlier season again.
        row = next(r for r in stc.table("daily_pass") if r["id"] == previous["id"])
        return row, squads._item(state, row["item"])
    if start != previous.get("start"):
        if previous and previous["item"] == row["item"]:
            # Each completed circuit was already paid. Preserve the remainder
            # and never pay carried thresholds or historical mail a second time.
            value %= _ids(row["pt"])[-1]
            item["number"] = str(value)
        # On first adoption all pre-existing points are a paid baseline.
        state["_daily_pass"] = dict(id=row["id"], item=row["item"], start=start, credited=value)
    else:
        item["number"] = str(max(value, previous["credited"]))
    for status in (state.get("daily_status_with_user_info"), (state.get("_daily_run") or {}).get("status")):
        if status is not None:
            status["rotate_start_time"] = start
    return row, item


def _points(state, now):
    row, item = _track(state, now)
    return {} if not row else {str(row["item"]): int(item["number"])}


def _credit(state, pts, now):
    if pts <= 0:
        return None
    row, item = _track(state, now)
    if row is None:
        return None
    before = int(item["number"])
    after = before + pts
    steps = _ids(row["pt"])
    size = steps[-1]
    first, repeat = _ids(row["gift"]), _ids(row["gift2"])
    if len(steps) != len(first) or len(first) != len(repeat) or steps != sorted(set(steps)):
        raise ValueError("灰域奖励表档位不匹配")
    for cycle in range(before // size, (after - 1) // size + 1):
        for need, extra, regular in zip(steps, first, repeat):
            if before < cycle * size + need <= after:
                for prize in ((extra, regular) if cycle == 0 else (regular,)):
                    reward = quests._reward(quests.prizes()[prize])
                    if not reward:
                        raise ValueError(f"灰域奖包为空 {prize}")
                    quests.send_mail(state, MAIL_DAILY_EXPLORE, need, "灰域探查积分奖励", reward, now)
    item["number"] = str(after)
    state["_daily_pass"]["credited"] = after
    return int(row["item"]), pts


def _status_reply(state, now):
    run = _run(state)
    points = _points(state, now)
    return {"daily_status_with_user_info": run["status"], "daily_pt_item": points,
            "daily_mail_list": _pt_mails(state, now), "daily_perfect_prize": run.pop("perfect", 0)}


def _pt_mails(state, now):
    """The unclaimed point-milestone mails: the map shows them as its reward pop-up and claims them with
    Index/QuickGetQuestsResourceInMails {"type": 27} (live packet log)."""
    return [m for m in quests._mails(state) if m["type"] == MAIL_DAILY_EXPLORE and not m["if_received"]
            and int(m.get("end_time") or 0) > now]


def index(state, body, now=None):
    now = int(now or time.time())
    reply = _status_reply(state, now)
    reply["daily_map_with_user_info"] = list(_run(state)["hexes"].values())
    return reply


def reset_map(state, body, now=None, rng=random):
    if state.get("_mission"):
        return None
    difficulty = int((body or {}).get("difficulty") or _run(state)["status"].get("difficulty") or 1)
    if difficulty not in (1, 2, 3, 4):
        return None
    generate(state, difficulty, rng)
    return index(state, body, now)


def start_plan(state, body):
    plan = (body or {}).get("plan")
    _run(state)["status"]["plan"] = plan if isinstance(plan, str) else ""
    return {}


def finish_plan(state, body):
    status = _run(state)["status"]
    # _finish records both positions on each confirmed cell. A plan may
    # stop early, so its final requested cell is not proof of arrival.
    status["plan"] = ""
    drop, status["mission_drop"] = status.get("mission_drop") or "", ""
    return {"mission_drop": drop}


def note_drops(state, gun_ids):
    """Dolls a battle of the running plan dropped, for its mission_drop."""
    status = ((state.get("_daily_run") or {}).get("status")) or {}
    if not status.get("plan"):
        return
    import json
    drop = json.loads(status.get("mission_drop") or '{"item": [], "gun": {}}')
    for g in gun_ids:
        drop["gun"][str(g)] = drop["gun"].get(str(g), 0) + 1
    status["mission_drop"] = json.dumps(drop, separators=(",", ":"))


def _finish(state, h):
    run = _run(state)
    if h["spot_num"]:
        return 0
    h["spot_num"] = 1
    quests.record(state,"gray_capture")
    if h.get("event"):
        quests.record(state,"daily_encounter")
    if h.get("spot_type")==EX:quests.record(state,"daily_game_bonus")
    boss=any(int(x["spot_id"])==int(h["spot_id"]) and int(x["sub_type"])==BOSS
             for x in _maps().get(int(run["status"]["map_id"]), ()))
    if boss:quests.record(state,"daily_game_boss_win")
    status = run["status"]
    if int(status["difficulty"])==VEHICLE_DIFFICULTY:
        quests.record(state,"vehicle_daily_game")
        if boss:quests.record(state,"vehicle_daily_game_boss")
    status["prev_spot_id"], status["spot_id"] = status["spot_id"], h["spot_id"]
    status["total_ex_num" if h["spot_type"] == EX else "total_complete_num"] += 1
    if not run.get("cleared") and h["spot_type"] != EX and all(
            cell["spot_num"] or cell["spot_type"] in (OBSTACLE, EX)
            for cell in run["hexes"].values()):
        run["cleared"] = True
        quests.record(state,"daily_game_reward")
        table = dict(x.split(":") for x in quests._config()["daily_perfect_prize"].split(","))
        run["perfect"] = int(table[str(status["difficulty"])])
        # The initial hex belongs to the base total in daily_mission_pt,
        # but is occupied before the first battle. Settle its actual group
        # once on clear so neither entering nor resetting a map farms points.
        origin = next(r for r in _maps()[int(status["map_id"])] if int(r["sub_type"]) == START)
        base = _pool(int(origin["spot_type"]), int(status["difficulty"]),
                     int(origin["difficulty_group"]), DAY)
        return run["perfect"] + int(base["daily_pt"])
    return 0


def event_option(state, body, now=None):
    now, body = int(now or time.time()), body or {}
    h = _run(state)["hexes"].get(str(body.get("spot_id")))
    opt = _options().get(int(body.get("option_id") or 0))
    if h is None or h["spot_num"] or opt is None or int(opt["id"]) not in _ids(h["event_options"]):
        return None
    status = _run(state)["status"]
    entry = ",".join(str(int(opt[k])) for k in ("id", "fight_environment_skill_id", "round_duration", "battle_duration", "delay"))
    status["fight_environment_skill"] = ";".join(x for x in (status.get("fight_environment_skill"), entry) if x)
    _credit(state, _finish(state, h), now)
    return _status_reply(state, now)


def _matches(h, mid):
    return h and not h["spot_num"] and any(
        m.partition(":")[2] == str(mid) for m in h["mission"].split(","))


def _band(run, h):
    return next(int(r["difficulty_group"]) for r in _maps()[int(run["status"]["map_id"])]
                if int(r["spot_id"]) == int(h["spot_id"]))


def admission(state, body, request_id):
    """Validate the actual cell, not just the mission (cells can share IDs).
    Return the signed deltas used by DailyExploreData.SetDailyExploreRes.
    """
    run = state.get("_daily_run")
    param = body.get("daily_param")
    if (not run or not isinstance(param, dict) or state.get("_mission")
            or request_id and request_id in (state.get("_daily_starts") or {})
            or str(body.get("forcewin_missionevent") or "0") != "0"):
        return None
    h = run["hexes"].get(str(param.get("spot_id")))
    if not _matches(h, body.get("mission_id")):
        return None
    band = str(_band(run, h))
    kind = str(param.get("ticket_type"))
    cfg = quests._config()
    cost = int(dict(x.split(":") for x in cfg["daily_ticket"].split(","))[band])
    tickets = next((int(i["number"]) for i in state["item_with_user_info"]
                    if str(i["item_id"]) == "10702"), 0)
    if kind == "1" and tickets >= cost:
        return {"item_list": {"10702": str(-cost)}}
    if kind == "2" and tickets < cost:
        prices = dict(x.split(":") for x in cfg["daily_ticket_cost"].split("|"))
        rs = dict(zip(("mp", "ammo", "mre", "part"), (-v for v in _ids(prices[band])), strict=True))
        if all(int(state["user_info"][k]) + v >= 0 for k, v in rs.items()):
            return {"rs": rs}
    return None


def charge(state, body, request_id, ticket):
    from .factory import _add
    sid = str(body["daily_param"]["spot_id"])
    if request_id:
        state.setdefault("_daily_starts", {})[request_id] = sid
    state["_mission"]["daily_spot"] = sid
    for key, delta in ticket.get("item_list", {}).items():
        squads._spend(state, key, -int(delta))
    for key, delta in ticket.get("rs", {}).items():
        _add(state["user_info"], key, delta)


def on_mission_win(state, mission_id, now=None, *, spot=None):
    now, run = int(now or time.time()), state.get("_daily_run")
    if not run:
        return None
    if spot is None and str(mission_id) not in run["groups"]:
        return None
    if spot is None:
        # Only pre-update in-flight missions lack a bound cell.
        h = next((cell for cell in run["hexes"].values() if _matches(cell, mission_id)), None)
    else:
        h = run["hexes"].get(str(spot))
    if not _matches(h, mission_id):
        return None
    pts = int(run["groups"].get(str(mission_id)) or 0)
    if h["spot_type"] in POOL_TYPE:
        level = VEHICLE_DIFFICULTY if h["spot_type"] == VEHICLE else int(run["status"]["difficulty"])
        group = _pool(POOL_TYPE[h["spot_type"]], level, _band(run, h), DAY)
        if group:
            pts = int(group["daily_pt"])
    return _credit(state, pts + _finish(state, h), now)
