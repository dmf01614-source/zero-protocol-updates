"""Manual checks use the same signed channel as the automatic startup check."""
import asyncio
import time
from aiohttp import web
from . import config
from .save_guard import checked_path

VERSION = "1.0.13"
HISTORY = [
 {
  "version": "1.0.13",
  "date": "2026-12-20",
  "title": "修复妖精技能训练断线、重复结算和自选箱奖励丢失",
  "items": [
   "修复增援、空降、照明等 14 种妖精提交技能训练时可能断开连接的问题。研发和妖精详情两个入口均已验证，连升、重登续训和快速完成可正常使用。",
   "修复部分融合势力首领的支援技能无法训练、重装小队升星计时异常等问题。训练和芯片开发会核对所需材料、目标和槽位。",
   "修复重复请求可能造成的重复扣费、重复发奖、阵容交换后又换回，以及防御演习多推进一波的问题。",
   "修复部分自选箱开启后融合单位或载具部件未入库的问题。自选奖励会核对箱内选项和数量。",
   "修复资源不足时仍可兑换载具能源、解锁咖啡厅内容或使用核心恢复人形的问题，补充探索出发、拆解和强化材料检查。",
   "修复妖精拆解任务进度统计错误，以及无效的科技节点和人形回忆章节可能写入存档的问题。"
  ]
 },
 {
  "version": "1.0.12",
  "date": "2026-12-20",
  "title": "修复设施升级、妖精经验书和重装解锁，调整装备校准概率",
  "items": [
   "情报中心的监听站、记录仪和综合室内训练场可以直接点设施正面进入。修复部分设施升级后仍沿用旧等级位置的问题。旧存档登录时会校正残留的旧版默认位置。",
   "修复给妖精赠送作战报告书时断开连接的问题。单本和批量赠送都会保存等级与经验，重复请求不会重复扣书，也不会误计入人形专属任务。",
   "修复重装小队提交数据达到 500/500 后仍未解锁的问题。已有满进度的小队会在登录时补解锁，无需再次提交数据。",
   "修复收归行动中成功收归首领后重置分区，界面显示剩余目标全部为零的问题。重置后会立即显示补充后的目标。",
   "每次装备校准有 80% 的概率让整件装备的所有可校准属性同时达到满值。"
  ]
 },
 {
  "version": "1.0.11",
  "date": "2026-12-20",
  "title": "修复收归行动首次轰炸断线和特别援助解锁",
  "items": [
   "修复「斯氏联合基地」首次试用火神重工时，确认轰炸后断开连接的问题。免费试用按界面显示结算 4 次，任务进度也计 4 次，不消耗脉冲或委托券。",
   "在收归行动教学中确认跳过后，三段教学一并结束，回到大厅或再次进入收归行动时不再重复提示。",
   "修复领取作战特别援助后，装备强化和校准仍为灰色的问题。旧存档登录时会补齐援助范围内已通关但缺失的评价，保留已有评价、勋章和奖励。两项功能仍需指挥官达到 12 级，并分别通关夜战 1-4 和 2-4。",
   "作战特别援助页面会标出「已生效」的档位。重新登录后无需重复订购。"
  ]
 },
 {
  "version": "1.0.10",
  "date": "2026-12-20",
  "title": "修复新手邮件跳级和重装小队数据折算",
  "items": [
   "好友与兵棋的离线奖励合并为一封邮件，保留物品、资源和家具。领取这封信及由它触发的资源、家具成就不再额外增加指挥官经验。正常游玩所得的经验照常发放，已有等级不回退。",
   "修复重装小队解锁、晋升和迭代时中枢数据折算错误。每份中枢数据按 50 点计算，纯净样本仍为每份 1 点。",
   "修改器中的「战棋行动点免扣除」改名为「战棋无限步数（行动点免扣除）」，保留原开关状态。",
   "一并提供双源下载重试和更详细的更新失败提示。已经开启自动更新的玩家重开 GM 即可获取本次玩法修复。要升级更新器本身，请运行一次本版「安装自动更新.cmd」。"
  ]
 },
 {
  "version": "1.0.9",
  "date": "2026-12-19",
  "title": "加固双源自动更新与失败诊断",
  "items": [
   "修复自动更新检查与下载绑死单一来源的问题：即使在主源暂未同步时从 GitHub 查到新版，下载阶段仍会优先尝试腾讯 CNB 再回退 GitHub，并放宽腾讯云 COS 跳转白名单。",
   "细化更新失败原因：status.txt 与 GM「检查更新」弹窗现在会区分显示连接超时、HTTP 状态码、体积不符或哈希校验失败，不再笼统提示「下载未完成或校验失败」。",
   "已启用旧版自动更新的玩家可通过自动更新直接拿到 GM 诊断增强；如需将更新器本身升级为新版双源下载与重试策略，请退出游戏和 GM 后运行一次本版「安装自动更新.cmd」。"
  ]
 },
 {
  "version": "1.0.8",
  "date": "2026-12-19",
  "title": "修复火神重工首次试用断线",
  "items": [
   "修复收归行动「斯氏联合基地」首次火神重工 4 连试用请求被拒绝的问题。",
   "试用会按正常收归流程结算，不扣委托或脉冲次数。同一份试用可结算一次，重试和重登不会重复发奖。"
  ]
 },
 {
  "version": "1.0.7",
  "date": "2026-12-19",
  "title": "好友任务奖励改为合并邮件",
  "items": [
   "离线版无法进行好友互动。原本逐项发放的好友任务和成就奖励合并到邮箱的一封「好友任务奖励汇总」。",
   "邮件只包含尚未领取的奖励。更新后首次登录可在邮箱一次领取，其他任务和签到照常。",
   "旧版更新器仍通过 GitHub 检查。运行本版安装脚本一次即可改为优先使用腾讯 CNB。"
  ]
 },
 {
  "version": "1.0.6",
  "date": "2026-12-19",
  "title": "编成任务、作战特别援助与收归引导",
  "items": [
   "修复「首次5员到齐」、第二梯队和指定阵容的进度。补齐生涯、成就、日常、周常和回归任务的结算，校正关卡目标及灰域占点。",
   "纠正装备支援奖励的数量，按表发放已校准装备、指定等级和扩编数的人形及妖精。已经领取的奖励不会再次发放。",
   "作战特别援助按行动级、计划级、战略级开放对应章节。计划级及以上跳过会挡住收归入口的三步引导，防止延迟上报回写旧进度。",
   "离线版没有参与入口的任务自动完成。能正常游玩的任务仍需达成条件。少数超出收录数量的收藏档位在集齐现有内容后完成。",
   "新版安装器优先使用腾讯 CNB，连接失败时改用 GitHub。原安装器继续使用 GitHub。如需切换，请退出游戏和 GM 后运行一次新版安装自动更新脚本。"
  ]
 },
 {
  "version": "1.0.5",
  "date": "2026-12-19",
  "title": "战役解锁与旧进度修复",
  "items": [
   "修复普通 1-6 胜利后第二章未开放的问题，并补全后续章节、紧急、夜战与第 0 章入口。跳过新手引导仍可正常推进。",
   "已经通关的指挥官下次登录时会补开符合条件的入口，保留原有战绩与奖励。",
   "修复「失温症」「魔方行动+」「深层映射」跨章衔接，补齐「塌缩点」隐藏关的个人击杀计数和「慢休克」奖励关的难度条件。",
   "阻止过期联动的跳关请求改写进度。屏蔽两条没有可用地图的占位记录。"
  ]
 },
 {
  "version": "1.0.4",
  "date": "2026-12-19",
  "title": "修复免费商城调整数量时闪退",
  "items": [
   "修复开启「商城钻石免扣除」后，在人形床位、誓约之证等商品的购买框中点加号或减号可能导致游戏闪退的问题。",
   "免费模式下可以正常调整数量，仍受库存、限购和扩容上限约束。关闭免费后按原价结算。"
  ]
 },
 {
  "version": "1.0.3",
  "date": "2026-12-18",
  "title": "GM 增加更新日志",
  "items": [
   "打开右下角「检查更新」，点「更新日志」即可查看历次改动。",
   "升级成功后，开机动画结束时自动显示本次更新。同一版本只提示一次。",
   "历史记录已保存在本机，离线也能查看。GitHub 和百度网盘补丁内均附有「更新日志.txt」。"
  ]
 },
 {
  "version": "1.0.2",
  "date": "2026-12-18",
  "title": "前线协议、商城与红玉语音",
  "items": [
   "修复前线协议的购买入口和钻石标价，移除加载失败的宣传海报。陆运加赠 500 采购币、5 张快速训练契约和 1 张誓约之证，空运加赠双份，升级空运补齐差额。",
   "修复装扮礼包右侧分类滚动时回跳，以及新号三封欢迎邮件互相影响未读提示的问题。",
   "再次调高红玉日语语音的音量，保留 03 原版誓约录音。修正「绯星之约」首日头像取景。",
   "GM 增加 GitHub 网络提示和百度网盘离线安装指引。"
  ]
 },
 {
  "version": "1.0.1",
  "date": "2026-12-18",
  "title": "装扮常驻与手动检查",
  "items": [
   "GM 右下角增加「检查更新」，可查看版本、暂停或恢复自动更新。",
   "可购买的装扮取消排期，保留原价及购买限制。汉阳造 88 式「心塑之形」和「致群星」各 2450 钻石，购买后从邮件领取。",
   "格林娜的好感度气泡每天最多互动 5 次，北京时间零点重置，重新登录不会刷新。",
   "调高红玉 37 段日语语音的音量，同步游戏和 GM 试听。"
  ]
 },
 {
  "version": "1.0.0",
  "date": "2026-12-18",
  "title": "私服自动更新上线",
  "items": [
   "启动 GM 时检查私服更新，验证签名后安装。保留玩家存档、自定义立绘和个人设置。",
   "游戏设置增加「教学助手」开关，修复编成引导点击失效、重复提示和好友教学红点问题。",
   "统一红玉语音音量。合并「誓约」与「缔约」，戴戒指时播放 03 原版录音，保留「誓约后」。"
  ]
 }
]


def _history(ack=None):
    """Read local notes even when there is no network. Persist per installation, not per browser session."""
    state = _status()
    result = dict(entries=HISTORY, current=None, pending=False)
    if state["installed"]:
        import zero_update as update
        try:
            version = update.read(update.STATE)["version"]
            number = update.ver(version)
            result["current"] = version
            if version == VERSION and not update.PENDING.exists() and HISTORY and HISTORY[0]["version"] == version:
                marker = update.safe(update.CACHE / "changelog-seen.json")
                try:
                    seen = update.ver(update.read(marker)["version"]) if marker.is_file() else ()
                except (ValueError, TypeError, KeyError):
                    seen = ()
                if ack == version:
                    if seen < number:
                        update.atomic(marker, update.raw({"version": version}))
                    return {"ok": True}
                result["pending"] = seen < number
        except (OSError, ValueError, TypeError, KeyError, RuntimeError):
            pass
    if ack is not None:
        raise web.HTTPConflict()
    return result


def _last_status(folder):
    try:
        sf = folder / "status.txt"
        if sf.is_file():
            lines = [x.strip() for x in sf.read_text("utf-8-sig", errors="replace").splitlines() if x.strip()]
            if lines:
                return lines[-1][:240]
    except OSError:
        pass
    return None


def _status():
    root = config.ROOT
    folder = checked_path(root / "zero-updates")
    installed = (root / "zero_update.py").is_file() and (folder / "installed.json").is_file()
    return dict(current=VERSION, installed=installed, automatic=installed and not (folder / "disabled.txt").exists(),
                latest=None, checked=time.strftime("%Y-%m-%d %H:%M:%S"), last_status=_last_status(folder))


def _check():
    state = _status()
    if not state["installed"]:
        return dict(state, status="missing")
    import zero_update as update
    try:
        current = update.read(update.STATE)["version"]
        update.ver(current)
        state["current"] = current
        info = update.latest()
        latest = info["version"]
        comparison = update.ver(latest) > update.ver(current)
        state.update(latest=latest, status="available" if comparison else "current",
                     size=info["size"], checked=time.strftime("%Y-%m-%d %H:%M:%S"))
    except (OSError, ValueError, TypeError, KeyError, RuntimeError) as exc:
        state.update(status="unavailable", error=str(exc)[:200])
    return state


def attach(app):
    gate = asyncio.Lock()

    async def route(req):
        if req.headers.get("X-Griffin-Request") != "1":
            raise web.HTTPForbidden()
        if req.content_type != "application/json" or req.content_length is None or req.content_length > 64:
            raise web.HTTPBadRequest()
        obj = await req.json()
        if obj == {"action":"history"}:
            return web.json_response(_history())
        if obj == {"action":"seen", "version":VERSION}:
            return web.json_response(_history(VERSION))
        if obj not in ({"action":"check"}, {"action":"resume"}, {"action":"pause"}):
            raise web.HTTPBadRequest()
        if gate.locked():
            return web.json_response({"status":"busy"}, status=409)
        async with gate:
            if obj["action"] == "check":
                result = await asyncio.to_thread(_check)
            else:
                if not _status()["installed"]:
                    raise web.HTTPConflict()
                import zero_update as update
                if obj["action"] == "pause":
                    update.atomic(update.OFF, b"1")
                else:
                    update.safe(update.OFF).unlink(missing_ok=True)
                result = _status()
        return web.json_response(result)
    app.router.add_post("/api/zero-update", route)
