"""Game API handlers, keyed by the client's functionName (e.g. "Index/version").

A handler receives a Request and returns a Response. Unknown functions fall through
to app.py, which logs the decrypted payload so the next handler can be written from it.
"""
import datetime
import hashlib
import json
import logging
import time
from dataclasses import dataclass, field

from . import (account, attendance, client_settings, base, battlepass, bingo, breakout, carnival, chess, config, crypto, events, factory, formation, friends, gashapon, guilds, gray_zone, inventory, paid_shop,
               map_undo, missions, mod_save, mods, player, quests, recruit, returnback, sangvis_sim, squads, stc, trial, upgrades, workshop)
from . import rate_up, battle_hold
from .store import Store
from .passport import LOCAL_ACCOUNT_PREFIX

log = logging.getLogger("gfserver.handlers")
HANDLERS = {}


def handler(name):
    def wrap(fn):
        HANDLERS[name] = fn
        return fn
    return wrap


@dataclass
class Request:
    function: str
    form: dict
    body: object            # decrypted outdatacode, parsed as JSON when possible
    uid: str
    sign: str               # session key, "" before login


@dataclass
class Response:
    """kind: "plain" (sent as-is), "json" (encrypted+gzip with key), or "error" (error:N)."""
    kind: str
    payload: object
    key: str = ""
    headers: dict = field(default_factory=dict)

    def encode(self):
        if self.kind == "plain":
            return self.payload if isinstance(self.payload, str) else json.dumps(self.payload, ensure_ascii=False)
        if self.kind == "error":
            return f"error:{self.payload}"
        text = json.dumps(self.payload, ensure_ascii=False, separators=(",", ":"))
        return crypto.encode_gzip(text, self.key)


def _server_clock():
    now = int(time.time())
    local = datetime.datetime.fromtimestamp(now, config.SERVER_DAY_TZ)
    day = local.replace(hour=0, minute=0, second=0, microsecond=0)
    month = day.replace(day=1)
    next_month = (month + datetime.timedelta(days=32)).replace(day=1)
    return {"now": now, "tomorrow_zero": int((day + datetime.timedelta(days=1)).timestamp()),
            "month_zero": int(month.timestamp()), "next_month_zero": int(next_month.timestamp()),
            "weekday": local.isoweekday()}


@handler("Index/version")
def index_version(req: Request) -> Response:
    # Parsed directly as JSON by RequestIndexVersion$$SuccessHandleData. Field set and value
    # types mirror the archived live response; only the clock fields are recomputed.
    clock = _server_clock()
    resp = dict(config.LIVE_VERSION) or {"is_kick": "0"}
    if config.SERVER_DAY_TZ == config.CN_SERVER_DAY_TZ:
        resp["timezone"] = config.TIMEZONE
    else:
        resp.setdefault("timezone", config.TIMEZONE)
    resp.update({
        "now": str(clock["now"]),
        "tomorrow_zero": str(clock["tomorrow_zero"]),
        "month_zero": clock["month_zero"],
        "next_month_zero": clock["next_month_zero"],
        "weekday": clock["weekday"],
        "data_version": config.DATA_VERSION,
        "client_version": config.CLIENT_VERSION,
        "ab_version": config.AB_VERSION,
    })
    return Response("plain", resp)


def _login(openid: str) -> Response:
    openid = openid or "offline"
    local = Store.get().account(openid) if openid.isascii() and openid.isdecimal() else None
    if local and local["openid"].startswith(LOCAL_ACCOUNT_PREFIX):
        from .passport import selected_account
        account = selected_account() or local
    else:
        account = _configured_account(openid)
    return Response("json", {
        "uid": account["uid"],
        "sign": account["sign"],
        "is_username_exist": bool(account.get("name")),
        "real_name": 0,
    }, key=config.PRELOGIN_KEY)

def _configured_account(openid):
    # The launcher's Account choice (gfserver/new_account.py): your account file in player/ when there is one,
    # the sample account, or a new account.
    from . import client_settings, new_account
    try:
        chosen = client_settings.load()
    except client_settings.SettingsError:
        chosen = client_settings.clean({})
    mode = chosen["account"]
    key = new_account.openid(mode, chosen.get(new_account.NUMBER.get(mode, ""), 1), openid)
    path = player.find_file(chosen.get("own_file")) if key is None else None
    if key is not None:
        account = Store.get().account_for_openid(key, mode if mode in ("new", "perfect") else None)
    elif path is not None:
        try:
            state, uid, name, sha = player.read(path)
            account = Store.get().bind_player_file(openid, uid, name, sha, state)
            log.info("login bound to player file %s (uid %s)", path.name, uid)
        except player.PlayerFileError as e:
            log.error("ignoring player file: %s", e)
            account = Store.get().account_for_openid(openid)
    else:
        account = Store.get().account_for_openid(openid)
    return account


@handler("Index/setUserName")
def set_user_name(req: Request) -> Response:
    # LoginController$$RequestSetUserNameHandle: plain "1" = success, "error:9" = name rejected.
    name = (req.body or {}).get("name", "").strip() if isinstance(req.body, dict) else ""
    if not name or not Store.get().set_name(req.uid, name):
        return Response("error", 9)
    return Response("plain", "1")


def _fill_uid(doc, uid):
    """Replace the placeholder uid (templates, imported responses) with the account's uid."""
    uid = int(uid)

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if k in ("user_id", "uid", "f_userid") and str(v) == str(config.TEMPLATE_UID):
                    o[k] = uid if isinstance(v, int) else str(uid)
                else:
                    walk(v)
        elif isinstance(o, list):
            for x in o:
                walk(x)

    walk(doc)
    return doc


def _personalize(state, acct):
    """Put the account's identity into an Index/index document (template uses placeholders)."""
    _fill_uid(state, acct["uid"])
    name = acct.get("name") or "Commander"
    state["user_info"]["name"] = name
    state["user_info"]["sign"] = acct["sign"]
    state["user_info"]["open_id"] = acct.get("openid", "")
    if "user_friend_info" in state:
        state["user_friend_info"]["name"] = name
    return state


@handler("Index/index")
def index_index(req: Request) -> Response:
    # Full player state, requested by LoginController.PreRequestIndex with {"time", "furniture_data"}.
    store = Store.get()
    with store.editing(req.uid):
        acct = store.account(req.uid)
        if acct is None:
            return Response("error", 3)
        if config._CN_CLIENT:
            # Re-login after a switch can reuse the same client process.
            try:
                client_settings.sync()
            except (ValueError, OSError) as exc:
                log.warning("could not refresh OPS client options: %s", exc)
        return _index_reply(req, store, acct)


SLOT_LISTS = ("develop_act_info", "develop_equip_act_info", "develop_fairy_act_info", "fix_act_info",
              "upgrade_act_info", "squad_skill_act_info", "squad_fix_act_info", "operation_act_info", "auto_mission_act_info")


def _slot_lists(state):
    """Timers kept as lists of records. An account file can hold one as an object keyed by slot, a single
    record, or a JSON string; each becomes a list (anything else is dropped)."""
    for k in SLOT_LISTS:
        v = state.get(k)
        if isinstance(v, str):
            try:
                v = json.loads(v) if v.strip() else []
            except ValueError:
                v = []
        if isinstance(v, dict):
            v = [v] if v and not any(isinstance(x, dict) for x in v.values()) else list(v.values())
        if v is not None and not isinstance(v, list):
            v = []
        if v is not None:
            state[k] = [x for x in v if isinstance(x, dict)]


def _live_form(acts):
    """Timer records as live sends them: numbers as text. The game reads some fields with (string)JsonData then
    Convert.ToInt32 (a doll build's build_slot, start_time, gun_id, wish_gun; training's upgrade_slot and
    gun_with_user_id, GameData$$ReadUserInfo), which throws on a number and fails the whole login
    ("account data has anomalies")."""
    return [{f: str(v) if isinstance(v, int) and not isinstance(v, bool) else v for f, v in a.items()} for a in acts]


def _full_album(reply):
    """Open the catalog for full profiles without granting inventory or editing the save."""
    from . import perfect

    def extend(history, available):
        text = str(history or "").rstrip(",")
        seen = {int(x) for x in text.split(",") if x.isdecimal()}
        missing = ",".join(map(str, sorted(available - seen)))
        return ",".join(filter(None, (text, missing)))

    ui = reply["user_info"].copy()
    guns = factory.guns()
    base = {i for i in guns if 0 < i < 9000}
    upgrades = {i + perfect.MOD_OFFSET for i in base if i + perfect.MOD_OFFSET in guns}
    ui["gun_collect"] = extend(ui.get("gun_collect"), base | upgrades)
    shown = {i for i, row in workshop.equips().items() if int(row.get("is_show") or 0)}
    ui["equip_collect"] = extend(ui.get("equip_collect"), shown)
    reply["user_info"] = ui
    fairies = list(reply.get("fairy_collect_info") or [])
    seen = {str(row["fairy_id"]) for row in fairies}
    granted = perfect._granted("fairies")
    for fid, row in sorted(workshop.fairies().items()):
        if str(fid) not in seen and (fid in granted or str(row.get("obtain_ids", "1") or "0") not in ("", "0")):
            fairies.append({"fairy_id": str(fid), "mod": "0"})
    reply["fairy_collect_info"] = fairies


def _index_reply(req, store, acct):
    state = _personalize(store.load_player(req.uid, config.PLAYER_TEMPLATE), acct)
    _slot_lists(state)
    missions.reconcile_story_entries(state)
    squads.reconcile_unlocks(state)
    account.reconcile_facility_positions(state)
    if not state.get("_mission"):
        # a map left open on the live server (an account file's mission_act_info / spot_act_info):
        # this server never ran it, so every call on it fails (a Gray Zone battleFinish: error:1).
        # Dropped; the map is started again. This server's own open map comes from resume_info.
        for k in ("mission_act_info", "spot_act_info"):
            state.pop(k, None)
    attendance._migrate(state.setdefault("user_record", {}))   # next sign-in time, before the client reads it
    if state.get("_daily_run") or state.get("_daily_pass") or state.get("daily_status_with_user_info"):
        gray_zone._track(state, int(time.time()))
    paid_shop.card_mails(state)             # today's Monthly Gems Card mail, in the list the client is sent
    account.sync_organization(state)
    account.explore_settle(state)           # runs finished while away (and auto runs since)
    account.recover_resource(state, {})    # natural regen while away
    account.kalina_gift(state)             # Kalina's Daily Gift of Thanks mail
    returnback.on_login(state)
    carnival.check(state)
    sangvis_sim.daily_energy(state)
    for sp in (False, True):
        workshop.produce_counts(state, sp)       # the week's free targeted builds, refilled on Mondays
    workshop.settle_quick_fairies(state)
    workshop.settle_fix_slots(state)
    state.pop("_energy_unsent", None)      # this reply is the client's whole copy
    state.pop("_equip_calibration_pending", None)  # the restore button belongs to the previous UI session
    for line in mod_save.describe(mod_save.reconcile(state)):    # mods turned off or on since
        log.info("your save: %s", line)
    granted = mods.apply_grants(state, req.uid)
    if granted:
        log.info("mod grants added to the save: %s", granted)
    from . import hongyu_week
    hongyu_week.sign(state)
    from . import oc_delivery
    oc_delivery.sign(state)
    if mod_save.unworn_missing(state):
        log.info("your save: equipment slots naming equipment you no longer have emptied")
    quests.rules.migrate(state)
    # Old recruits used ratio_hp as their life. Clamp excess only. Below-cap
    # units retain their wounds until a real repair or client recovery request.
    for unit in workshop._values(state.get("sangvis_with_user_info") or []):
        workshop.sync_coalition_hp(state, unit)
    store.save_player(req.uid, state)
    # "_" keys are the server's own bookkeeping (e.g. "_mission"), not client data.
    # Retain historical records in the save, omit them from the client projection.
    reply = {k: v for k, v in state.items() if not k.startswith(("_", "theater_"))}
    if config.CLIENT_VERSION == "30810" and isinstance(reply.get("outhouse_establish_info"), list):
        reply["outhouse_establish_info"] = account.report_login_rows(reply["outhouse_establish_info"])
    reply["user_record"] = attendance.client_record(state, acct)
    rec = reply["user_record"]
    if "gem_mall_ids" in rec:
        rec["gem_mall_ids"] = paid_shop.claimed_pack_ids(state, rec["gem_mall_ids"])
    if config.CLIENT_VERSION == "30810":
        reply["event_info"] = rate_up.client_events(state.get("event_info"))
    if state.get("_daily_run"):
        reply["daily_status_with_user_info"] = state["_daily_run"]["status"]
    # ItemLimit dereferences ItemInfo immediately. Keep historical quotas in the
    # save so they reappear if a later table (including a Mod) supplies the item.
    limits = reply.get("item_limit_with_user_type9_info")
    if config.CLIENT_VERSION == "30810" and isinstance(limits, list) and limits:
        available = {str(row["id"]) for row in stc.table("item")}
        if available:
            reply["item_limit_with_user_type9_info"] = [
                row for row in limits if str(row.get("item_id")) in available
            ]
    # Without this key the client never makes GameData.autoPlanSettinData (GameData.ReadUserInfo), and the
    # formation screen crashes on return (FormationController.CheckAutoPlanState); null makes an empty one.
    reply.setdefault("automission_presets_info", None)
    # The template's exploration snapshot predates subsequent spending and grants.
    if isinstance(reply.get("explore_info"), dict):
        reply["explore_info"] = {**reply["explore_info"], **account.explore_resources(state)}
    if state.get("_stage_access") or missions.tactics.value("open_stages"):
        reply["mission_with_user_info"] = missions.accessible_missions(state)
        # Unlocking every chapter at once would start unrelated mandatory
        # tutorials on every return home. Project the existing CN course list
        # into this login only, leaving the account's actual flags intact.
        if not state.get("_stage_access") and isinstance(reply.get("guide_info"), dict):
            info = reply["guide_info"]
            try:
                data = json.loads(info.get("guide") or "{}")
            except (ValueError, TypeError):
                data = None
            if isinstance(data, dict) and isinstance(data.get("course"), list):
                data["course"] = [1] * len(data["course"])
                reply["guide_info"] = dict(info, guide=json.dumps(data, separators=(",", ":")))
    for k in SLOT_LISTS:
        if isinstance(reply.get(k), list):
            reply[k] = _live_form(reply[k])
    reply["dorm_rest_friend_build_coin_count"] = friends.batteries_left(state)
    reply["mission_event_info"] = missions.event_info(reply.get("mission_event_info"), state=state)
    if "58" not in reply["mission_event_info"] and isinstance(reply.get(breakout.KEY), dict):
        reply[breakout.KEY] = None
    reply["mission_with_user_info"] = missions.campaign_entries(reply, reply["mission_event_info"])
    if state.get("_stage_access"):
        missions.stage_access_view(state, reply)
    try:
        targets = account.target_practice_list(state, client_settings.load()["target_practice"])
    except client_settings.SettingsError:
        targets = None
    if targets is not None:
        reply["targettrain_collect_user_info"] = targets      # the launcher's list; the saved one is kept
    resume = missions.resume_info(state)
    if not resume and state.get("_mission"):
        # Never project a stale deployment. Leave the stored run alone.
        reply.pop("mission_act_info", None)
        reply.pop("spot_act_info", None)
    if resume:
        map_undo.on_login(req.uid)
        store.save_player(req.uid, state)
        reply.update(resume)
    if config.CLIENT_VERSION == "30810" and acct.get("source") in ("full", "perfect", "fresh_full"):
        _full_album(reply)
    return Response("json", reply, key=req.sign)


def _with_state(req, change, *, require_reply=False):
    """Load the account's save, apply change(state) -> reply, write the save back."""
    store = Store.get()
    with store.editing(req.uid):
        return _change_state(req, store, change, require_reply=require_reply)


def _battle_key(req):
    if req.function not in battle_hold.FUNCTIONS:
        return ""
    rid = str(req.form.get("req_id") or "")
    return rid if rid.isascii() and rid.isdecimal() and len(rid) <= 32 else ""


def _battle_input(req):
    data = json.dumps([req.function, req.body], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()


def _battle_prior(state, req, key):
    # Older completed IDs stay spent even after their full replies have aged out.
    if state.get("_battle_requests", {}).get(key) != _battle_input(req):
        return None
    return state.get("_battle_replies", {}).get(key)


def battle_replay(req):
    """Avoid re-prompting for a completed battle. Recheck inside the write lock too."""
    key = _battle_key(req)
    if not key or not req.uid:
        return None
    store = Store.get()
    with store.editing(req.uid):
        state = store.load_player(req.uid, config.PLAYER_TEMPLATE)
        if key in state.get("_battle_requests", {}):
            return _json_or_plain(req, _battle_prior(state, req, key))
    return None


_DRAW_TRANSACTIONS = frozenset({
    "Dorm/gasha_draw", "Dorm/black_exchange", "Dorm/composeBlackCard",
    "Sangvis/gashaDraw", "Sangvis/gashaReset", "Sangvis/gashaRefresh",
})


def _change_state(req, store, change, *, require_reply=False):
    state = store.load_player(req.uid, config.PLAYER_TEMPLATE)
    # A retry must not roll again, spend a second time, or re-run quest hooks.
    # Use the same per-player lock as the draw, preserving distinct rapid clicks.
    draw_key = None
    rabbit_request = (req.function == "Dorm/openRed" and isinstance(req.body, dict)
                      and str(req.body.get("id")) == str(events.RABBIT_EVENT_ID))
    rabbit_stamp = events.rabbit_period_start(state) if rabbit_request else None
    if rabbit_request and not rabbit_stamp:
        return None
    if req.function in _DRAW_TRANSACTIONS or rabbit_request:
        draw_key = str(req.form.get("req_id") or "")
        if not (draw_key.isascii() and draw_key.isdecimal() and len(draw_key) <= 32):
            return None
        if not isinstance(req.body, dict) and not (req.function == "Dorm/composeBlackCard" and req.body is None):
            return None
        signature = _battle_input(req)
        if rabbit_request:
            draw_key = "rabbit/" + str(rabbit_stamp) + "/" + draw_key
        spent = state.get("_draw_requests", {})
        if draw_key in spent:
            if spent[draw_key] != signature:
                return None
            return state.get("_draw_replies", {}).get(draw_key)
        require_reply = True
    facility_key = None
    if req.function in _FACILITY_ORDERS:
        if not isinstance(req.body, dict):
            return None
        facility_key = str(req.form.get("req_id") or "")
        if not (0 < len(facility_key) <= 32 and facility_key.isascii() and facility_key.isdecimal()):
            return None
        # Old report receipts lack signatures. Never charge them again or reuse
        # them for a different order. Check before quest hooks or map snapshots.
        if facility_key in (state.get("_report_receipts") or {}):
            return None
        signature = _battle_input(req)
        spent = state.get("_facility_requests", {})
        if facility_key in spent:
            if spent[facility_key] != signature:
                return None
            return state.get("_facility_replies", {}).get(facility_key)
        require_reply = True
    battle_key = _battle_key(req)
    if battle_key and battle_key in state.get("_battle_requests", {}):
        return _battle_prior(state, req, battle_key)
    if str(req.function).startswith("Mission/"):
        from . import calendar_events as cal
        body = req.body if isinstance(req.body, dict) else {}
        stage = missions._missions().get(int((state.get("_mission") or {}).get("mission_id") or 0), {})
        if req.function in ("Mission/startMission", "Mission/intelligencePoint"):
            mid = str(body.get("mission_id") or 0)
            if not mid.isdecimal() or len(mid) > 10 or not missions._may_enter(state, missions._missions().get(int(mid), {})):
                return None
        elif (not cal.permits(stage) and req.function not in
              ("Mission/abortMission", "Mission/eventDraw", "Mission/drawEvent", "Mission/startBreakoutMission")
              and "breakout" not in req.function.lower()):
            return None
    if (state.get("_mission") or {}).get("resume_sent"):
        state["_mission"]["resume_seen"] = True       # the login that sent it back was read (missions.resume_info)
    before_quest = quests.rules.observe(state, req.function)
    undo_step = map_undo.before(req.uid, req.function, state)
    reply = change(state)
    if req.function=="Sangvis/gashaDraw" and reply is not None:
        state["_capture_introduced"]=1
        quests.rules.guide_update(state)
    if (require_reply or battle_key) and reply is None:
        return None
    if (isinstance(reply, dict) and "type5_score" not in reply and str(req.function).startswith("Mission/")
            and state.get("_mission") and missions.score_rule(state["_mission"]["mission_id"]) is not None):
        # every map reply on a score map carries the score, so points show the moment they're
        # made (player report: Mistbuster's Iaso's Box, defused by buildingSkillPerform, showed its
        # 50000 only at the next move)
        reply["type5_score"] = 0
    if isinstance(reply, dict) and "type5_score" in reply:
        # a score map's running score (missions.score_rule); string where the reply had a string
        score = missions.current_score(state)
        reply["type5_score"] = str(score) if isinstance(reply["type5_score"], str) else score
    quests.rules.changed(state,req.function,req.body,before_quest,reply)
    quests.on_call(state, req.function, req.body, reply)   # daily/weekly/career progress
    carnival.check(state)                                  # carnival rewards go out by mail
    if reply is not None:
        map_undo.after(req.uid, req.function, state, undo_step)     # the copy for undoing this call
    if battle_key:
        state.setdefault("_battle_requests", {})[battle_key] = _battle_input(req)
        cache = state.setdefault("_battle_replies", {})
        # Store the response and the settlement atomically, without retaining
        # references to mutable units, loot or the current map.
        cache[battle_key] = json.loads(json.dumps(reply))
        while len(cache) > 16:
            del cache[next(iter(cache))]
    if facility_key is not None:
        state.setdefault("_facility_requests", {})[facility_key] = signature
        receipts = state.setdefault("_facility_replies", {})
        receipts[facility_key] = json.loads(json.dumps(reply))
        while len(receipts) > 32:
            del receipts[next(iter(receipts))]
    if draw_key is not None:
        state.setdefault("_draw_requests", {})[draw_key] = signature
        receipts = state.setdefault("_draw_replies", {})
        receipts[draw_key] = json.loads(json.dumps(reply))
        while len(receipts) > 32:
            del receipts[next(iter(receipts))]
        log.info("Purchase uid=%s route=%s req=%s", req.uid, req.function, draw_key)
    if reply is not None and "_org_history" in state and req.function != "Fetter/orgInfo":
        account.sync_organization(state)
    store.save_player(req.uid, state)
    return reply


def _json_or_plain(req, reply):
    if reply is None:
        return Response("error", 1)
    return Response("plain", reply) if isinstance(reply, str) else Response("json", reply, key=req.sign)


def _build_request(req, action):
    request_id = str(req.form.get("req_id") or "")
    track = 0 < len(request_id) <= 32 and request_id.isascii() and request_id.isdecimal()

    def change(state):
        prior = state.get("_build_requests") or {}
        if track and request_id in prior:
            return None
        reply = quests.build_and_count(state, action)
        if reply is not None and track:
            prior[request_id] = req.function
            state["_build_requests"] = prior
        return reply

    reply = _with_state(req, change, require_reply=True)
    log.info("Factory uid=%r action=%s req=%r body=%r result=%s", req.uid, req.function,
             request_id, req.body, "accepted" if reply is not None else "rejected")
    return _json_or_plain(req, reply)


@handler("Gun/developGun")
def gun_develop(req: Request) -> Response:
    return _build_request(req, lambda s: factory.develop(s, req.uid, req.body))


@handler("Gun/quickDevelop")
def gun_quick_develop(req: Request) -> Response:
    return _build_request(req, lambda s: factory.quick_develop(s, req.body))


@handler("Gun/finishDevelop")
def gun_finish_develop(req: Request) -> Response:
    return _build_request(req, lambda s: factory.finish_develop(s, req.uid, req.body))


@handler("Gun/finishAllDevelop")
def gun_finish_all_develop(req: Request) -> Response:
    return _build_request(req, lambda s: factory.finish_all_develop(s, req.uid, req.body))


@handler("Gun/retireGun")
def gun_retire(req: Request) -> Response:
    return _json_or_plain(req, _with_state(req, lambda s: factory.retire(s, req.body), require_reply=True))


@handler("Gun/developMultiGun")
def gun_develop_multi(req: Request) -> Response:
    return _build_request(req, lambda s: factory.batch_develop(s, req.uid, req.body))


def _register_build_handler(name, action):
    @handler(name)
    def build(req):
        return _build_request(req, lambda state: action(state, req.body))


_SQUAD_TRAINING = {
    "Squad/addSquadProgress": squads.add_unlock_progress, "Squad/addSquad": squads.claim_unlocked_squad,
    "Chip/strengthen": squads.chip_strengthen, "Chip/strengthenMax": squads.chip_strengthen_max,
    "Chip/addChip": squads.unlock_chips,
    "Squad/train": squads.train, "Squad/upSkill": upgrades.squad_up_skill,
    "Squad/finishSkill": upgrades.squad_finish_skill,
    "Squad/quickSkill": lambda state, body: upgrades.squad_finish_skill(state, body, quick=True),
}


def _squad_training(req):
    # Replays return the same result without applying daily tasks or saving a second time.
    rid = str(req.form.get("req_id") or "")
    if not isinstance(req.body, dict) or not (rid.isascii() and rid.isdecimal() and len(rid) <= 32):
        return _json_or_plain(req, None)
    store = Store.get()
    with store.editing(req.uid):
        state = store.load_player(req.uid, config.PLAYER_TEMPLATE)
        receipts = state.get("_squad_receipts") or {}
        previous = receipts.get(rid)
        if previous is not None:
            same = previous["route"] == req.function and previous["body"] == req.body
            return _json_or_plain(req, previous["reply"] if same else None)
        before_quest = quests.rules.observe(state, req.function)
        result = _SQUAD_TRAINING[req.function](state, req.body)
        quests.rules.changed(state, req.function, req.body, before_quest, result)
        if result is not None:
            receipts[rid] = {"route": req.function, "body": req.body, "reply": result}
            state["_squad_receipts"] = receipts
            quests.on_call(state, req.function, req.body, result)
            carnival.check(state)
            store.save_player(req.uid, state)
        log.info("Training uid=%s route=%s req=%s body=%r reply=%r", req.uid, req.function, rid, req.body, result)
        return _json_or_plain(req, result)


for _route in _SQUAD_TRAINING:
    handler(_route)(_squad_training)


def _remember_receipt(req, key, action, *, signature=None):
    request_id = str(req.form.get("req_id") or "")
    track = 0 < len(request_id) <= 32 and request_id.isascii() and request_id.isdecimal()
    cached = None

    def settle(state):
        nonlocal cached
        receipts = state.get(key) or {}
        if track and request_id in receipts:
            # Leave _change_state before daily, career and carnival hooks.
            prior = receipts[request_id]
            if signature is None:
                cached = prior
            elif prior.get("signature") == signature:
                cached = prior["reply"]
            return None
        result = action(state, req.body)
        if result is not None and track:
            # Keep the native result intact for the quest and achievement hooks.
            receipts[request_id] = result if signature is None else {"signature": signature, "reply": result}
            state[key] = receipts
        return result

    receipt = _with_state(req, settle, require_reply=True)
    return (cached, True) if cached is not None else (receipt, False)


@handler("Mission/coinBattleFinish")
def coin_battle_finish(req: Request) -> Response:
    receipt, replay = _remember_receipt(req, "_coin_battle_receipts", missions.coin_battle_finish)
    log.info("Simulation uid=%r req=%r input=%r result=%r replay=%s",
             req.uid, req.form.get("req_id"), req.body, receipt, replay)
    return _json_or_plain(req, receipt)


@handler("Index/quickFix")
def quick_fix_all(req: Request) -> Response:
    targets = workshop.repair_targets(req.body)
    if targets is None:
        return _json_or_plain(req, None)
    receipt, replay = _remember_receipt(
        req, "_quick_fix_receipts", lambda state, _body: workshop.quick_fix_all(state, targets),
    )
    if receipt is None or receipt["targets"] != targets:
        return _json_or_plain(req, None)
    log.info("Quick repair uid=%r req=%r receipt=%r replay=%s", req.uid, req.form.get("req_id"), receipt, replay)
    return _json_or_plain(req, "1")


@handler("Equip/adjust")
@handler("Equip/resumeAdjust")
def equip_calibration(req: Request) -> Response:
    body = req.body if isinstance(req.body, dict) else {}
    instance = str(body.get("equip_with_user_id", ""))
    request_id = str(req.form.get("req_id") or "")
    if (not 0 < len(instance) <= 20 or not instance.isascii() or not instance.isdecimal()
            or not 0 < len(request_id) <= 32 or not request_id.isascii() or not request_id.isdecimal()):
        return _json_or_plain(req, None)
    instance = str(int(instance))
    target = {"equip_with_user_id": instance}
    adjust = req.function == "Equip/adjust"

    def settle(state, _body):
        result = upgrades.equip_adjust(state, target) if adjust else upgrades.equip_resume_adjust(state, target)
        if result is not None:
            return {"route": req.function, "instance": instance, "result": result}
        return None

    receipt, replay = _remember_receipt(req, "_equip_calibration_receipts", settle)
    if receipt is None or receipt["route"] != req.function or receipt["instance"] != instance:
        log.info("Calibration uid=%r action=%s req=%s instance=%s rejected",
                 req.uid, req.function, request_id, instance)
        return _json_or_plain(req, None)
    result = receipt["result"]
    log.info("Calibration uid=%r action=%s req=%s instance=%s receipt=%r replay=%s",
             req.uid, req.function, request_id, instance, result, replay)
    return _json_or_plain(req, result["roll"] if adjust else result)


_FAIRY_ACTIONS = {
    "Fairy/adjust": upgrades.fairy_adjust,
    "Fairy/adjustConfirm": upgrades.fairy_adjust_confirm,
    "Fairy/eatFairy": workshop.eat_fairy,
}


def _fairy_action(req):
    body = req.body
    instance = str(body.get("fairy_with_user_id", "")) if isinstance(body, dict) else ""
    rid = str(req.form.get("req_id") or "")
    if (not 0 < len(instance) <= 20 or not instance.isascii() or not instance.isdecimal()
            or not int(instance) or not 0 < len(rid) <= 32 or not rid.isascii() or not rid.isdecimal()):
        return _json_or_plain(req, None)
    signature = _battle_input(req)

    def settle(state, payload):
        result = _FAIRY_ACTIONS[req.function](state, payload)
        if result is not None:
            return {"signature": signature, "reply": result}

    receipt, replay = _remember_receipt(req, "_fairy_action_receipts", settle)
    result = receipt["reply"] if receipt and receipt["signature"] == signature else None
    log.info("Fairy uid=%s action=%s req=%s instance=%s result=%r replay=%s",
             req.uid, req.function, rid, instance, result, replay)
    return _json_or_plain(req, result)


for _name in _FAIRY_ACTIONS:
    HANDLERS[_name] = _fairy_action


_FACILITY_ORDERS = {
    "Outhouse/establish_upgrade": account.establish_upgrade,
    "Outhouse/establish_upgrade_finish": account.establish_upgrade_finish,
    "Outhouse/establish_build": account.establish_build,
    "Outhouse/establish_build_finish": account.establish_build_finish,
}


def facility_order(req: Request) -> Response:
    action = _FACILITY_ORDERS[req.function]
    result = _with_state(req, lambda state: action(state, req.body), require_reply=True)
    log.info("Outhouse uid=%r action=%s req=%r input=%r result=%r",
             req.uid, req.function, req.form.get("req_id"), req.body, result)
    return _json_or_plain(req, result)


for _name in _FACILITY_ORDERS:
    HANDLERS[_name] = facility_order


for _name, _action in {
    "Equip/develop": workshop.equip_develop,
    "Equip/developEquip": workshop.equip_develop,
    "Equip/developMulti": workshop.equip_develop_multi,
    "Equip/quickDevelop": workshop.equip_quick_develop,
    "Equip/finishDevelop": workshop.equip_finish_develop,
    "Equip/finishAllDevelop": workshop.equip_finish_all,
    "Fairy/develop": workshop.fairy_develop,
    "Fairy/finishDevelop": workshop.fairy_finish_develop,
    "Fairy/finishAllDevelop": workshop.fairy_finish_all,
    "Equip/eatEquip": workshop.eat_equip,
    "Equip/produceDevelop": workshop.produce_develop,
    "Equip/spProduceDevelop": workshop.sp_produce_develop,
}.items():
    _register_build_handler(_name, _action)


@handler("Gun/wishGunDevelop")
def anchored_build(req: Request) -> Response:
    def settle(state, body):
        # Old saves record only the number of an accepted build.
        if str(req.form.get("req_id")) in (state.get("_build_requests") or {}):
            return None
        return quests.build_and_count(state, lambda s: factory.wish_develop(s, req.uid, body))
    return _settled_request(req, settle, "_wish_builds")


@handler("Gun/developCollectList")
def gun_develop_collect_list(req: Request) -> Response:
    # Production log (recent rare builds server-wide); nothing to show offline.
    return Response("json", {"log_list": []}, key=req.sign)


@handler(map_undo.UNDO)
def mission_undo(req: Request) -> Response:
    # the map tools' undo button (client_patch/map_tools.lua)
    return _json_or_plain(req, _with_state(req, lambda s: map_undo.undo(req.uid, s)))


@handler(map_undo.GROUP)
def mission_undo_group(req: Request) -> Response:
    # the map tools' Supply all (client_patch/map_tools.lua): the supplies after it are one undo step
    map_undo.begin_group(req.uid)
    return _json_or_plain(req, {"ok": 1})


@handler("Dorm/decompose")
def dorm_decompose(req: Request) -> Response:
    receipt, replay = _remember_receipt(req, "_furniture_decompose_receipts", account.dorm_decompose)
    log.info("Furniture uid=%r action=%s input=%r result=%r replay=%s",
             req.uid, req.function, req.body, receipt, replay)
    return _json_or_plain(req, receipt)



def _state_handler(name, fn):
    """Register a handler that applies fn(state, body) to the save; fn returns the reply
    ("1"/dict/list) or None for an invalid request (sent as error:1)."""
    checked = fn in (missions.reinforce_team, missions.supply_team)
    def h(req: Request) -> Response:
        return _json_or_plain(req, _with_state(req, lambda s: fn(s, req.body), require_reply=checked))
    HANDLERS[name] = h


@handler("Fairy/retireFairy")
def fairy_retire(req: Request) -> Response:
    def retire(state):
        ids = req.body.get("fairies") if isinstance(req.body, dict) else None
        if not workshop.can_retire(state, "fairy", ids):
            return None
        return inventory.retire_fairy(state, req.body)

    return _json_or_plain(req, _with_state(req, retire, require_reply=True))


@handler("Gun/combineGun")
def combine_gun(req: Request) -> Response:
    return _order(req, workshop.combine_gun)


_state_handler("Operation/finishOperation", missions.finish_operation)
def _automission(name, fn):
    @handler("Automission/" + name)
    def call(req):
        rid = str(req.form.get("req_id") or "")
        track = rid.isascii() and rid.isdecimal() and len(rid) <= 32

        def apply(state):
            # The same stage can be started again after settlement. An old
            # cancellation or finish must never affect that new job.
            key = name + "/" + rid
            if track and key in state.get("_auto_requests", {}):
                return None
            reply = fn(state, req.body)
            if reply is not None and track:
                state.setdefault("_auto_requests", {})[key] = True
            return reply

        return _json_or_plain(req, _with_state(req, apply, require_reply=True))


_automission("startAutomission", base.start_automission)
_automission("abortAutomission", base.abort_automission)
_automission("finishAutomission", missions.finish_automission)
_automission("quickAutomission", base.quick_automission)


@handler("Mission/startMission")
def start_mission(req):
    rid = str(req.form.get("req_id") or "")
    if not (rid.isascii() and rid.isdecimal() and len(rid) <= 32):
        rid = ""
    return _json_or_plain(req, _with_state(req, lambda state: missions.start_mission(state, req.body, request_id=rid), require_reply=True))



_state_handler("Mission/abortMission", missions.abort_mission)
_state_handler("Mission/teamMove", missions.team_move)
_state_handler("Mission/battleFinish", missions.battle_finish)
_state_handler("Mission/endTurn", missions.end_turn)
_state_handler("Mission/startEnemyTurn", missions.start_enemy_turn)
_state_handler("Mission/enemyTurnMove", missions.enemy_turn_move)
_state_handler("Mission/endEnemyTurn", missions.end_enemy_turn)
_state_handler("Mission/startTurn", missions.start_turn)
_state_handler("Mission/withdrawTeam", missions.withdraw_team)
_state_handler("Mission/supplyTeam", missions.supply_team)
_state_handler("Mission/reinforceTeam", missions.reinforce_team)
_state_handler("Mission/sangvisMove", missions.sangvis_move)


# Handlers mapped from the client's request builders whose bodies have not been seen live yet:
# the first few bodies of each are kept in logs/new_endpoints.jsonl so the parsing can be
# checked after a playtest. A "1"-reply endpoint whose body could not be used still answers
# "1" (the client already applied the change) and is marked "unparsed" there.
_NEW_SEEN = {}


_SKILL_START = {"Gun": inventory.skill_upgrade, "Fairy": workshop.fairy_skill_upgrade,
                "Sangvis": upgrades.sangvis_skill_upgrade}


@handler("Gun/skillUpgrade")
@handler("Fairy/skillUpgrade")
@handler("Sangvis/skillUpgrade")
@handler("Gun/finishUpgrade")
@handler("Fairy/finishUpgrade")
@handler("Sangvis/finishUpgrade")
@handler("Gun/quickUpgrade")
@handler("Fairy/quickUpgrade")
def skill_order(req: Request) -> Response:
    family, action = req.function.split("/")
    kind = family.lower()

    def settle(state, body):
        if not inventory.valid_skill_order(body, kind, action):
            return None
        owner = kind + "_with_user_id"
        if action == "skillUpgrade":
            if kind == "fairy" and str(body.get("skill", 1)) not in ("0", "1"):
                return None
            if not workshop.owned_instances(state, kind, [body[owner]]):
                return None
            return _SKILL_START[family](state, body)
        matching = [row for row in state.get("upgrade_act_info") or []
                    if str(row.get("upgrade_slot")) == str(body["upgrade_slot"])]
        if len(matching) != 1 or not workshop.owned_instances(state, kind, [matching[0].get(owner)]):
            return None
        quick = action == "quickUpgrade" or (family == "Sangvis" and int(body.get("if_quick", 0)) == 1)
        return inventory.finish_upgrade(state, body, kind=kind, quick=quick)

    return _settled_request(req, settle, "_training_" + family + "_" + action)


_DORM_GIFTS = {
    "Dorm/giftToGun": workshop.gift_to_gun,
    "Dorm/giftToSangvis": workshop.gift_to_sangvis,
    "Dorm/skinToGun": workshop.skin_to_gun,
    "Dorm/skinToNpc": workshop.skin_to_npc,
}


def _dorm_gift(req):
    return _settled_request(req, _DORM_GIFTS[req.function], "_receipt_" + req.function.replace("/", "_"))


for _route in _DORM_GIFTS:
    handler(_route)(_dorm_gift)


@handler("Vehicle/upgradeComponent")
@handler("Vehicle/disassembleComponent")
def component_order(req: Request) -> Response:
    recycle = req.function == "Vehicle/disassembleComponent"
    return _settled_request(req, upgrades.disassemble_component if recycle else upgrades.upgrade_component,
                            "_component_retire" if recycle else "_component_strengthen")


@handler("Squad/fixSquads")
@handler("Squad/fixFinish")
@handler("Squad/quickFix")
@handler("Vehicle/fix")
@handler("Vehicle/fixFinish")
@handler("Gun/fixGuns")
@handler("Gun/fixFinish")
@handler("Gun/quickFix")
@handler("Sangvis/fix")
@handler("Sangvis/fixFinish")
def repair_order(req: Request) -> Response:
    def settle(state, body):
        try:
            if req.function.startswith(("Squad/", "Vehicle/")):
                try:
                    return workshop.heavy_repair(state, body, req.function)
                except (KeyError, IndexError, StopIteration, ZeroDivisionError):
                    return None
            if req.function == "Gun/fixGuns":
                return workshop.fix_guns(state, body)
            if req.function == "Sangvis/fix":
                return workshop.fix_sangvis(state, body)
            if req.function.startswith("Gun/"):
                body = dict(body, if_quick=int(req.function == "Gun/quickFix"))
            return workshop.fix_finish(state, body)
        except (ValueError, TypeError, OverflowError):
            return None
    return _settled_request(req, settle, "_repair_" + req.function.replace("/", "_"))


def _start_trial(state, body):
    # Trial.start debits bp only. Use the shared simulation wallet, including
    # purchased energy and the GM toggle, after validating admission.
    info = state["user_info"]
    cost = trial._stamina_cost()
    balances = int(info.get("bp") or 0) + int(info.get("bp_pay") or 0)
    if not missions.tactics.value("free_sim_energy") and balances < cost:
        return None
    raw = str(body.get("start_trial_id") or 1)
    if not raw.isascii() or not raw.isdecimal() or len(raw) > 10 or int(raw) not in trial.waves():
        return None
    # Let the native handler initialize all wave fields against a separate wallet.
    candidate = dict(state, user_info=dict(info))
    result = trial.start(candidate, body)
    if result is not None:
        state["trial_exercise_info"] = candidate["trial_exercise_info"]
        missions._spend_bp(info, cost)
    return result


_ONCE = {
    account.mall_buy, account.mall_buy_many, account.quick_buy_resource, account.gem_to_max,
    account.explore_start, workshop.feed_gun, upgrades.fairy_mod_exp, upgrades.sangvis_resolution,
    upgrades.sangvis_develop_chip, upgrades.sangvis_finish_chip,
    account.cafe_unlock, account.exchange_energy, account.sangvis_mall_buy,
    workshop.core_recover_gun, workshop.core_recover_equip,
    upgrades.unlock_memoir, upgrades.unlock_tech_node, upgrades.sangvis_advance,
    squads.train_finish, squads.train_give_up, squads.up_star, squads.finish_promotion, squads.speed_up_star,
    bingo.random_num, chess.gasha_draw, formation.exchange_team, account.spare_exchange,
    upgrades.sangvis_transfer, account.use_dye, _start_trial, trial.end_battle, trial.abort,
}


def _order(req, fn):
    """Preserve each response format and settle retries before any quest or inventory mutation."""
    if req.body is not None and not isinstance(req.body, dict):
        return _json_or_plain(req, None)
    rid = str(req.form.get("req_id") or "")
    if rid and not (rid.isascii() and rid.isdecimal() and len(rid) <= 32):
        return _json_or_plain(req, None)
    signature = _battle_input(req)
    key = "_order_" + req.function.replace("/", "_")
    rejected = None

    def settle(state, body):
        nonlocal rejected
        result = fn(state, body or {})
        if isinstance(result, dict) and result.get("status") == 0:
            rejected = result
            return None
        return result

    reply, _ = _remember_receipt(req, key, settle, signature=signature)
    return _json_or_plain(req, rejected if reply is None else reply)


def _new_handler(name, fn, plain=False):
    # These operations return None on a rejected request, never as a successful
    # no-response command. Suppress both the legacy success fallback and writes.
    checked = fn in (missions.reinforce_sangvis, missions.reinforce_squad, missions.reinforce_vehicle,
                     missions.supply_squad, missions.supply_sangvis, formation.gun_equip, formation.unequip, formation.quick_team,
                     formation.team_gun, formation.gun_preset_to_team, formation.team_fairy,
                     formation.set_position, formation.team_guns, formation.exchange_team, formation.sangvis_set_position,
                     formation.save_equip_preset, formation.save_gun_preset,
                     formation.save_vehicle_preset, formation.vehicle_team_up,
                     upgrades.gun_skin, workshop.retire_sangvis, workshop.retire_equip,
                     account.change_dressed, account.save_preset, account.use_preset,
                     account.save_sangvis_preset, account.set_dorm_vehicle, upgrades.sangvis_equip_chip,
                     formation.team_sangvis, missions.coin_team, missions.unlock_mission, factory.set_wish_gun,
                     breakout.start, breakout.team, breakout.organize, breakout.shopping, breakout.battle_win,
                     breakout.abort, events.open_red)
    def h(req: Request) -> Response:
        # Preserve the existing period-specific receipts for rabbit draws.
        ordinary_draw = (fn is events.open_red and isinstance(req.body, dict)
                         and str(req.body.get("id")) != str(events.RABBIT_EVENT_ID))
        if fn in _ONCE or name in ("Dorm/receive_favor", "Dorm/receiveSangvisFavor") or ordinary_draw:
            return _order(req, fn)
        reply = _with_state(req, lambda s: fn(s, req.body), require_reply=checked)
        n = _NEW_SEEN[name] = _NEW_SEEN.get(name, 0) + 1
        if n <= 5 or reply is None:
            from .diagnostic_log import append
            append(config.LOG_DIR / "new_endpoints.jsonl", json.dumps({"t": int(time.time()), "function": name, "body": req.body,
                                    "unparsed": reply is None}, ensure_ascii=False) + "\n")
        if reply is None and plain and not checked:
            reply = "1"
        return _json_or_plain(req, reply)
    HANDLERS[name] = h


for _name, _fn in {
    "Gun/teamGun": formation.team_gun, "Gun/setPosition": formation.set_position,
    "Gun/teamGuns": formation.team_guns, "Gun/exchangeTeam": formation.exchange_team,
    "Gun/quickTeam": formation.quick_team, "Equip/gunEquip": formation.gun_equip,
    "Equip/unequip": formation.unequip, "Fairy/teamFairy": formation.team_fairy,
    "Sangvis/teamSangvis": formation.team_sangvis, "Sangvis/setPosition": formation.sangvis_set_position,
    "Gun/changeLock": formation.gun_lock, "Equip/changeLock": formation.equip_lock,
    "Fairy/changeLock": formation.fairy_lock, "Sangvis/changeLock": formation.sangvis_lock,
    "Equip/retire": workshop.retire_equip, "Sangvis/retireSangvis": workshop.retire_sangvis,
    # account
    "Index/adjutant": account.adjutant,
    "Commander/changeGender": account.change_gender, "Commander/changeDressed": account.change_dressed,
    "Commander/changeEmoji": account.change_emoji, "Commander/savePreset": account.save_preset,
    "Commander/usePreset": account.use_preset, "Index/gameSetting": account.game_setting,
    "Mission/autoMissionPresets": account.auto_mission_presets, "Mission/pauseTurnTime": lambda s, b: "1",
    "Mission/guide": lambda s, b: "1", "Gun/like": account.gun_like,
    "Index/setMailLock": quests.set_mail_lock, "Squad/dataChange": squads.data_change,
    "Manual/like": account.manual_like, "Dorm/skinRead": account.skin_read, "Dorm/set_notice": account.dorm_set_notice,
    "Dorm/spare_exchange": account.spare_exchange,
    # the player's own settings for visitors (RequestSetFriendDorm, RequestSetFriendMedal check "1")
    "Friend/setDorm": lambda s, b: s.__setitem__("_friend_dorm", (b or {}).get("dorm_id")) or "1",
    "Friend/setMedalIsVisible": account.set_medal_visible, "Friend/setCard": account.set_card,
    "Friend/setIntro": account.set_intro, "Friend/setMedal": account.set_medal,
    # friend list changes and team sharing: nobody to apply to, nothing to keep (each checks "1")
    "Friend/add": friends.add, "Friend/apply": friends.apply, "Friend/applyCancel": lambda s, b: "1",
    "Friend/comment": lambda s, b: "1", "Friend/delete": friends.delete, "Friend/dormGoaway": lambda s, b: "1",
    "Friend/refuse": lambda s, b: "1", "Friend/refuseall": lambda s, b: "1", "Friend/messagedel": lambda s, b: "1",
    "Sangvis/duplicateAward": sangvis_sim.choose_award, "Gun/applyShareTeam": lambda s, b: "1", "Returnback/lookVideo": lambda s, b: "1", "Sangvis/applyShareTeam": lambda s, b: "1",
    "Dorm/shareRed": lambda s, b: "1",              # ReqeustDrawSharePrize: the client adds the share prize
    "Commander/unClockEffect": lambda s, b: "1",    # RequestUnLockCommanderEffect only logs success
    "Index/logCheatContent": lambda s, b: "1",      # the client's own anti-cheat log (ConnectionController$$SendLog)
    "Sangvis/developChip": upgrades.sangvis_develop_chip, "Sangvis/trans": upgrades.sangvis_transfer,
    "Dorm/squadGuideFinish": account.squad_guide_finish,
    # unit upgrades and looks
    "Fairy/modUpdate": upgrades.fairy_mod, "Sangvis/resolution": upgrades.sangvis_resolution,
    "Gun/setCollect": upgrades.set_collect, "Fairy/setCollect": upgrades.set_collect,
    "Sangvis/setCollect": upgrades.set_collect, "Dorm/changeSkin": upgrades.gun_skin,
    "Fairy/changeSkin": upgrades.fairy_skin, "Sangvis/changeSkin": upgrades.sangvis_skin,
    "Sangvis/setSign": upgrades.sangvis_sign, "Gun/onSpecialEffect": upgrades.gun_effect_on,
    "Gun/offSpecialEffect": upgrades.gun_effect_off, "Sangvis/setSpecialEffect": upgrades.sangvis_effect,
    "Gun/preset": formation.save_gun_preset, "Gun/presetToTeam": formation.gun_preset_to_team,
    "Equip/preset": formation.save_equip_preset, "Sangvis/presetToTeam": formation.team_sangvis,
    "Chip/changeLock": upgrades.squad_chip_lock, "Sangvis/equipChip": upgrades.sangvis_equip_chip,
    "Index/noticeRead": lambda s, b: "1", "Manual/view": lambda s, b: "1",
    "Explore/setTeam": account.explore_set_team, "Explore/setItem": account.explore_set_item,
    "Explore/cancel": account.explore_cancel, "Index/tips": lambda s, b: "1",
    "Dorm/change": account.dorm_change,
    "Targettrain/addCollect": account.target_add, "Targettrain/delCollect": account.target_del,
    "Targettrain/lockCollect": account.target_lock,
    "Fetter/receiveBounty": account.fetter_receive_bounty,
    "Vehicle/changeComponentLock": upgrades.component_lock,
    "Vehicle/setDormVehicle": account.set_dorm_vehicle, "Vehicle/setVisit": lambda s, b: "1",
    "Gun/developCollectDel": lambda s, b: "1", "Equip/developCollectDel": lambda s, b: "1",
    "Gun/developLogCollect": lambda s, b: "1", "Equip/developLogCollect": lambda s, b: "1",
}.items():
    _new_handler(_name, _fn, plain=True)

for _name, _fn in {
    "Index/fixUnbrokenTargets": workshop.fix_unbroken,
    "Mission/sangvisBattleFinish": missions.sangvis_battle_finish,
    "Mission/withdrawSangvisTeam": missions.withdraw_sangvis,
    "Mission/reinforceSangvisTeam": missions.reinforce_sangvis,
    "Mission/supplySangvis": missions.supply_sangvis, "Mission/supplySquad": missions.supply_squad,
    "Mission/quickFixGun": missions.quick_fix_in_mission, "Mission/quickFixSangvis": missions.quick_fix_in_mission,
    # RequestActivityEventPrize reads a list of {event_id, num, has_get_prize}; RequestDrawEvent
    # guards every key (draw_info, mission_group_today_reset_num, tomorrow_unix, ...)
    "Index/recoverResource": account.recover_resource, "Index/heartBeat": account.heart_beat,
    "Index/ifNewMail": quests.if_new_mail, "Index/getMailList": quests.mail_list,
    "Index/deleteMails": quests.delete_mails, "Index/getResourceInMail": quests.get_mail_resource,
    "Index/Quest": quests.quest_info, "Index/accomplishDailyQuest": quests.accomplish_daily,
    "Index/accomplishWeeklyQuest": quests.accomplish_weekly, "Index/accomplishAllQuests": quests.accomplish_all,
    "Index/refreshDailyQuest": quests.refresh_daily, "Index/refreshWeeklyQuest": quests.refresh_weekly,
    "Index/achievement": quests.achievement, "Index/QuickGetQuestsResourceInMails": quests.quick_get_quest_mails,
    "Index/quickGetResourceInMails": quests.quick_get_all_mails, "Equip/presetList": formation.equip_preset_list,
    "Gun/memoirList": upgrades.memoir_list, "Gun/memoir": upgrades.unlock_memoir,
    "Sangvis/collectList": upgrades.sangvis_collect_list,
    "Index/recoverSsoc": account.recover_ssoc, "Dorm/spare_name_list": account.spare_names,
    "Dorm/spare_name_modify": account.spare_rename, "Index/listTodo": account.list_todo,
    "Explore/balance": account.explore_balance, "Explore/start": account.explore_start,
    "Explore/getEvent": account.explore_get_event, "Index/getExploreMail": account.explore_reward, "Dorm/get_build_coin": account.get_build_coin,
    "Index/japanGem": account.gem_info,
    # nobody else offline: empty friend lists (RequestBlackList / RequestFriendMall / RequestFriendAllMessage)
    "Friend/blackList": friends.black_list, "Friend/mall": lambda s, b: {"list": []},
    "Friend/messageget": lambda s, b: {"list": []},
    # friends' support echelons, from the archived reply (RequestFriendTeams reads the first two keys unguarded)
    "Friend/teamGuns": friends.support_teams,
    # the server-wide production logs: nothing offline (FactoryDevelopLogController)
    "Gun/developLog": lambda s, b: {"log_list": []}, "Equip/developLog": lambda s, b: {"log_list": []},
    "Equip/developCollectList": lambda s, b: {"log_list": []},
    "Gun/setWishGun": factory.set_wish_gun,
    "Equip/produceRecover": workshop.produce_recover, "Equip/spProduceRecover": workshop.sp_produce_recover,
    "Squad/trainFinish": squads.train_finish, "Squad/trainGiveUp": squads.train_give_up,
    "Squad/addUpStartProgress": squads.add_rank_progress, "Squad/startUpStart": squads.start_promotion,
    "Squad/finishUpStart": squads.finish_promotion, "Squad/speedUpStar": squads.speed_up_star,
    "Squad/cancelUpStart": squads.cancel_promotion, "Squad/upSquadStar": squads.up_star,
    "Squad/researchUp": squads.research,
    "Dorm/list": account.dorm_list,
    "Daily/index": gray_zone.index, "Daily/startPlan": gray_zone.start_plan,
    "Daily/finishPlan": gray_zone.finish_plan, "Daily/resetMap": gray_zone.reset_map,
    "Daily/eventOption": gray_zone.event_option, "Daily/getExmissionLog": lambda s, b: [],
    "Giftbox/checkOverTime": lambda s, b: {},  # nothing expired; delete_item must be a dict when present (RequestOpenOutDatePresent)
    "Mission/quickFixVehicle": missions.quick_fix_in_mission, "Mission/withdrawAlly": lambda s, b: {"type5_score": 0},
    "Mall/buyUniform": account.mall_buy_many, "Mall/buyVehicleSkin": account.mall_buy_many,
    "Sangvis/preset": account.save_sangvis_preset,
    "Fetter/index": account.fetter_index, "Fetter/orgInfo": account.fetter_org_info, "Mall/staticTables": account.mall_tables,
    "Fetter/readStory": account.fetter_read_story,
    "Fetter/milestone": account.fetter_milestone, "Fetter/receiveOrgBounty": account.fetter_receive_org_bounty,
    "Fetter/receiveAllOrgBounty": account.fetter_receive_all_org_bounty,
    "Vehicle/unlock": upgrades.unlock_vehicle,
    "Vehicle/unlockTechTree": upgrades.unlock_tech_node,
    "Gun/coreRecoverGun": workshop.core_recover_gun, "Equip/coreRecoverEquip": workshop.core_recover_equip,
    "Gun/edit_soul_bond_time": upgrades.edit_soul_bond_time,
    "Dorm/receive_favor": workshop.dorm_favor("gun"), "Dorm/receiveSangvisFavor": workshop.dorm_favor("sangvis"),
    "Gun/changeDamage": lambda s, b: {},
    "Mall/gemToResource": account.mall_buy, "Mall/gemToItem": account.mall_buy,
    "Mall/gemToGiftbag": account.mall_buy, "Mall/gemToMax": account.gem_to_max,
    "Sangvis/gasha": recruit.gasha_index, "Sangvis/gashaDraw": recruit.draw, "Sangvis/gashaRecover": recruit.recover,
    "Sangvis/gashaRefresh": recruit.refresh, "Sangvis/gashaReset": recruit.refill,
    "Gun/contract": upgrades.gun_contract, "Sangvis/contract": upgrades.sangvis_contract,
    "Gun/mindupdate": upgrades.mindupdate,
    "Sangvis/advance": upgrades.sangvis_advance,
    "Mission/squadMove": missions.squad_move, "Mission/reinforceSquad": missions.reinforce_squad,
    "Mission/reinforceVehicle": missions.reinforce_vehicle, "Mission/withdrawVehicle": missions.withdraw_vehicle,
    "Mission/vehicleBattleFinish": missions.battle_finish,
    "Mission/vehicleRangeAtk": missions.vehicle_range_attack,
    "Mission/vehicleRangeAtkFinish": missions.vehicle_range_finish,
    "Mission/withdrawSquad": missions.withdraw_squad, "Mission/quickFixSquad": missions.quick_fix_in_mission,
    "Mission/squadBattleSkillSwitch": missions.squad_skill_switch,
    # Coalition / allied / vehicle auto-skill toggles: no reply keys read, nothing simulated here
    "Mission/sangvisBattleSkillSwitch": missions.sangvis_skill_switch, "Mission/gunAllyBattleSkillSwitch": lambda s, b: {},
    "Mission/vehicleBattleSkillSwitch": lambda s, b: {},
    "Mission/saveHostage": missions.save_hostage,
    "Mission/accountMission": missions.account_mission, "Mission/missionGroupReset": missions.mission_group_reset,
    "Mission/skip": missions.skip_missions, "Mission/weakReset": missions.weak_reset,
    "Index/getEventInfo": lambda s, b: [],
    # RequestDrawEvent {mission_group_id}: draw_info [{draw_event_id, draw_num, draw_endtime}], the
    # same entries as Mission/drawEvent's list (RequestDrawEvent$$SuccessJsonHandleData)
    "Mission/eventDraw": lambda s, b: {"draw_info": events.draw_list(s, b)},
    # buildings, allied / third-party forces, chip special skills (missions.py)
    "Mission/squadAttackBuilding": missions.squad_attack_building,
    "Mission/sangvisAttackBuilding": missions.sangvis_attack_building,
    "Mission/vehicleAttackBuilding": missions.vehicle_attack_building,
    "Mission/buildingSkillPerform": missions.building_skill, "Mission/myforceSkillPerform": missions.building_skill,
    "Mission/arbitrarySkillPerform": missions.building_skill,
    "Mission/buildingSkillPerformOnDeath": missions.building_skill,
    "Mission/sangvisSkillPerform": missions.unit_skill_perform, "Mission/vehicleSkillPerform": missions.unit_skill_perform,
    "Mission/sangvisActiveSpecialSkill": missions.special_skill,
    "Mission/myforceActiveSpecialSkill": missions.special_skill,
    "Mission/allyMySideMove": missions.ally_my_side_move, "Mission/friendTeamMove": missions.friend_team_move,
    "Mission/reinforceFriendTeam": missions.reinforce_friend,
    "Mission/startOtherSideTurn": missions.other_side_turn, "Mission/othersideTurnMove": missions.other_side_turn,
    "Mission/endOtherSideTurn": missions.other_side_turn,
    "Mission/reinforceAllyTeam": missions.reinforce_ally,
    "Mission/allyTeamAi": missions.ally_ai, "Mission/friendTeamAi": missions.friend_ai,
    "Mission/allyMysideSet": lambda s, b: "1",      # allied force formation before deploying; reply not read
    "Mission/noBattleMeet": missions.no_battle_meet,
    # combat simulations, mission unlocks, Gray Zone sweeps
    "Mission/coinTeam": missions.coin_team,
    "Mission/intelligencePoint": missions.unlock_mission,
    "Mission/no_skip_winter_activity": lambda s, b: "1",    # story credits watched
    # RequestDailyExMissionMop -> GameData$$AnalysisMissionResultReward (lists optional)
    "Mission/simu": lambda s, b: {"reward_gun": [], "reward_equip": [], "reward_prize": [], "reward_item": []},
    # Defense Drill (trial.py)
    "Mission/startTrial": _start_trial, "Mission/startTrialExercise": trial.start_battle,
    "Mission/endTrialExercise": trial.end_battle, "Mission/abortTrial": trial.abort,
    "Index/home": account.home, "Mall/quickBuyResource": account.quick_buy_resource,
    "Vehicle/preset": formation.save_vehicle_preset, "Targettrain/endBattle": account.target_end_battle,
    "Dorm/share": account.dorm_share,
    # HOC boosts, chip unlocks, Data Room cells, armour energy, dyes, fairy mod exp
    "Squad/strengthen": squads.strengthen,
    "Dorm/get_data_cell": squads.get_data_cell, "Index/recoverEnergy": account.recover_energy,
    "Vehicle/exchangeEnergy": account.exchange_energy, "Commander/getColor": account.use_dye,
    "Fairy/modExpUpdate": upgrades.fairy_mod_exp,
    "Dorm/kalinaFavorUpLevel": account.kalina_level_up,
    "Manual/ReadList": account.manual_read_list, "Manual/Read": account.manual_read,
    "Manual/counter": account.manual_counter, "Sangvis/finishDevelop": upgrades.sangvis_finish_chip,
    "Dorm/gasha": gashapon.index, "Dorm/gasha_draw": gashapon.draw, "Dorm/gasha_exchange": gashapon.exchange,
    "Dorm/black_exchange_list": gashapon.black_list, "Dorm/black_exchange": gashapon.black_exchange,
    "Dorm/composeBlackCard": gashapon.compose_black_card,
    "Dorm/Medal": account.medal_list, "Friend/usercard": friends.card, "Friend/cosmeticBuy": account.buy_cosmetic, "Explore/getAdaptiveTeam": account.explore_adaptive_team,
    "Returnback/userInfo": returnback.user_info, "Returnback/getReturnInfo": returnback.return_info,
    "Returnback/getLoginPrize": returnback.login_prize, "Returnback/getTaskPrize": returnback.task_prize,
    "Returnback/getTaskActivePrize": returnback.active_prize,
    # the return fund is a real-money purchase, and invites need another player: refused offline
    "Returnback/getFundActivePrize": lambda s, b: None, "Returnback/checkUid": lambda s, b: None,
    "Returnback/saveInvite": lambda s, b: None, "Returnback/inviteInfo": lambda s, b: {},
    "Index/carnival": carnival.index,
    "Sangvis/duplicateIndex": sangvis_sim.index,
    "Index/guildGetGameSign": chess.game_sign,       # the chess socket server and a session key for it
    "Chess/index": chess.index, "Chess/getTeamList": chess.team_list, "Chess/setTeam": chess.set_team,
    "Chess/getUserInfo": chess.user_info, "Chess/gashaDraw": chess.gasha_draw, "Chess/exchangeReward": chess.gasha_exchange,
    "Chess/log": chess.log_list, "Chess/getLogInfo": chess.log_detail,
    "Gun/eatGun": workshop.feed_gun, "Gun/eatGunIndex": inventory.eat_gun_index,
    "Vehicle/taskInfo": upgrades.vehicle_task_info, "Vehicle/teamUp": formation.vehicle_team_up,
    "Mission/drawEvent": events.draw_list,
    # online-only: the client reads these keys, and there is nothing behind them offline
    "Index/rankGuns": lambda s, b: {"gun_info": []}, "Index/bingGetGameSign": lambda s, b: {"game_sign": ""},
    "Index/questionnaire": lambda s, b: {"token": ""},
    "Index/getEventPrize": lambda s, b: {"package": {}}, "Index/getEventAllPrize": lambda s, b: {},
    "Event/lotteryIndex": lambda s, b: {"lottery_with_user": []}, "Event/drawLottery": lambda s, b: {},
    "Event/setShippingAddress": lambda s, b: {},
    "Mall/getSkinGiftInfo": lambda s, b: {}, "Mall/setMallSkinGift": lambda s, b: {},
    "Mission/startBreakoutMission": breakout.start, "Mission/teamBreakout": breakout.team,
    "Mission/shoppingBreakout": breakout.shopping, "Mission/organizePackage": breakout.organize,
    "Mission/breakoutBattleWin": breakout.battle_win, "Mission/abortBreakout": breakout.abort,
    "Bingo/user_bingo_info": bingo.info, "Bingo/tasklists": bingo.tasks,
    "Bingo/random_num": bingo.random_num, "Bingo/choose_num": bingo.choose_num,
    "Index/rank": account.rank,       # a one-entry board: the commander (score maps: their best scores)
    "Dorm/getDrawEvent": events.draw_num, "Dorm/openRed": events.open_red,
    "Event/letterIndex": events.letter_index, "Event/saveLetter": events.save_letter,
    "Event/revokeLetter": events.revoke_letter,
    "Battlepass/index": battlepass.index, "Battlepass/getBonus": battlepass.get_bonus,
    "Battlepass/getAllBonus": battlepass.get_all_bonus,
    "Sangvis/getMallList": account.sangvis_mall_list, "Sangvis/exchangeMall": account.sangvis_mall_buy,
    "Targettrain/log": account.target_log,
    "Explore/career": lambda s, b: "1",     # RequestExploreCareer only marks the career read locally
    # gift codes: none exist offline, so every code is refused ("error:1"; HomeEventController$$RequestGiftHandle)
    "Index/sendGift": lambda s, b: None,
    "Friend/visit": friends.visit, "Friend/praise": friends.praise, "Friend/messageadd": friends.message_add,
    # a friend's goods and garage: the stock and vehicles aren't in the client or the account file, so these
    # are refused (error) rather than answered "1", which the JSON handlers can't read
    "Friend/mallBuy": lambda s, b: None, "Friend/buyMallByType9": lambda s, b: None,
    "Vehicle/visit": friends.vehicle_visit, "Vehicle/maintain": friends.vehicle_maintain,
    # nobody else offline: no visits to the garage (RequestVehicleRoomVisitInfo), no like ranking
    # (RequestGunLikeList; every list guarded)
    "Vehicle/visitInfo": lambda s, b: {"is_vehicle_visit": False, "last_vehicle_visit_time": 0, "vehicle_visit_info": []},
    "Gun/likeList": account.gun_like_list, "Index/setFunctionControl": account.function_control,
    "Explore/getMallList": account.explore_mall_list,
    "Dorm/coffeeshop_unlock_list": account.cafe_list, "Dorm/coffeeshop_unlock": account.cafe_unlock,
}.items():
    _new_handler(_name, _fn)


@handler("Explore/buy")
def explore_buy(req):
    def settle(state, body):
        result = account.explore_buy(state, body, request_id=req.form.get("req_id"))
        return result if result and result.get("status") == 1 else None

    response = _settled_request(req, settle, "_explore_buy_receipts")
    return _json_or_plain(req, {"status": 0}) if response.kind == "error" else response


@handler("Dorm/kalinaFavor")
def click_kalina(req):
    rid = req.form.get("req_id", "")
    reply = _with_state(req, lambda state: account.kalina_click(state, rid), require_reply=True)
    return _json_or_plain(req, reply)


@handler("Mall/ifAble")
def buy_paid_good(req: Request) -> Response:
    # The native request ID stays with a retry of this purchase.
    request_id = req.form.get("req_id", "")
    reply = _with_state(req, lambda state: paid_shop.buy(state, req.body, request_id=request_id))
    receipt = json.loads(reply)
    if "gems_awarded" in receipt:
        body = req.body if isinstance(req.body, dict) else {}
        log.info("Gem pack uid=%r product=%r req=%r awarded=%d balance=%d replayed=%d resources=%s",
                 req.uid, body.get("product_id"), request_id, receipt["gems_awarded"],
                 receipt["gem"], receipt["replayed"], receipt["resources"])
    return Response("plain", reply)
_state_handler("Mission/fairySkillPerform", missions.fairy_skill_perform)
for _name, _fn in guilds.HANDLERS.items():      # no client code sends these; logged for whichever mod turns guilds on
    _new_handler("Guild/" + _name, _fn)

# Real client calls with nothing to do offline: each handler only checks for "1" (age and payment checks, the
# zone transfer, the anti-cheat report). Index/update stays unhandled: it fetches the game data itself.
for _name in ("Index/antiIndulgenceChange", "Index/buyerAge", "Index/checkOrder", "Index/transferZone", "Index/cheat"):
    _state_handler(_name, lambda s, b: "1")
for _name, _fn in {
    "test/dailyMapRouteList": account.daily_route_list, "test/mapRouteSetCheck": account.daily_route_check,
    "Chip/retire": squads.chip_retire, "Chip/change": squads.chip_change,
    "Dorm/data_analysis": squads.analysis_begin, "Dorm/data_analysis_complete": squads.analysis_complete,
    "Dorm/data_analysis_finish": squads.analysis_finish, "Dorm/data_analysis_finish_all": squads.analysis_finish_all,
}.items():
    _state_handler(_name, _fn)

# The client never sends these: RequestUrls$$.cctor names them and no method reads the field. So no reply
# format or body here was seen in use. Each takes the body of, and does the job of, the endpoint the client
# really calls for that feature.
for _name, _fn in {
    "Index/changeAdjutant": account.adjutant, "Event/sendLetter": events.send_letter,
    "Gun/tagLike": account.gun_tag_like,
    "Factory/unlockBuildSlot": lambda s, b: account.gem_to_max(s, {"type": 4, "num": (b or {}).get("num")}),
    "Index/getOneMail": quests.one_mail, "Index/getGunCollect": account.gun_collect,
    "Index/getTime": lambda s, b: _server_clock(), "Index/bannerEvent": lambda s, b: {},
    "Friend/search": friends.card, "Friend/visitRandom": friends.visit_random, "Friend/cosmetic": lambda s, b: {"list": []},
    "Index/recoverBp": lambda s, b: {"bp": int(s["user_info"].get("bp") or 0)},
    "Gun/supplyGun": lambda s, b: "1",     # dolls hold no supply outside a mission here (Mission/supplyTeam)
}.items():
    _state_handler(_name, _fn)
HANDLERS["Factory/complete"] = HANDLERS["Factory/receive"] = gun_finish_develop
HANDLERS["Index/login"] = index_index


def _set_guide(state, body):
    # Index/guide {"guide": "<json string>"}: tutorial progress, echoed back by Index/index.
    if isinstance(body, dict) and "guide" in body:
        if missions.tactics.value("open_stages"):
            return "1"
        return quests.rules.guide_update(state,body)
    return "1"


_state_handler("Index/guide", _set_guide)


@handler("Giftbox/open")
def gift_box(req):
    body = req.body
    if not isinstance(body, dict):
        return _json_or_plain(req, None)
    key = str(body.get("gift_box_id") or "")
    if not key.isascii() or not key.isdecimal() or len(key) > 10:
        return _json_or_plain(req, None)
    if int(key) not in workshop.daily_boxes():
        return _order(req, workshop.open_gift_box)
    rid = str(req.form.get("req_id") or "")
    if not (rid.isascii() and rid.isdecimal() and len(rid) <= 32):
        return _json_or_plain(req, None)

    def select(state):
        saved = state.get("_daily_selections", {}).get(rid)
        if saved:
            return saved["package"] if saved["body"] == body else None
        package = workshop.open_gift_box(state, body)
        if package:
            state.setdefault("_daily_selections", {})[rid] = dict(body=body, package=package)
        return package

    return _json_or_plain(req, _with_state(req, select, require_reply=True))


@handler("Index/attendance")
def sign_in(req):
    acct = Store.get().account(req.uid)
    return _json_or_plain(req, _with_state(req, lambda s: attendance.attendance(s, req.body, acct=acct)))


@handler("Index/sevenAttendance")
def seven_days(req):
    if not attendance.introductory(Store.get().account(req.uid)):
        return Response("json", {"seven_attendant": ""}, key=req.sign)
    return _json_or_plain(req, _with_state(req, lambda s: account.seven_attendance(s, req.body)))



_state_handler("Operation/startOperation", base.start_operation)
_state_handler("Operation/abortOperation", base.abort_operation)
_state_handler("Index/setDesktopPet", base.set_desktop_pet)


@handler("Targettrain/battleLog")
def targettrain_battle_log(req: Request) -> Response:
    # Sent when a target-training battle starts (MissionSelectionDroneTrainSettingController
    # $$TargetTrainTrack); a tracking call, nothing to save.
    return Response("plain", "1")


# Friends who can't act offline: nobody applies or writes, and the limited shop is switched off
# (friend_itemstore_switch). Each reply has the shape its client handler reads (RequestBeAppliedList,
# RequestFriendsLastMessage, RequestGetFriendLimitGood).
_EMPTY_FRIEND_REPLIES = {
    "Friend/applylist": {"list": [], "apply_from_list": []},
    "Friend/messagelist": {"list": []},
    "Friend/mallByType9": {"mall_list": []},
}
for _name, _reply in _EMPTY_FRIEND_REPLIES.items():
    HANDLERS[_name] = (lambda reply: lambda req: Response("json", reply, key=req.sign))(_reply)
_state_handler("Friend/list", friends.friend_list)
_state_handler("Friend/randomList", friends.random_list)
_state_handler("Friend/teamAndPraisePrize", friends.progress)


@handler("Friend/setTeam")
def friend_set_team(req: Request) -> Response:
    # The support echelon shown to other players (RequestSetFriendTeam checks for "1").
    def change(state):
        state["_support_team"] = req.body
        return "1"
    return Response("plain", _with_state(req, change))


@handler("Index/downloadSuccess")
def download_success(req: Request) -> Response:
    return Response("plain", "1")


@handler("Mission/simulation")
def mission_simulation(req: Request) -> Response:
    # A sweep. A Coalition simulation sends its challenge_type as m_id; anything else is a combat
    # simulation mission (missions.simulation_sweep).
    body = req.body if isinstance(req.body, dict) else {}
    mid = str(body.get("m_id"))
    if mid.isascii() and mid.isdecimal() and len(mid) <= 10 and int(mid) in sangvis_sim.CHALLENGES:
        return _settled_request(req, sangvis_sim.sweep, "_simulation_sweeps")
    return _settled_request(req, missions.simulation_sweep, "_simulation_sweeps")


@handler("Sangvis/duplicateBattlefinish")
def coalition_battle_finish(req: Request) -> Response:
    return _settled_request(req, sangvis_sim.battle_finish, "_coalition_battles")


def _settled_request(req, settle, key):
    body = req.body
    if not isinstance(body, dict):
        return _json_or_plain(req, None)
    # Like squad training, commit the receipt and rewards under the same UID lock.
    # A rejection or retry must not run the generic quest/mail hooks or rewrite the save.
    rid = str(req.form.get("req_id") or "")
    if not (rid.isascii() and rid.isdecimal() and len(rid) <= 32):
        return _json_or_plain(req, None)
    store = Store.get()
    with store.editing(req.uid):
        state = store.load_player(req.uid, config.PLAYER_TEMPLATE)
        prior = state.get(key, {}).get(rid)
        if prior is not None:
            same = json.dumps(prior["body"], sort_keys=True) == json.dumps(body, sort_keys=True)
            log.info("%s uid=%s req=%s retry matched=%s", req.function, req.uid, rid, same)
            return _json_or_plain(req, prior["reply"] if same else None)
        before_quest = quests.rules.observe(state, req.function)
        result = settle(state, body)
        quests.rules.changed(state, req.function, body, before_quest, result)
        if result is not None:
            state.setdefault(key, {})[rid] = {"body": body, "reply": result}
            quests.on_call(state, req.function, body, result)
            carnival.check(state)
            store.save_player(req.uid, state)
        log.info("%s uid=%s req=%s body=%r reply=%r", req.function, req.uid, rid, body, result)
        return _json_or_plain(req, result)


def _stc(name):
    """Static game table, read from the game's own .stc files."""
    return stc.table(name)


@handler("Index/crashLog")
def crash_log(req: Request) -> Response:
    # The client reports its own exceptions here; most point at a call whose reply it could
    # not parse. Kept in logs/client_crash.log rather than the unhandled list. A report sent
    # without a uid (the game's last-chance handler, just before it closes) can't be read with
    # the account's key, so each account's key is tried; failing that the raw form is kept.
    body = req.body
    if not isinstance(body, dict) and "outdatacode" in req.form:
        for acct in Store.get().index["by_uid"].values():
            text = crypto.decode(req.form["outdatacode"], acct["sign"], check_expiry=False) if acct.get("sign") else None
            if text is not None:
                try:
                    body = json.loads(text)
                except ValueError:
                    body = {"context": text}
                break
    context = body.get("context", "") if isinstance(body, dict) else body if isinstance(body, str) else ""
    if not context:
        context = "(not readable) " + json.dumps({k: v for k, v in req.form.items() if k != "signcode"}, ensure_ascii=False)[:20000]
    from .diagnostic_log import append
    append(config.LOG_DIR / "client_crash.log", f"===== {time.strftime('%Y-%m-%d %H:%M:%S')} uid={req.uid}\n{context}\n")
    return Response("plain", "1")


@handler("Friend/dormInfo")
def friend_dorm_info(req: Request) -> Response:
    # Own dorm summary, requested right after Index/index: account.dorm_info, from the account's archived
    # live reply, else an imported recording, else a minimal one shaped like the KR tool's preset.
    recorded = canned_response(req)
    return Response("json", _with_state(req, lambda s: account.dorm_info(s, recorded.payload if recorded else None)), key=req.sign)


def canned_response(req: Request):
    """data/responses/<Module>/<action>.json, as in the KR tool: under 3 bytes ("1", "[]") is
    sent as-is, anything longer is JSON sent encrypted. None if there is no file."""
    parts = req.function.split("/")
    path = config.RESPONSES_DIR.joinpath(*parts[:-1], parts[-1] + ".json")
    if len(parts) < 2 or not path.is_file():
        return None
    text = path.read_text("utf-8").strip()
    if len(text) < 3:
        return Response("plain", text)
    return Response("json", _fill_uid(json.loads(text), req.uid), key=req.sign)


@handler("Index/getUidEnMicaQueue")
def get_uid_en(req: Request) -> Response:
    return _login(req.form.get("openid", ""))


@handler("Index/getUidPC")
def get_uid_pc(req: Request) -> Response:
    return _login(req.form.get("openid", ""))


@handler("Index/getUid")
def get_uid_local(req: Request) -> Response:
    return _login(req.form.get("openid", ""))


@handler("Index/modName")
def mod_name(req: Request) -> Response:
    name = req.body.get("new_name") if isinstance(req.body, dict) else None
    if not isinstance(name, str):
        return Response("error", 9)
    request_id = str(req.form.get("req_id") or "")
    if not (0 < len(request_id) <= 32 and request_id.isascii() and request_id.isdecimal()):
        request_id = ""
    error = Store.get().rename_player(req.uid, name.strip(), request_id)
    return Response("error", error) if error else Response("plain", "1")
