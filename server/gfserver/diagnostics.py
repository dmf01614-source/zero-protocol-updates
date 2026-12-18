"""Local diagnostics. Export derived events only, never raw logs or account data."""
import asyncio
import base64
import collections
import datetime
import io
import json
import re
import threading
import time
import traceback
import zipfile
from pathlib import Path

from aiohttp import web
from . import config
from .diagnostic_log import append
from .save_guard import BusyError, checked_path

LABEL = {'info':'正常', 'warn':'警告', 'error':'异常', 'crash':'崩溃'}
MODULES = ('服务端','客户端','GM','构建')
PAGES = {'hub':'账号与修改器','mod':'存档修改器','art':'立绘修改','oc':'原创人形','adv':'活动与高级'}
OPS = {'account':'账号管理','settings':'保存设置','event':'活动设置','preview':'预览修改','commit':'应用修改',
       'theme':'切换主题','startup-mode':'开机动画','art-apply':'应用立绘','art-restore':'还原立绘',
       'art-recover':'恢复立绘','launch':'启动游戏','stop':'停止游戏','workshop':'人形工坊',
       'reset-sign':'重置签到','battle':'战斗操作','victory':'战斗结算','frame-default':'取景设置',
       'apply':'应用小人','undo':'还原小人','import':'导入小人','voice-save':'保存配音及台词',
       'voice-info':'打开配音窗口','voice-sample':'试听语音','status':'状态检查'}
STAMP = re.compile(r'(\d{4}-\d\d-\d\d[ T]\d\d:\d\d:\d\d)')
ERROR = re.compile(r'\b([A-Za-z_][A-Za-z_0-9]{0,64}(?:Exception|Error|Fault))\b')
ROUTE = re.compile(r'^(?:UNHANDLED )?([a-zA-Z][a-zA-Z0-9_]{0,38}/[a-zA-Z][a-zA-Z0-9_]{0,60})(?:\s|:|$)')
STACK = re.compile(r'File "[^"]*?([A-Za-z_][A-Za-z0-9_]{0,55}\.py)", line (\d{1,6})(?:, in ([A-Za-z_][A-Za-z0-9_]{0,64}))?')
CS = re.compile(r'^\s*(?:at )?([A-Za-z_][a-zA-Z0-9_.$:+<>`]{2,127})\s*\(')
GM_FILES = {'terminal.js','framing.js','workshop.js','original.js','owned.js','boot.js','factions.js','departure.js','diagnostics.js','voice-editor.js'}
_limit = threading.RLock()
_cache = {}
CLOCK = '%Y-%m-%d %H:%M:%S'

def _clock(t):
    return time.strftime(CLOCK, time.localtime(t))

def _time(line):
    m = STAMP.search(line[:48])
    if m:
        try:
            return int(datetime.datetime.fromisoformat(m[1]).timestamp())
        except (ValueError, OSError, OverflowError):
            pass

def _frame(line):
    p = STACK.search(line)
    if p:
        return p[1]+':'+p[2]+(' · '+p[3] if p[3] else '')
    p = CS.match(line)
    if p and '.' in p[1]:
        return p[1]

def _trace(lines):
    frames = []
    kind = ''
    for line in lines:
        hit = ERROR.search(line[:450])
        if hit and not kind:
            kind = hit[1]
        location = _frame(line[:480])
        if location and location not in frames:
            frames.append(location)
    return kind, frames[-10:]

def _gm(op, level='info', frames=()):
    try:
        row = [int(time.time()), op, level, list(frames)]
        append(config.LOG_DIR/'gm-actions.jsonl', json.dumps(row,ensure_ascii=False)+'\n',500_000)
    except Exception:
        pass

@web.middleware
async def audit(request, handler):
    action = request.match_info.get('action') or request.match_info.get('op')
    if not (request.path.startswith('/api/') or request.path.startswith('/oc/')):
        return await handler(request)
    op = action if action in OPS else 'other'
    try:
        response = await handler(request)
    except web.HTTPException:
        raise
    except Exception as exc:
        from .save_versions import SaveError
        frames = [Path(x.filename).name+':'+str(x.lineno) for x in traceback.extract_tb(exc.__traceback__, limit=7)]
        _gm(op,'warn' if isinstance(exc,(ValueError,SaveError,BusyError)) else 'error',[type(exc).__name__]+frames)
        raise
    if request.method=='POST' and op in OPS and op!='voice-sample':
        _gm(op,'info' if response.status<400 else 'error')
    return response

def _record(row):
    try:
        stamp, key, severity, stack = row
        if type(stamp) is not int or not 0 < stamp <= time.time()+300 or severity not in LABEL:
            return
        if key in OPS: title = OPS[key]
        elif key in PAGES: title = '打开'+PAGES[key]
        elif key in ('js','other'): title='GM 页面异常' if key=='js' else 'GM 操作'
        else: return
        safe = [s for s in stack[:8] if isinstance(s,str) and re.fullmatch(r'(?:[A-Za-z_]\w{0,50}(?:Error|Exception)|[a-zA-Z_][\w-]{0,48}\.(?:js|py):\d{1,7})',s)]
        return stamp, severity, title, safe
    except (ValueError,TypeError,KeyError):
        pass

def _parse(name, data, stamp):
    rows = []
    def add(t,level,text,stack=None,operation=False):
        rows.append(dict(time=t or stamp,estimated=not bool(t),level=level,text=text,stack=stack or [],action=operation))
    if name in ('client_crash.log','server_errors.log'):
        for record in re.split(r'(?m)^===== ',data)[1:][-140:]:
            lines = record.splitlines()
            if not lines:continue
            t = _time(lines[0])
            err, frames = _trace(lines[1:])
            client = name.startswith('client')
            func = ROUTE.match(lines[0][19:].lstrip())
            desc = '客户端上报异常' if client else (func[1] if func else '服务端异常')
            fatal = bool(re.search(r'(?i)fatal error|crash!!!|access violation|crash dump',record))
            add(t,'crash' if fatal else 'error',desc+(' · '+err if err else ''),frames)
    elif name=='gm-actions.jsonl':
        for line in data.splitlines():
            try: row = _record(json.loads(line))
            except (ValueError, TypeError,RecursionError): continue
            if row: add(*row,operation=True)
    elif name=='unhandled.jsonl':
        for line in data.splitlines():
            try:
                obj = json.loads(line)
                m = ROUTE.fullmatch(obj.get('function','')); t = int(obj.get('t',0))
                if m and 0<t<=time.time()+300:add(t,'warn','未处理接口 · '+m[1])
            except (TypeError,ValueError,AttributeError,RecursionError,OverflowError):
                pass
    elif name=='launch-focus.log':
        for line in data.splitlines():
            m = re.search(r'phase=(\w+)',line)
            if m:add(_time(line),'info' if m[1]=='ready' else 'warn',{'ready':'游戏窗口就绪','manual':'需手动切换窗口','timeout':'等待窗口超时','exited':'客户端已退出'}.get(m[1],'游戏窗口未就绪'),operation=True)
    elif name=='server.log':
        for line in data.splitlines():
            m = re.match(r'^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d(?:[.,]\d+)? (DEBUG|INFO|WARNING|ERROR|CRITICAL) (.*)',line[:480])
            if not m:continue
            lvl,rest=m.groups()
            route=ROUTE.match(rest)
            if rest.startswith('UNHANDLED '):continue
            level={'ERROR':'error','WARNING':'warn','CRITICAL':'crash'}.get(lvl,'info')
            if route:
                if rest.endswith(' -> error'):level='error'
                if route[1] in ('Index/heartBeat','Index/ifNewMail') and level=='info':continue
                add(_time(line),level,route[1],operation=True)
            else:
                known=next((v for k,v in (('server/proxy on','本地服务就绪'),('server stopped','本地服务已停止'),('launching ','正在启动客户端'),('transit ','读取服务器列表'),('blocked ','已阻止外部请求'),('mods:','已加载模组')) if rest.startswith(k)),None)
                if known or level!='info':add(_time(line),level,known or '服务端'+LABEL[level])
    else:
        builder = name=='terminal-build.log'
        lines=data.splitlines()
        for i,line in enumerate(lines):
            s=line[:500]
            kind=ERROR.search(s)
            if re.search(r'crash!!!|fatal error|access violation|crash dump',s,re.I):
                level,title='crash','检测到崩溃标记'
            elif kind or re.search(r'\b(error|exception|failed to load|failed to open|missing script|assertion failed|luaexception)\b',s,re.I):
                level,title='error',kind[1] if kind else ('构建错误' if builder else '客户端错误')
                if 'failed to load' in s.lower():title='资源加载失败'
            elif re.search(r'\b(warning|warn)\b',s,re.I):
                level,title='warn','构建警告' if builder else '客户端警告'
            elif s.startswith(('Initialize engine version','Mono path','[Subsystems]','data_version ','mods: ','  game copy: ')):
                level,title='info','构建资源' if builder else '加载运行环境'
            else:continue
            _,frames=_trace(lines[i+1:i+10]) if level in ('error','crash') else ('',[])
            add(_time(s),level,title,frames)
        if data.strip() and not rows:add(None,'info','已写入构建记录' if builder else '客户端已有运行记录')
    return rows[-240:]


def _events(path, module, filename):
    path = checked_path(path, writable=True)
    stat=path.stat()
    key=(stat.st_mtime_ns,stat.st_size,stat.st_ino)
    if path not in _cache or _cache[path][0]!=key:
        with path.open('rb') as stream:
            pos=max(0,stat.st_size-384000)
            stream.seek(pos)
            raw=stream.read(384000)
        if pos:raw=raw.partition(b'\n')[2]
        events=_parse(filename,raw.decode('utf8','replace'),int(stat.st_mtime))
        for index,row in enumerate(events):
            row.update(module=module,source=path.name,seq=index)
        _cache[path]=(key,events)
    return _cache[path][1]

def snapshot(minutes=0):
    if type(minutes) is not int or minutes not in (0,15,60,1440):raise ValueError('时间选项无效')
    items=[];unavailable=[];count=0
    with _limit:
        for module, names in (('服务端',['server.log','server_errors.log','unhandled.jsonl']),
                              ('客户端',['unity-player.log','client_crash.log','launch-focus.log']),
                              ('GM',['gm-actions.jsonl']),('构建',['terminal-build.log'])):
            for name in names:
                folder=config.ROOT/'build' if module=='构建' else config.LOG_DIR
                for ext in ('.1',''):
                    try:
                        items.extend(_events(folder/(name+ext),module,name))
                        count+=1
                    except FileNotFoundError:pass
                    except (OSError, BusyError, ValueError):unavailable.append(name+ext)
    now=int(time.time())
    if minutes:items=[e for e in items if e['time']>=now-minutes*60]
    items=sorted(reversed(items),key=lambda e:e['time'],reverse=True)
    return dict(events=items,unavailable=unavailable,files=count,now=now,minutes=minutes,
                counts={k:sum(1 for e in items if e['level']==k) for k in LABEL})

def _text(v):
    if not isinstance(v,str) or len(v)>1500:raise ValueError('每栏限 1500 字')
    v=re.sub(r'[\x00-\x09\x0b-\x1f\x7f]','',v)
    for rule in (
        r'(?i)(?:[a-z]:[\\/]|\\\\|/(?:users|home|mnt|var|tmp)/|(?:https?|file)://)[^\n]+',
        r'(?i)(?:uid|user[_ -]?id|open[_ -]?id|account|token|bearer|authorization|cookie|session|password|sign(?:code)?|api[_ -]?key|secret|玩家编号|账号|帐号|密钥|密码|令牌|用户名|手机号)[^\n]*',
        r'[\w.+-]+@[\w.-]+',r'\b(?:\d{1,3}\.){3}\d{1,3}\b',r'(?<![0-9])[0-9]{6,}',r'[A-Za-z0-9_+=-]{24,}'):
        v=re.sub(rule,'[已隐藏]',v)
    return v.strip()

def _picture(value):
    if not value:return None
    if not isinstance(value,str) or len(value)>7000000:raise ValueError('截图过大')
    try:
        from PIL import Image
        raw=base64.b64decode(value,validate=True)
        if len(raw)>5*1024**2:raise ValueError
        with Image.open(io.BytesIO(raw),formats=['JPEG','PNG']) as image:
            if image.width*image.height>12500000:raise ValueError
            pixel=image.convert('RGB')
            pixel.info.clear()
            out=io.BytesIO()
            pixel.save(out,format='JPEG',quality=92)
            return out.getvalue()
    except Exception:
        raise ValueError('截图需为 5 MB 内的 PNG 或 JPG，最多 1250 万像素。') from None

def line(r):
    return '{}{}  [{}] [{}] {}  ({})'.format('约 ' if r['estimated'] else '',_clock(r['time']),
        r['module'],LABEL[r['level']],r['text'],r['source'])

def report(body,theme):
    title=_text(body.get('description',''))
    steps=_text(body.get('steps',''))
    picture=_picture(body.get('shot'))
    current=snapshot(body.get('minutes',0))
    events=current['events']; now=current['now']
    meta={'项目':'少女前线：零号协议','GM':'格里芬GM','客户端':config.CLIENT_VERSION,
          '数据版本':config.DATA_VERSION,'资源版本':config.AB_VERSION,'主题':theme,
          '生成时间':_clock(now),'时间范围（分钟，0 为全部近期）':current['minutes']}
    errors=[e for e in events if e['level'] in ('crash','error')]
    actions=[e for e in events if e['action']]
    focus=next((r for r in errors if r['level']=='crash'),errors[0] if errors else None)
    summary=['少女前线：零号协议  /  诊断报告',_clock(now),'客户端 '+str(config.CLIENT_VERSION),
        '数据版本 '+str(config.DATA_VERSION),'  '.join(LABEL[k]+' '+str(v) for k,v in current['counts'].items()),
        '仅统计近期日志。带“约”的时间取自日志文件修改时间。']
    if focus:
        repeated=sum(r['text']==focus['text'] and r['module']==focus['module'] for r in errors)
        summary+=['优先检查  '+line(focus),'同类记录  '+str(repeated),'调用位置  '+(' → '.join(focus['stack']) or '日志未提供')]
        last=next((e for e in actions if e['time']<=focus['time'] and e['level']=='info'),None)
        if last:summary+=['此前记录的操作  '+line(last)]
    else:summary+=['本次范围内没有发现明确异常。请结合玩家描述排查。']
    if current['unavailable']:summary+=['读取受限  '+', '.join(current['unavailable'])]
    if title:summary+=['','玩家描述',title]
    summary+=['','最近异常']+[line(e) for e in errors[:12]]
    z=io.BytesIO()
    with zipfile.ZipFile(z,'w',compression=zipfile.ZIP_DEFLATED) as a:
        def write(name,content):
            a.writestr(name,content.encode('utf8') if isinstance(content,str) else content)
        write('诊断摘要.txt','\n'.join(summary))
        write('版本信息.json',json.dumps(meta,ensure_ascii=False,indent=2))
        write('玩家问题描述.txt','发生了什么\n'+(title or '未填写')+'\n\n复现步骤\n'+(steps or '未填写'))
        write('最近操作记录.json',json.dumps([{'时间':_clock(e['time']),'模块':e['module'],'事件':e['text'],'状态':LABEL[e['level']]}for e in actions[:100]],ensure_ascii=False,indent=2))
        for name,modules in [('服务器日志',('服务端',)),('客户端日志',('客户端',)),('GM及构建日志',('GM','构建'))]:
            write(name+'.log','\n'.join(line(r) for r in events if r['module'] in modules) or '无匹配记录')
        write('异常堆栈.log','\n\n'.join(line(r)+'\n'+'\n'.join(r['stack']) for r in errors) or '无匹配记录')
        if picture:write('玩家截图.jpg',picture)
    return z.getvalue()

def attach(app,theme):
    from . import zero_check
    zero_check.attach(app)
    gate=asyncio.Semaphore(1)
    async def request(req):
        if req.headers.get('X-Griffin-Request')!='1':raise web.HTTPForbidden()
        if req.content_type!='application/json':raise ValueError('请求类型不支持')
        op=req.match_info['op']
        if req.content_length is None or req.content_length>(7100000 if op=='export' else 2048):
            raise ValueError('请求过大')
        body=await req.json()
        if not isinstance(body,dict):raise ValueError('参数错误')
        if op=='note':
            key=body.get('page')
            if key in tuple(PAGES):_gm(key)
            elif key=='js':
                file=body.get('file');number=body.get('line')
                frame=[f'{file}:{number}'] if isinstance(file,str) and file in GM_FILES and type(number) is int and 0<number<1000000 else []
                _gm('js','error',frame)
            return web.json_response({'ok':True})
        if op=='events':
            data=await asyncio.to_thread(snapshot,body.get('minutes',0))
            res=web.json_response(data)
            res.enable_compression()
            return res
        async with gate:
            data=await asyncio.to_thread(report,body,theme())
        return web.Response(body=data,content_type='application/zip',
            headers={'Content-Disposition':'attachment; filename="ZeroProtocol-diagnostics.zip"'})
    app.router.add_post('/diagnostic/{op:events|export|note}',request)
