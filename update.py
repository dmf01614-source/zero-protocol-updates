"""Zero Protocol offline service updater. Run with the copy's bundled gfpython."""
import base64, ctypes, hashlib, io, json, os, re, shutil, stat, subprocess, sys, time, zipfile
from pathlib import Path as P
from urllib.request import build_opener, HTTPRedirectHandler, Request
from urllib.parse import urlsplit
from Crypto.PublicKey import RSA
from Crypto.Signature import pkcs1_15
from Crypto.Hash import SHA256

PROJECT='dmf01614-source/zero-protocol-updates'
SITE='https://github.com/'+PROJECT
N=int('d05f67703c8b8dee318f0408564d8b548dac80e89118530f8fb233bb6700479f3ce07472e375ccde4e6c84d431b1b7bb3b0f3fa2d4aec2a2c3eb52ffeb5bcfc3b5831a4b79b7ff03c79cdf458a42343bbf53cbb8b6ccc2d486f3507ebb1fa704ce5ea9454fd9a926bbc603349a4375b8b28f28d8bb6289aae63744f830a9c245cf6ec0f3ac971f705274955de38a03dff0ec282cb2961a8e0507537a6a4f3336cdaf3af7ccb174d7313b166e543709713258b4918ed3e69e82fd53af488bfb4a3e762b256f8c6eeb48af1dd1bc2800fbe9aeb461ed38641d8313c5ab74c3a0024033101d571f52989a28d38be12e006ca74ea02db81b3557d4ec759610fdd1e597d57a79b8883f944a3d77d37ad950c9d1639f9431ca1b7797dd7984dbd95fb55c1878293fbddbc3718555cc3e2e31b0585f9931b60bfcdd1974d93b77c0139bf6d67d503bcde1243b9994a1975b25b4ff5d62c8ed42afe67701bf7cdc09f81eecfdb51b2d26ba37349b14b55b20551a91bce616562615e7d6bd746b38e44e37',16)
BASE='eac59482c9545e5f5ddf8fb2f841671e15174c632b9fdbb66c2593305d8b3398'
BOOT=b'''# Zero Protocol update check (before server imports)
if __name__ == "__main__":
    import os as _os, sys as _sys, subprocess as _sp
    _rt = _os.path.dirname(_os.path.abspath(__file__))
    _tool = _os.path.join(_rt,"zero_update.py")
    if _os.path.isfile(_tool):
        try:
            _result = _sp.run([_sys.executable,_tool,"auto"], cwd=_rt, creationflags=_sp.CREATE_NO_WINDOW)
            if _result.returncode == 12:
                raise SystemExit(12)
        except OSError:
            pass
'''
RT=P(sys.executable).absolute().parent
ROOT=RT.parent
CACHE=RT/'zero-updates'
STATE=CACHE/'installed.json'
PENDING=CACHE/'pending.json'
OFF=CACHE/'disabled.txt'
TERM=RT/'terminal.py'
RUN=RT/'zero_update.py'
PC=ROOT/'modplay/GrilsFrontLine_Data/StreamingAssets/Res/Pc'
B=RT/'build'
M=RT/'mods/griffin_unit_8037'
V=RT/'terminal-ui/voice'
ID='Own8037'
MAX=160*1024**2
def fail(test,why):
    if not test: raise ValueError(why)
def digest(data):return hashlib.sha256(data).hexdigest()
def raw(obj):return (json.dumps(obj,ensure_ascii=False,indent=1)+'\n').encode('utf8')
def read(p):return json.loads(safe(p).read_bytes())
def ver(s):
    fail(isinstance(s,str) and re.fullmatch(r'(?:0|[1-9][0-9]{0,5})(?:\.(?:0|[1-9][0-9]{0,5})){2}',s),'版本号无效')
    return tuple(map(int,s.split('.')))
def safe(p):
    p=P(p)
    fail(p.is_absolute() and p.is_relative_to(ROOT) and '..' not in p.parts and p.resolve()==p,'更新路径无效')
    for q in (p,*p.parents):
        try:s=q.lstat()
        except FileNotFoundError:continue
        fail(not getattr(s,'st_file_attributes',0)&1024,'不支持链接目录')
        if stat.S_ISREG(s.st_mode):fail(s.st_nlink==1,'不支持共享硬链接')
    return p
def sha(p):return digest(p.read_bytes()) if safe(p).is_file() else None
def atomic(p,b):
    safe(p);p.parent.mkdir(parents=True,exist_ok=True)
    tmp=safe(p.with_name('.zp-'+os.urandom(10).hex()+'.part'))
    try:
        with tmp.open('xb') as f:f.write(b);f.flush();os.fsync(f.fileno())
        os.replace(tmp,p)
    finally:tmp.unlink(missing_ok=True)
def report(s):
    print(s,flush=True)
    try:atomic(CACHE/'status.txt',(time.strftime('%Y-%m-%d %H:%M:%S')+'  '+s+'\n').encode('utf-8-sig'))
    except OSError:pass
def alert(s):
    try:ctypes.windll.user32.MessageBoxW(None,s,'零号协议 · 私服更新',0x40)
    except Exception:pass
def channel(b):
    fail(len(b)<8192,'清单过大')
    obj=json.loads(b.decode('utf8'))
    msg=base64.b64decode(obj['signed'],validate=True)
    sig=base64.b64decode(obj['signature'],validate=True)
    pkcs1_15.new(RSA.construct((N,65537))).verify(SHA256.new(msg),sig)
    info=json.loads(msg)
    fail(info['channel']==PROJECT and info['format']==1 and 0<info['size']<=MAX and re.fullmatch('[0-9a-f]{64}',info['sha256']),'签名清单不匹配')
    ver(info['version'])
    return info
from http.client import HTTPException
from urllib.error import HTTPError, URLError
CNB_REPO='zero-protocol-2026/updates'
# Candidate used only in the integration sandbox. Repository is supplied by the test runner.
CNB='https://cnb.cool/'+CNB_REPO+'/-/'
CNB_CHANNEL=CNB+'git/raw/main/channel.json'
GH_CHANNELS=(SITE+'/releases/latest/download/channel.json','https://raw.githubusercontent.com/'+PROJECT+'/main/channel.json')
CNB_HOSTS=('cnb.cool','asset.cnb.cool')
CNB_SUFFIXES=('.cnb.cool','.myqcloud.com','.tencentcos.cn')
GH_HOSTS=('github.com','raw.githubusercontent.com','release-assets.githubusercontent.com','objects.githubusercontent.com','github-releases.githubusercontent.com','api.github.com')
def is_cnb_host(h):
    return bool(h) and (h in CNB_HOSTS or h.endswith(CNB_SUFFIXES))
def is_gh_host(h):
    return bool(h) and h in GH_HOSTS
def valid_url(u):
    x=urlsplit(u)
    fail(x.scheme=='https' and (is_cnb_host(x.hostname) or is_gh_host(x.hostname)) and x.port in (None,443) and x.username is None and x.password is None,'下载地址不受信任')
def check_hop(src,dst):
    valid_url(src)
    valid_url(dst)
    fail(is_cnb_host(urlsplit(src).hostname)==is_cnb_host(urlsplit(dst).hostname),'跨源跳转无效')
class Redirect(HTTPRedirectHandler):
    def redirect_request(self,req,fp,code,msg,headers,newurl):
        check_hop(req.full_url,newurl)
        return super().redirect_request(req,fp,code,msg,headers,newurl)
def _err_note(exc):
    if isinstance(exc,HTTPError):return f'HTTP {exc.code}'
    if isinstance(exc,URLError):
        r=exc.reason
        if isinstance(r,TimeoutError) or 'timed out' in str(r).lower():return '连接超时'
        return '网络错误('+type(r).__name__+')'
    if isinstance(exc,TimeoutError):return '读取超时'
    if isinstance(exc,(OSError,HTTPException)):return '连接中断('+type(exc).__name__+')'
    return str(exc)[:48] or type(exc).__name__
def fetch(url,limit,timeout,total):
    valid_url(url)
    start=time.monotonic()
    with build_opener(Redirect()).open(Request(url,headers={'User-Agent':'ZeroProtocol/1','Cache-Control':'no-cache'}),timeout=timeout) as r:
        check_hop(url,r.geturl())
        fail(r.status==200,'状态码异常('+str(r.status)+')')
        buf=bytearray()
        while True:
            fail(time.monotonic()-start<total,'下载总耗时超时')
            block=r.read(min(262144,limit+1-len(buf)))
            if not block:break
            buf.extend(block);fail(len(buf)<=limit,'下载体积超出上限')
        return bytes(buf)
def resolve_channel(check_fallback=False):
    current=ver(read(STATE)['version']) if STATE.exists() else (0,0,0)
    best=None
    notes=[]
    def probe(label,url,timeout,total):
        nonlocal best
        try:
            info=channel(fetch(url,8192,timeout,total))
            v=ver(info['version'])
            if best is None or v>best[0]:best=(v,info,label=='CNB')
            return v
        except Exception as exc:
            notes.append(label+':'+_err_note(exc))
            return None
    cnb_v=probe('CNB',CNB_CHANNEL,4,10)
    if best is not None and cnb_v is not None and (cnb_v>current or (cnb_v==current and not check_fallback)):
        return best[1],True
    for url in GH_CHANNELS:
        gh_v=probe('GitHub',url,3 if cnb_v is not None else 5,8 if cnb_v is not None else 12)
        if gh_v is not None and gh_v>current:break
    if best is not None and best[0]>=current:
        return best[1],best[2]
    detail=('（'+'；'.join(notes[:3])+'）') if notes else ''
    raise ValueError('无法读取有效签名清单，保留本地版本'+detail)
def latest():
    return resolve_channel(check_fallback=True)[0]
def download(info,primary=True):
    ver(info['version'])
    path='releases/download/v'+info['version']+'/server.zip'
    sources=(('CNB',CNB),('GitHub',SITE+'/'))
    notes=[]
    for label,site in sources:
        url=site+path
        last_err=None
        for attempt in range(3):
            try:
                b=fetch(url,info['size'],20,180)
                if len(b)!=info['size']:
                    last_err=f'体积不符({len(b)}/{info["size"]})'
                    continue
                if digest(b)!=info['sha256']:
                    last_err='SHA-256校验不匹配'
                    break
                return b
            except HTTPError as exc:
                last_err=_err_note(exc)
                if exc.code in (403,404,410):break
            except ValueError as exc:
                last_err=_err_note(exc)
                if '不受信任' in last_err or '跨源' in last_err or '超出上限' in last_err:break
            except (OSError,HTTPException) as exc:
                last_err=_err_note(exc)
            if attempt<2:time.sleep(0.8*(attempt+1))
        if last_err:notes.append(f'{label}:{last_err}')
    detail=('（'+'；'.join(notes)+'）') if notes else ''
    raise ValueError('更新下载失败，已保留原版本'+detail)

def allowed(n):
    return bool(re.fullmatch(r'gfserver/[a-zA-Z0-9_]+\.py|client_patch/[a-zA-Z0-9_]+\.lua|terminal-ui/[\w-]+\.(?:js|css|html)|terminal-ui/voice/(?:irodori/)?(?:[a-z0-9-]+\.wav|lines\.json)|mods/griffin_unit_8037/art/voice/[A-Z0-9_]+\.adx',n,re.ASCII))
def validate_zip(info,b):
    fail(len(b)==info['size'] and digest(b)==info['sha256'],'更新包校验失败')
    with zipfile.ZipFile(io.BytesIO(b)) as z:
        names=z.namelist()
        fail(len(names)==len(set(x.lower() for x in names)) and len(names)<1400 and sum(x.file_size for x in z.infolist())<260*1024**2,'更新包目录无效')
        plan=json.loads(z.read('plan.json'))
        fail(plan['version']==info['version'] and len(plan['files'])==len(names)-1,'文件清单不匹配')
        blobs={}
        for n,v in plan['files'].items():
            fail(allowed(n) and not any(re.match(r'(?i)^(nul|con|prn|aux|lpt\d|com\d)(\.|$)',p) for p in n.split('/')),'更新项超出私服范围')
            x=z.read('files/'+n)
            fail(digest(x)==v['sha256'],'更新文件不完整')
            if n.endswith('.py'):compile(x,n,'exec')
            blobs[n]=x
    return plan,blobs
def rel(p):return safe(p).relative_to(ROOT).as_posix()
def targets_ok(n):
    if not isinstance(n,str) or not n.isascii() or '..' in n or '\\' in n or ':' in n:return False
    if n.startswith('runtime/') and allowed(n[8:]):return True
    return bool(re.fullmatch(r'runtime/(?:terminal\.py|zero_update\.py|zero-updates/installed\.json|mods/griffin_unit_8037/mod\.json|build/(?:mods/(?:manifest\.json|stc_[a-f0-9]{32}\.zip)|gfmodassetown8037acb\.dat|resconfig\.txt))|modplay/gf_offline_patch\.txt|(?:runtime/build|modplay/GrilsFrontLine_Data/StreamingAssets/Res/Pc)/(?:Own8037\.acb\.bytes|[a-zA-Z0-9]+assettext(?:es|lpatch)\.ab)|modplay/GrilsFrontLine_Data/StreamingAssets/Res/Pc/PCResConfigData2018\.txt',n))
def make_change(ch,p,content):
    n=rel(p);fail(targets_ok(n) and n not in ch,'不允许更新该目录')
    old=sha(p)
    if old!=(digest(content) if content is not None else None):ch[n]=(old,content)
def restore(tx):
    fail(re.fullmatch(r'[0-9a-f]{24}',tx),'备份编号错误')
    folder=safe(CACHE/'backup'/tx)
    rows=read(folder/'files.json')
    for n,old,new in rows:
        fail(targets_ok(n),'备份范围无效')
        p=safe(ROOT/n)
        fail(sha(p) in (old,new),'更新后文件发生变化，不能自动回退 '+n)
        if old:fail(sha(folder/n)==old,'备份已损坏')
    for n,old,new in reversed(rows):
        p=ROOT/n
        if sha(p)==old:continue
        if old:atomic(p,(folder/n).read_bytes())
        elif p.exists():safe(p).unlink()
    fail(all(sha(ROOT/n)==a for n,a,b in rows),'还原校验失败')
    PENDING.unlink(missing_ok=True)
def commit(ch,tx):
    folder=safe(CACHE/'backup'/tx)
    rows=[]
    for n,(old,x) in ch.items():
        p=ROOT/n
        fail(targets_ok(n) and sha(p)==old,'安装前文件已变更 '+n)
        if old:
            atomic(folder/n,p.read_bytes())
            fail(sha(folder/n)==old,'备份校验失败')
        rows.append([n,old,digest(x) if x is not None else None])
    atomic(folder/'files.json',raw(rows))
    atomic(PENDING,raw({'tx':tx}))
    try:
        for n,a,b in rows:
            p=ROOT/n
            fail(sha(p)==a,'文件被其他程序修改 '+n)
            if b is None:safe(p).unlink()
            else:atomic(p,ch[n][1])
        fail(all(sha(ROOT/n)==b for n,a,b in rows),'写入校验失败')
        PENDING.unlink()
    except BaseException:
        restore(tx);raise

def prepare(ch,plan,blobs,work):
    import UnityPy,build_lpatch as bl,build_patch as bp,build_mods as bm,voice_bank as vb
    from gfserver import mods,config
    import copy
    fail(config.GAME_DIR.resolve()==ROOT/'modplay' and config.CLIENT_VERSION=='30810','需要零号协议多角色整合包')
    dirty=lambda n:('runtime/'+n) in ch
    def read_after(p):
        n=rel(p)
        return ch[n][1] if n in ch else p.read_bytes()
    def match(mask):
        found=list(B.glob(mask))
        fail(len(found)==1,'缺少唯一构建资源 '+mask)
        x=found[0]
        fail(sha(x)==sha(PC/x.name),'服务端与工坊资源不一致，请先完成本地构建')
        return x
    def pair(p,b):
        make_change(ch,p,b);make_change(ch,PC/p.name,b)
    def load_blob(b):
        return UnityPy.load(b)
    cfg=B/'resconfig.txt';client=PC/'PCResConfigData2018.txt'
    fail(sha(cfg)==sha(client) and cfg.exists(),'工坊索引不同步')
    env=load_blob(cfg.read_bytes())
    obj=next(o for o in env.objects if o.type.name=='MonoBehaviour')
    tree=obj.read_typetree()
    def index(name,content,size=None):
        items=[a for k in ('BaseAssetBundles','AddAssetBundles','bytesData') for a in tree[k] if a.get('resname')==name]
        fail(len(items)==1,'缺少资源索引 '+name)
        fp='-'.join('%02X'%c for c in hashlib.sha1(content).digest())
        items[0].update(fileHash=fp,fileHashs=[fp],sizeOriginal=len(content),sizeCompress=size or len(content))
    def replace_script(e,k,txt):
        a=e.container[bm.PROFILES_DIR+k].read()
        a.m_Script=txt;a.save()
    if any(dirty(k) for k in blobs if k.startswith('client_patch/')):
        lua=match('*assettextlpatch.ab')
        tempRoot=work/'runtime';folder=tempRoot/'client_patch';folder.mkdir(parents=True)
        parts=set(p.name for p in (RT/'client_patch').glob('*.lua'))
        parts.update(k.split('/')[1]for k in blobs if k.startswith('client_patch/'))
        for name in sorted(parts):
            x=read_after(RT/'client_patch'/name)
            if x is not None:(folder/name).write_bytes(x)
        (tempRoot/'tools').mkdir()
        for name in ['build_lpatch.py','build_resconfig.py','art_fallback.py','build_mods.py']:
            shutil.copyfile(safe(RT/'tools'/name),tempRoot/'tools'/name)
        e=load_blob(safe(B/'pristine'/lua.name).read_bytes())
        objid=bl.find_patchlist(e);asset=next(o for o in e.objects if o.path_id==objid).read()
        new=bl.inject(bl.xor(bl.script_bytes(asset)),sorted(folder.glob('*.lua')))
        fail(not bl.unfilled(new.decode().split(bl.BEGIN)[-1]),'未解析的客户端选项')
        asset.m_Script=bl.xor(new).decode('utf8','surrogateescape');asset.save()
        out=e.file.save(packer='original')
        check=load_blob(out)
        fail(bl.xor(bl.script_bytes(next(o for o in check.objects if o.path_id==objid).read()))==new,'教学助手构建失败')
        pair(lua,out);index(lua.stem,out)
        was=bp.ROOT
        try:
            bp.ROOT=tempRoot
            make_change(ch,ROOT/'modplay'/bp.STAMP,(bp.stamp()+'\n').encode())
        finally:bp.ROOT=was
    if plan.get('hongyu'):
        mp=M/'mod.json';meta=read(mp);unit=meta['griffin']
        fail(unit['id']==8037 and unit['model']==ID,'找不到红玉')
        row=plan['hongyu'];caption=row['caption']
        overlay=RT/'mods/zz_voice_8037/mod.json'
        edits=read(overlay).get('voice_edit',{}).get('entries',{}) if safe(overlay).exists() and mods.is_enabled(overlay.parent,read(overlay)) else {}
        if unit['lines'].get('SOULCONTRACT')!=caption or 'Wedding' in unit['lines']:
            fail(not mods.stale(),'本地模组有未构建修改，请在 GM 中完成后再更新')
            fail(unit['lines'].get('SOULCONTRACT')==row['previousSoul'] and unit['lines'].get('Wedding')==row['previousWedding'],'有自定义誓约台词，请先备份确认')
            unit['lines'].pop('Wedding')
            unit['lines']['SOULCONTRACT']=caption
            profiles=match('*assettextes.ab')
            e=load_blob(profiles.read_bytes())
            for name,tag in [('charactervoice.txt','Wedding'),('newcharactervoice.txt','SOULCONTRACT')]:
                lines=meta['profile_edits'][name]
                keys=(ID+'|Wedding|',ID+'|SOULCONTRACT|')
                selected=[it for it in lines if it['to'].startswith(keys)]
                fail(len(selected)==2,'台词源异常')
                kept=[v for v in lines if v not in selected or v['to'].startswith(ID+'|'+tag+'|')]
                for v in kept:
                    if v['to'].startswith(keys):v['to']=ID+'|'+tag+'|'+caption
                meta['profile_edits'][name]=kept
                active=edits.get('SOULCONTRACT',{}).get('text',edits.get('WEDDING',{}).get('text',caption))
                text=e.container[bm.PROFILES_DIR+name].read().m_Script
                new=[];seen=0
                for s in text.splitlines(keepends=True):
                    if s.startswith(keys):
                        seen+=1
                        if s.startswith(ID+'|'+tag+'|'):new.append(ID+'|'+tag+'|'+active+s[len(s.rstrip('\n\r')):])
                    else:new.append(s)
                fail(seen==2,'台词表不兼容')
                replace_script(e,name,''.join(new))
            out=e.file.save(packer='original');check=load_blob(out)
            for name in ['charactervoice.txt','newcharactervoice.txt']:
                fail(sum(q.startswith(keys) for q in check.container[bm.PROFILES_DIR+name].read().m_Script.splitlines())==1,'台词重建失败')
            pair(profiles,out);index(profiles.stem,out)
            make_change(ch,mp,raw(meta))
            found=mods.discover();owner=[q for q in found if q['dir']==M]
            fail(len(owner)==1,'请先启用红玉')
            owner[0]['profile_edits']=copy.deepcopy(meta['profile_edits'])
            md=work/'stc-build';mods.build(mods=found,out_dir=md,log=lambda *a:None)
            old=mods.manifest();latest=read(md/'manifest.json')
            fail({k for k in old if old[k]!=latest.get(k)}=={'digest','data_version','zip'},'构建结果包含额外改动')
            oldzip=B/'mods'/old['zip'];nz=B/'mods'/latest['zip']
            fail(sha(md/latest['zip'])==sha(oldzip) and not nz.exists(),'本地数据表不匹配')
            make_change(ch,nz,oldzip.read_bytes())
            make_change(ch,B/'mods/manifest.json',(md/'manifest.json').read_bytes())
            make_change(ch,oldzip,None)
        if any(dirty(k) for k in blobs if k.endswith('.adx')):
            bank=match('Own8037.acb.bytes')
            dat=B/'gfmodassetown8037acb.dat'
            tracks={}
            for name,fn in meta['voice_banks'][ID]['cues'].items():
                tag=name[4:-3]
                if edits.get(tag,{}).get('audio'):continue
                fail(fn=='art/voice/'+tag+'.adx' and re.fullmatch('[A-Z0-9_]+',tag),'语音映射不兼容')
                tracks[ID+'_'+tag+'_JP']=read_after(M/fn)
            original=bank.read_bytes()
            out=vb.compile_bank(original,ID,ID,tracks)
            _,arc,_,_,_,mp2=vb.cues(out)
            fail(all(arc['files'][mp2[k][2]]==v for k,v in tracks.items()),'游戏语音回读失败')
            buf=io.BytesIO()
            with zipfile.ZipFile(buf,'w',zipfile.ZIP_DEFLATED) as z:z.writestr(bank.name,out)
            packed=buf.getvalue()
            pair(bank,out);make_change(ch,dat,packed)
            index(dat.stem,out,len(packed))
    obj.save_typetree(tree)
    res=env.file.save(packer='original')
    fail(next(o for o in load_blob(res).objects if o.type.name=='MonoBehaviour').read_typetree()==tree,'资源索引校验失败')
    for file in (cfg,client):make_change(ch,file,res)

def check_layout():
    fail(RT.name.lower()=='runtime' and not ROOT.drive.startswith('\\\\') and not any(q.lower()=='steamapps' for q in ROOT.parts),'请选择独立的零号协议整合包')
    fail(sha(ROOT/'格里芬GM.exe')=='e104cf1282085e9def55a184ddc3b84a3be8da33ea1e7db94904f85ec73fd917','未匹配到格里芬 GM')
    fail(sha(RT/'gfpython.exe')=='a94acf61251ff7eefb901a3bb863c559b432253d0df7b8b0448044633d5d8825','服务端版本不兼容')
    t=safe(TERM).read_bytes()
    fail(digest(t.removeprefix(BOOT))==BASE,'GM 入口有本地改动，未覆盖')
    return t
def apply(info,b,install):
    plan,blobs=validate_zip(info,b)
    t=check_layout()
    state=read(STATE) if STATE.exists() else {}
    ch={}
    for n,x in blobs.items():
        p=RT/n;cur=sha(p)
        fail(cur in (plan['files'][n]['base'],digest(x),state.get('hashes',{}).get(n,'!')),'发现本地改动，未覆盖 '+n)
        make_change(ch,p,x)
    for n,h in plan.get('obsolete',{}).items():
        fail(n in ('terminal-ui/voice/irodori/jp-wedding.wav','terminal-ui/voice/jp-wedding.wav'),'无效清理项')
        if sha(RT/n)==h:make_change(ch,RT/n,None)
    tx=os.urandom(12).hex()
    work=safe(CACHE/'work'/tx)
    work.mkdir(parents=True)
    try:
        prepare(ch,plan,blobs,work)
        if install:
            make_change(ch,RUN,P(__file__).read_bytes())
            if not t.startswith(BOOT):make_change(ch,TERM,BOOT+t)
        make_change(ch,STATE,raw(dict(version=info['version'],tx=tx,hashes={k:digest(v)for k,v in blobs.items()})))
        commit(ch,tx)
    finally:
        if work.exists() and safe(work).parent==CACHE/'work':
            shutil.rmtree(work,ignore_errors=True)
def run(mode):
    from tempfile import gettempdir
    if mode=='auto' and OFF.exists() and not PENDING.exists():return
    if mode not in ('auto','install','rollback','pause','resume'):raise ValueError('未知模式')
    if mode in ('pause','resume'):
        if mode=='pause':atomic(OFF,b'1')
        else:safe(OFF).unlink(missing_ok=True)
        report('自动检查已暂停' if mode=='pause' else '自动检查已恢复');return
    fail((RT/'gfserver').is_dir() and (ROOT/'格里芬GM.exe').exists(),'请解压到格里芬GM.exe 所在目录')
    sys.path[:0]=[str(RT),str(RT/'tools')]
    for k in tuple(os.environ):
        if k.upper().startswith('GF_'):del os.environ[k]
    os.environ.update(GF_SAVE_DIR=str(CACHE/'unused-saves'),GF_PLAYER_DIR=str(CACHE/'unused-player'),GF_LOG_DIR=str(CACHE/'private-logs'))
    if mode=='auto' and not PENDING.exists():
        info,primary=resolve_channel()
        if STATE.exists() and ver(info['version'])<=ver(read(STATE)['version']):
            report('私服已是当前版本 '+read(STATE)['version']);return
        report('正在下载私服更新 '+info['version'])
        b=download(info,primary)
    from gfserver import portrait_versions,save_guard
    save_guard.refuse_running()
    with portrait_versions.game_assets_in_use():
        save_guard.refuse_running()
        if PENDING.exists():
            restore(read(PENDING)['tx'])
            report('上次更新中断，已恢复原文件。下次启动将重新检查。');return
        check_layout()
        if mode=='rollback':
            fail(STATE.is_file(),'未发现可回退版本')
            tx=read(STATE)['tx']
            atomic(OFF,b'1')
            restore(tx)
            report('已回退，自动更新暂停。若回到初始整合包，请重新安装更新补丁。');return
        if mode=='install':
            folder=P(__file__).resolve().parent
            info=channel((folder/'channel.json').read_bytes())
            if STATE.is_file() and ver(info['version'])<ver(read(STATE)['version']):
                raise ValueError('已装版本更新，不允许降级')
            if STATE.is_file() and ver(info['version'])==ver(read(STATE)['version']) and sha(RUN)==sha(P(__file__)):
                safe(OFF).unlink(missing_ok=True)
                report('已安装 '+info['version']+'，已开启自动检查。');return
            b=(folder/'server.zip').read_bytes()
        elif STATE.exists() and ver(info['version'])<=ver(read(STATE)['version']):return
        apply(info,b,mode=='install')
        if mode=='install':safe(OFF).unlink(missing_ok=True)
        report('已安装私服版本 '+info['version']+'，请照常使用格里芬GM.exe。')
if __name__=='__main__':
    mode=sys.argv[1] if len(sys.argv)==2 else 'help'
    try:run(mode)
    except Exception as exc:
        try:report('暂未更新。'+str(exc)[:220])
        except Exception:pass
        if PENDING.exists():
            if mode=='auto':alert('上次更新未完整恢复。请退出游戏和 GM，再运行补丁安装。')
            sys.exit(12)
        sys.exit(2)
