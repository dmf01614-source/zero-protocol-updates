"""Offline storefront for the local product list.

CN Military Supplies (classification 2000) is a one-click grant. Gem packs
keep first-claim bonuses. The daily supply grants its configured prize
straight to the player and retains the server-day quota. Replay receipts
are stored together with the grant. Other classes still use their existing
gem prices and their own delivery rules.
"""
import copy
import json
import time
from functools import lru_cache

from . import config, quests, stc

PRODUCTS_FILE = config.ROOT / "data" / "pay_products.json"
GEM_PACK, MONTHLY_CARD, BATTLE_PASS, DAILY = 4, 5, 6, 22
RESOURCES = ("mp", "ammo", "mre", "part")
GEM_PACK_MARK = "offline_gem_pack_"
RES_PER_480_GEMS = {"mp": 4500, "ammo": 4500, "mre": 4500, "part": 1500}
RES_NAMES = {"mp": "manpower", "ammo": "ammo", "mre": "rations", "part": "parts"}
MAIL_PAY_PACKAGE = 26
CARD_DAYS = 30


# CN display strings are keyed by product, independent of prices and availability.
_CN_COPY = {}
_CN_COPY.update(dict.fromkeys((50001,), ('钻石补给（一）', '首次领取共获得120钻石，之后每次领取60钻石。')))
_CN_COPY.update(dict.fromkeys((50002,), ('钻石补给（二）', '首次领取共获得600钻石，之后每次领取330钻石。')))
_CN_COPY.update(dict.fromkeys((50003,), ('钻石补给（三）', '首次领取共获得1360钻石，之后每次领取800钻石。')))
_CN_COPY.update(dict.fromkeys((50004,), ('钻石补给（四）', '首次领取共获得3360钻石，之后每次领取2000钻石。')))
_CN_COPY.update(dict.fromkeys((50005,), ('钻石补给（五）', '首次领取共获得6560钻石，之后每次领取4000钻石。')))
_CN_COPY.update(dict.fromkeys((50006,), ('钻石补给（六）', '首次领取共获得12960钻石，之后每次领取8000钻石。')))
_CN_COPY.update(dict.fromkeys((50007,), ('钻石月卡', '有效期30天，每天可领取30钻石，共900钻石。')))
_CN_COPY.update(dict.fromkeys((50011,), ('自律作战月卡', '有效期30天。每批最多进行5次自律作战，可同时在两张地图作战，每次只需一支梯队，经验增加50%。购买或续期可获得20份快速自律契约，每天可领取6份。')))
_CN_COPY.update(dict.fromkeys((50036,), ('每日特供', '每天可领取一次，获得120钻石和2份蛋奶草莓芝士。')))
_CN_COPY.update(dict.fromkeys((51146,), ('回归基金', '购买后获得300钻石、100采购币和100记忆碎片。')))
_CN_COPY.update(dict.fromkeys((51147,), ('回归采购币补给', '购买后获得100采购币。')))
_CN_COPY.update(dict.fromkeys((51148,), ('回归誓约礼盒', '购买后获得誓约之证×1。')))
_CN_COPY.update(dict.fromkeys((51149,), ('回归技能训练补给', '购买后获得中级训练资料×1000、高级训练资料×500、初级训练密钥×1500、高级训练密钥×1500。')))
_CN_COPY.update(dict.fromkeys((51150,), ('回归融合势力补给', '购买后获得协力委托书×3、模拟作战超导势能×10、超导脉冲×10。')))
_CN_COPY.update(dict.fromkeys((51151,), ('回归装备收集补给', '购买后获得高阶专属装备自选序标×1。')))
_CN_COPY.update(dict.fromkeys((51152,), ('豪华回归养成补给', '购买后获得人力、弹药、口粮、零件各8000，人形制造契约、装备制造契约、快速制造契约各20份。')))
_CN_COPY.update(dict.fromkeys((51153,), ('豪华改造助力补给', '购买后获得新型火控元件×5、记忆碎片×2400、替代核心×75。')))
_CN_COPY.update(dict.fromkeys((51449, 51451, 51453), ('汉阳造88式-致群星礼包', '内含汉阳造88式装扮「致群星」、基地背景「全装甲战备」和64年式银河系列机甲及组件图纸。')))
_CN_COPY.update(dict.fromkeys((51450, 51452, 51454), ('汉阳造88式-心塑之形礼包', '内含汉阳造88式装扮「心塑之形」、100采购币和1份誓约之证。')))
_CN_COPY.update(dict.fromkeys((51455, 51456, 51457, 51458, 51459, 51460, 51461, 51462, 51463, 51464, 51465, 51466), ('养成每周补给', '内含人力、弹药、口粮、零件各20000，人形制造契约、快速制造契约各20份。')))
_CN_COPY.update(dict.fromkeys((51467, 51468, 51469, 51470, 51471, 51472, 51473, 51474, 51475, 51476, 51477, 51478), ('协力委托书特惠', '内含协力委托书×20、高级训练密钥×1000、电池×1000、蛋奶草莓芝士×5。')))
_CN_COPY.update(dict.fromkeys((51479, 51480, 51481, 51482, 51483, 51484), ('融合势力养成补给', '内含突击成长存储碟×500、初级训练密钥×3000、高级训练密钥×3000、蛋奶草莓芝士×5。')))
_CN_COPY.update(dict.fromkeys((51500,), ('改名卡', '获得1张改名卡，可用于修改指挥官昵称。')))
_CN_COPY.update(dict.fromkeys((51501, 51504, 51507, 51510, 51513, 51516, 51519, 51525, 51528, 51531), ('珍藏装扮券', '获得1张珍藏装扮券。优先随机获得对应奖励列表中尚未拥有的装扮。若已全部拥有，则从该列表中随机获得一款。')))
_CN_COPY.update(dict.fromkeys((51502, 51505, 51508, 51511, 51514, 51517, 51520, 51526, 51529, 51532), ('尊享装扮券', '获得1张尊享装扮券。优先随机获得对应奖励列表中尚未拥有的装扮。若已全部拥有，则从该列表中随机获得一款。')))
_CN_COPY.update(dict.fromkeys((51503, 51506, 51509, 51512, 51515, 51518, 51521, 51527, 51530, 51533), ('至臻装扮券', '获得1张至臻装扮券。可在对应的奖励列表中自选一款装扮。')))
_CN_COPY.update(dict.fromkeys((51555, 51558, 51561, 51564, 51567), ('陆运补给', '本期前线协议的陆运补给，具体奖励请查看协议详情。')))
_CN_COPY.update(dict.fromkeys((51556, 51559, 51562, 51565, 51568), ('空运补给', '本期前线协议的空运补给，具体奖励请查看协议详情。')))
_CN_COPY.update(dict.fromkeys((51557, 51560, 51563, 51566, 51569), ('追加补给', '本期前线协议的追加补给，具体奖励请查看协议详情。')))


@lru_cache(maxsize=2)
def _load(path, mtime):
    data = json.loads(path.read_text("utf-8"))
    if config._CN_CLIENT:
        for key, entry in data.items():
            if key.isdigit() and isinstance(entry, dict):
                text = _CN_COPY.get(int(entry["id"]))
                if text:
                    entry["title"], entry["description"] = text
    return data



@lru_cache(maxsize=2)
def _costume_catalog(path, stamp):
    """Expose one permanent SKU per costume across reissues and regional duplicates."""
    from . import game_text
    data = _load(path, stamp)
    source = {int(p["id"]): p for key,p in data.items() if key.isdigit()}
    official = {int(x["id"]): int(x["skin"]) for x in stc.table("gift_item") if int(x.get("skin") or 0)}
    skins = {int(x["id"]): x for x in stc.table("skin") if not int(x.get("is_hidden") or 0)}
    groups = {}
    for pid, row in _point_mall().items():
        if row.get("type") not in (10,21) or int(row.get("gem") or 0) <= 0:
            continue
        reward = quests.prizes().get(int(row.get("prize_id") or 0), {})
        gift = str(reward.get("gift") or "").partition("-")[0]
        sid = official.get(int(gift)) if gift.isdecimal() else None
        if sid in skins:
            groups.setdefault(sid, []).append(pid)
    titles = game_text.load()
    aliases, families, shelf = {}, {}, []
    for sid, family in sorted(groups.items()):
        def rank(pid):
            return (pid in source, 50000 <= pid < 60000, 70000 <= pid < 80000, pid)
        eligible = [pid for pid in family if int(_point_mall()[pid].get("quota_num") or 0) == 1]
        if not eligible:
            continue
        pid = max(eligible, key=rank)
        row = _point_mall()[pid]
        title = titles.get(skins[sid]["name"]) or ("装扮 " + str(sid))
        p = dict(source.get(pid) or {})
        p.update(id=str(pid), third_product_id="zp_costume_"+str(pid), product_type=str(row["type"]),
                 title=p.get("title") or title+"礼包", description=p.get("description") or ("内含装扮「"+title+"」一套。"),
                 gem=str(row["gem"]), sale_starttime=1463673600, sale_endtime=2147483647,
                 is_show="1", rotate_switch="", qa_starttime=False, qa_endtime=False)
        p.setdefault("price","0.00")
        p.setdefault("channel_id","en_mica")
        p.setdefault("xsolla_sku","")
        p.setdefault("xsolla_limit","")
        shelf.append(p)
        families[str(pid)] = tuple(str(x) for x in family)
        for other in family:
            aliases[str(other)] = str(pid)
            if other in source and source[other].get("third_product_id"):
                aliases[source[other]["third_product_id"]] = str(pid)
    fixed = {k:v for k,v in data.items() if not k.isdigit()}
    base = [p for p in source.values() if str(p["id"]) not in aliases]
    return {**{str(i):p for i,p in enumerate(base+shelf)}, **fixed}, aliases, families


def _catalog():
    if config._CN_CLIENT and PRODUCTS_FILE.is_file():
        return _costume_catalog(PRODUCTS_FILE, PRODUCTS_FILE.stat().st_mtime_ns)
    return None, {}, {}


# Extra items for the offline pass. A direct air purchase includes both portions.
_PASS_EXTRA = ((41, "采购币", 500), (8, "快速训练契约", 5), (7, "誓约之证", 1))


def _pass_extra(tier):
    factor = 2 if tier == 1 else 1
    return [(key, name, qty * factor) for key, name, qty in _PASS_EXTRA]


def _pass_offers(now=None):
    """Use the season's two CN channel tables. A pass has three mutually related offers."""
    from . import battlepass
    season, window = battlepass.current(now)
    if not season:
        return {}, {}
    start, end = window
    unlock = str(season["unlock_itemid"]).split(";")
    if len(unlock) != 2:
        return {}, {}
    titles = ("陆运物资", "空运物资", "追加空运物资")
    offers, tiers = {}, {}
    for field in ("paid_productid", "paid_productid_discount"):
        for entry in str(season.get(field) or "").split(";"):
            channel, _, ids = entry.partition(":")
            if channel not in ("cn_mica", "cn_mica_pc"):
                continue
            keys = ids.split(",")
            if len(keys) != 3:
                continue
            for tier, pid in enumerate(keys):
                if not pid.isdecimal():
                    continue
                row = _point_mall().get(int(pid), {})
                prize = quests.prizes().get(int(row.get("prize_id") or 0), {})
                items = str(prize.get("item_ids") or "").split(",")
                token = unlock[int(tier != 0)]
                cost = int(row.get("gem") or 0)
                if row.get("type") != BATTLE_PASS or cost <= 0 or token+"-1" not in items:
                    continue
                extra = "、".join(f"{name}×{n}" for _,name,n in _pass_extra(tier))
                label = titles[tier] + ("（补发差额" if tier == 2 else "（加赠") + extra + "）"
                offers[pid] = dict(id=pid, third_product_id="zp_pass_"+pid, product_type=str(BATTLE_PASS),
                                   title=label, description="本期前线协议"+label,
                                   price=str(cost), channel_id=channel, gem=str(cost),
                                   sale_starttime=start, sale_endtime=end+1, is_show="1", rotate_switch="",
                                   qa_starttime=False, qa_endtime=False, xsolla_sku="", xsolla_limit="")
                tiers[pid] = (season, tier)
    return offers, tiers


def _with_pass(data, now):
    # Never offer an imported region's product ID without a corresponding reward.
    keep = [p for key,p in data.items() if key.isdigit() and int(p["product_type"]) != BATTLE_PASS]
    keep.extend(_pass_offers(now)[0].values())
    return {**{str(i): p for i,p in enumerate(keep)}, **{k:v for k,v in data.items() if not k.isdigit()}}


def _check_pass(state, product, now):
    from . import battlepass
    option = _pass_offers(now)[1].get(str(product["id"]))
    if not option:
        return "该期前线协议已结束。"
    season, tier = option
    battlepass._record(state, season, now)
    items = battlepass.pt_items(state, now)
    basic, advanced = (items.get(k, 0) for k in season["unlock_itemid"].split(";"))
    if advanced:
        return "本期已解锁空运物资。"
    if basic and tier != 2:
        return "已解锁陆运物资，请选择追加空运。"
    if not basic and tier == 2:
        return "请先解锁陆运物资。"
    return None


def _reply(now=None):
    if not PRODUCTS_FILE.is_file():
        return {"Err_No": 100, "Err_Msg": ""}
    if config._CN_CLIENT:
        return _with_pass(_catalog()[0], now)
    return _load(PRODUCTS_FILE, PRODUCTS_FILE.stat().st_mtime_ns)


def products(now=None):
    """{product id: product} from the saved list."""
    return {str(p["id"]): p for k, p in _reply(now).items() if k.isdigit() and isinstance(p, dict)}


@lru_cache(maxsize=1)
def _point_mall():
    return {int(r["id"]): r for r in stc.table("point_mall")}


def product_list():
    """The getProducts reply: the saved list with each "gem" (PayProduct.gemValue, which the patch shows as the
    price) the gem price. Gem packs keep theirs, the gems they give, which the CN supply shelf grants at no cost; their
    third_product_id (MallGood.thirdProductId, a store id unused offline: Mall/ifAble sends the product id) is
    GEM_PACK_MARK + id, so the patch can tell them apart without the product type."""
    out = copy.deepcopy(_reply())
    for k, p in out.items():
        if not k.isdigit() or not isinstance(p, dict):
            continue
        if int(p.get("product_type") or 0) == GEM_PACK:
            p["third_product_id"] = GEM_PACK_MARK + str(p["id"])
        else:
            p["gem"] = str(price(p))
    return out


def _find(pid, now=None):
    pid = str(pid or "")
    pid = _catalog()[1].get(pid, pid)
    available = products(now)
    found = available.get(pid)
    return found or next((p for p in available.values() if p.get("third_product_id") == pid), None)


def _supply(product):
    if not config._CN_CLIENT:
        return False
    row = _point_mall().get(int(product["id"]), {})
    return (int(row.get("classification_id") or 0) == 2000
            and int(product.get("product_type") or 0) in (GEM_PACK, DAILY)
            and int(row.get("type") or 0) == int(product["product_type"]))


def price(product):
    if _supply(product):
        return 0
    if int(product.get("product_type") or 0) == GEM_PACK:
        return 0
    row = _point_mall().get(int(product["id"]), {})
    prize = quests.prizes().get(int(row.get("prize_id") or 0), {})
    holds = int(prize.get("gem") or 0) + int(prize.get("gem_pay") or 0)
    if row.get("month_card_type") == "monthlycard1":
        holds += int(row.get("gem") or 0) * CARD_DAYS
    return max(int(product.get("gem") or 0), holds)


def resource_price(product):
    """Resource costs for legacy packs outside the free CN supply shelf."""
    if _supply(product) or int(product.get("product_type") or 0) != GEM_PACK:
        return {}
    gems = int(_point_mall().get(int(product["id"]), {}).get("gem") or product.get("gem") or 0)
    return {res: -(-gems * n // (4 * 480)) for res, n in RES_PER_480_GEMS.items()}


def _day(now):
    from .account import _shop_day
    return _shop_day(now)


def _bought(state):
    return state.setdefault("_paid_bought", {})


def _same_day(record, now):
    # Older records used the EN cutoff. The purchase timestamp, when
    # available, is independent of the server-day convention.
    day = _day(record["last"]) if record.get("last") else record["day"]
    return day == _day(now)


def _count(state, product, now):
    family = _catalog()[2].get(str(product["id"]))
    if family:
        return sum(int(state.get("_paid_bought", {}).get(pid, {}).get("n") or 0) for pid in family)
    rec = _bought(state).get(str(product["id"]))
    if not rec:
        return 0
    if int(product.get("product_type") or 0) == DAILY and not _same_day(rec, now):
        return 0
    return rec["n"]


def _gem_receipt(ui, awarded, replayed=False):
    return json.dumps({
        "gem_buy": 1, "gem": int(ui["gem"]), "cost": 0,
        "gems_awarded": awarded, "replayed": int(replayed),
        "resources": {r: int(ui[r]) for r in RESOURCES},
    })


def buy(state, body, now=None, request_id=""):
    """Settle Mall/ifAble and return plain JSON for the client patch.

    The native form's req_id identifies a supply claim across retries. Keep each receipt
    with the wallet so a retry returns the current balances without settling the purchase again.
    """
    now = int(now or time.time())
    product = _find((body or {}).get("product_id"), now)
    if product is None:
        return json.dumps({"gem_buy": 0, "reason": "This item isn't on sale offline."})
    kind = int(product.get("product_type") or 0)
    row = _point_mall().get(int(product["id"]), {})
    ui = state["user_info"]
    gem_pack = kind == GEM_PACK
    daily_supply = kind == DAILY and _supply(product)
    direct = gem_pack or daily_supply
    request_id = str(request_id or "")
    track_request = direct and 0 < len(request_id) <= 32 and request_id.isascii() and request_id.isdecimal()
    receipts = state.get("_paid_gem_receipts") or {}
    if track_request and request_id in receipts:
        if receipts[request_id] != str(product["id"]):
            return json.dumps({"gem_buy": 0, "reason": "This purchase request was already used."})
        return _gem_receipt(ui, 0, replayed=True)
    count = _count(state, product, now)
    quota = int(row.get("quota_num") or 0)
    if quota and count >= quota:
        return json.dumps({"gem_buy": 0, "reason": "Already bought" + (" today." if kind == DAILY else ".")})
    if not (int(product.get("sale_starttime") or 0) <= now < int(product.get("sale_endtime") or 2**31)):
        return json.dumps({"gem_buy": 0, "reason": "This item isn't on sale now."})
    cost = price(product)
    if int(ui.get("gem") or 0) < cost:
        return json.dumps({"gem_buy": 0, "reason": f"Not enough gems: this costs {cost}."})
    if config._CN_CLIENT and kind == BATTLE_PASS:
        error = _check_pass(state, product, now)
        if error:
            return json.dumps({"gem_buy": 0, "reason": error}, ensure_ascii=False)
    res_cost = resource_price(product)
    short = [RES_NAMES[r] for r, n in res_cost.items() if int(ui.get(r) or 0) < n]
    if short:
        need = ", ".join(f"{n} {RES_NAMES[r]}" for r, n in res_cost.items())
        return json.dumps({"gem_buy": 0, "reason": f"Not enough {' and '.join(short)}: this costs {need}."})
    if daily_supply:
        prize = quests.prizes().get(int(row.get("prize_id") or 0))
        if not prize or not quests._reward(prize):
            return json.dumps({"gem_buy": 0, "reason": "Missing supply reward."})
    awarded = 0
    if gem_pack:
        regular = int(row.get("gem") or product.get("gem") or 0)
        if regular <= 0:
            return json.dumps({"gem_buy": 0, "reason": "This gem pack is missing its reward configuration."})
        awarded = int(row.get("double_gem") or regular) if count == 0 else regular
    for r, n in res_cost.items():
        ui[r] = str(int(ui.get(r) or 0) - n)
    ui["gem"] = str(int(ui.get("gem") or 0) - cost + awarded)
    rec = _bought(state).get(str(product["id"]))
    if rec is None or (kind == DAILY and not _same_day(rec, now)):
        rec = {"n": 0, "day": _day(now)}
    rec.update(n=rec["n"] + 1, day=_day(now), last=now)
    _bought(state)[str(product["id"])] = rec
    if direct and track_request:
        receipts[request_id] = str(product["id"])
        state["_paid_gem_receipts"] = receipts
    if daily_supply:
        initial = int(ui["gem"])
        package = quests.grant(state, quests._reward(prize))
        receipt = json.loads(_gem_receipt(ui, int(ui["gem"]) - initial))
        receipt["supply_gifts"] = {
            pair.split("-", 1)[0]: next(int(g["number"]) for g in state["gift_with_user_info"]
                                       if str(g["item_id"]) == pair.split("-", 1)[0])
            for pair in str(package.get("gift") or "").split(",") if "-" in pair
        }
        return json.dumps(receipt)
    if gem_pack:
        return _gem_receipt(ui, awarded)
    if kind == MONTHLY_CARD and row.get("month_card_type"):
        card = row["month_card_type"]
        end = max(int(ui.get(f"{card}_end_time") or 0), now)
        ui[f"{card}_end_time"] = str(end + CARD_DAYS * 86400)
        card_mails(state, now)
    elif kind == BATTLE_PASS and int(row.get("prize_id") or 0):
        from . import squads
        prize = quests.prizes().get(int(row["prize_id"]), {})
        package = quests._reward(prize)
        mailed = False
        if config._CN_CLIENT:
            _, tier = _pass_offers(now)[1][str(product["id"])]
            extra = _pass_extra(tier)
            coins = int(squads._item(state, "41")["number"])
            if coins + extra[0][2] > 300000:
                # Leave a full wallet alone and let the player collect the coins later.
                quests.send_mail(state, MAIL_PAY_PACKAGE, product["id"], "前线协议追加采购币",
                                 {"item_ids": f"41-{extra[0][2]}"}, now)
                extra, mailed = extra[1:], True
            package = quests._merge([package, {"item_ids": ",".join(f"{key}-{n}" for key,_,n in extra)}])
        quests.grant(state, package)
        ids = [x.partition("-")[0] for x in str(package.get("item_ids") or "").split(",") if x.strip()]
        items = {i: int(squads._item(state, i)["number"]) for i in ids}
        receipt = {"gem_buy": 1, "gem": int(ui["gem"]), "cost": cost, "items": items}
        if mailed:
            receipt["mailed"] = 1
        return json.dumps(receipt)
    elif int(row.get("prize_id") or 0):
        quests._prize_mail(state, MAIL_PAY_PACKAGE, product["id"], product.get("title") or "", row["prize_id"])
        return json.dumps({"gem_buy": 1, "gem": int(ui["gem"]), "cost": cost, "mailed": 1})
    return json.dumps({"gem_buy": 1, "gem": int(ui["gem"]), "cost": cost})


def card_mails(state, now=None):
    """The Monthly Gems Card's gems for today, once a day while it lasts (last_monthlycard1_recover_time)."""
    now = int(now or time.time())
    ui = state["user_info"]
    for card, row in _cards().items():
        if int(ui.get(f"{card}_end_time") or 0) <= now or not int(row.get("gem") or 0):
            continue
        if _day(int(ui.get(f"last_{card}_recover_time") or 0)) == _day(now):
            continue
        ui[f"last_{card}_recover_time"] = str(now)
        quests.send_mail(state, MAIL_PAY_PACKAGE, row["id"], "钻石月卡" if config._CN_CLIENT else "Monthly Gems Card", {"gem": int(row["gem"])}, now)


def _cards():
    """{card type: the point_mall row of a card on sale} for cards that give gems daily."""
    out = {}
    for p in products().values():
        row = _point_mall().get(int(p["id"]), {})
        if int(row.get("type") or 0) == MONTHLY_CARD and row.get("month_card_type"):
            out.setdefault(row["month_card_type"], row)
    return out


def claimed_pack_ids(state, original):
    """Project the pack history for client display without modifying the saved user record."""
    if not config._CN_CLIENT:
        return original
    available = products()
    extra = [str(pid) for pid, rec in (state.get("_paid_bought") or {}).items()
             if int(rec.get("n") or 0) > 0 and str(pid) in available
             and int(available[str(pid)]["product_type"]) == GEM_PACK and _supply(available[str(pid)])]
    if not extra:
        return original
    ids = [x.strip() for x in str(original or "").split(",") if x.strip() not in ("", "0")]
    return ",".join(dict.fromkeys(ids + extra))


def quota_rows(state, now=None):
    """Paid goods bought, as Mall/staticTables pointmall_quota rows ({user_id, product_id, buy_count, last_buy_time})."""
    now = int(now or time.time())
    uid = str(state["user_info"].get("user_id", ""))
    out = {}
    aliases = _catalog()[1]
    available = products(now)
    for old_pid, rec in _bought(state).items():
        pid = aliases.get(old_pid, old_pid)
        product = available.get(pid)
        n = _count(state, product, now) if product else 0
        if n:
            last = max(int(rec.get("last") or 0), int(out.get(pid, {}).get("last_buy_time") or 0))
            out[pid] = {"user_id": uid, "product_id": pid, "buy_count": str(n), "last_buy_time": str(last)}
    return out
