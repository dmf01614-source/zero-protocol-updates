"""Voice and subtitle authoring for original and stock units. Changes are reversible, separate mods."""
import asyncio
import base64
import hashlib
import json
import re
import shutil
import sys
import time
import struct
from functools import lru_cache
from pathlib import Path
from aiohttp import web
from . import config, mods, stc
from .save_guard import checked_path, offline_write
from .save_versions import SaveError, _atomic

ROOT=config.ROOT
PREV=ROOT/'terminal-ui/voice/irodori'
HISTORY=ROOT/'build/voice-history'
NAMES=('charactervoice.txt','newcharactervoice.txt')
EXTRAS={'hello':'PREVIEW_HELLO','skill':'PREVIEW_SKILL','night':'PREVIEW_NIGHT'}
TEXT_ONLY={'INTRODUCE','WEDDING'}
def need(test,msg):
    if not test:raise SaveError(msg)

def safe(p):
    return checked_path(p,writable=True)

def _read(path):
    return json.loads(safe(path).read_text('utf8'))

@lru_cache(maxsize=1)
def standard():
    import build_mods as bm
    import game_assets as ga
    import custom_art
    import UnityPy
    entries=custom_art._config_tree()['bytesData']
    banks={b['fileName'][:-4].casefold():b for b in entries if b['fileName'].lower().endswith('.acb')}
    env=UnityPy.load(bm.pristine_text_bundle(bm.TEXTES_BUNDLE_SUFFIX).read_bytes())
    lines={}
    for file in NAMES:
        raw=env.container[bm.PROFILES_DIR+file].read().m_Script
        for s in raw.splitlines():
            row=s.lstrip('\ufeff').split('|',2)
            if len(row)==3:
                code,tag,text=row
                lines.setdefault(code.casefold(),{}).setdefault(tag.upper(),{})[file]=(tag,text)
    return banks,lines

@lru_cache(maxsize=1)
def labels():
    info={}
    for row in _read(PREV/'lines.json'):
        token=row['key']
        tag=EXTRAS[token] if token in EXTRAS else token[3:].upper()
        info[tag]=row
    info['AMAZED']={'label':'惊讶'}
    return info

def _base(ident):
    from . import terminal_workshop as tw
    need(type(ident) is int and 0<ident<10000000,'请选择有效的人形。')
    stock=tw.shelf()
    orig=ident not in stock
    actor=tw.original_pool().get(ident) if orig else stock[ident]
    need(actor and (not orig or actor.get('enabled',True)),'人形不存在或已停用。')
    code=actor['model']
    need(re.fullmatch(r'[a-zA-Z0-9_ &-]{1,80}',code),'人形代号无效。')
    row=next(x for x in stc.table('gun') if x['id']==ident)
    key=row['extra']
    need(key and sum(1 for x in stc.table('gun') if x['extra']==key and x['id'] in stock)==(0 if orig else 1),'声优字段存在冲突。')
    name='zz_voice_'+str(ident)
    folder=safe(mods.MODS_DIR/name)
    need(not folder.exists() or (folder/'mod.json').is_file(),'配音目录已占用。')
    current=_read(folder/'mod.json') if folder.exists() else {}
    if current:
        need(current.get('voice_edit',{}).get('id')==ident and current['voice_edit'].get('code')==code,'语音工程与当前角色不匹配。')
        for p in folder.rglob('*'):safe(p)
    edit=current.get('voice_edit',{})
    value=tw.w.base().text().get(key,'')
    for owner in tw.w.all_mod_names():
        if owner!=name:
            value=tw.w.load_mod(owner)['meta'].get('text',{}).get(key,value)
    extra=tw.w.text_of({key:value},key)
    parts=extra.split(',')
    need(len(parts)>=2,'当前人形没有独立声优字段。')
    native,lines=standard()
    text={tag:dict(v) for tag,v in lines.get(code.casefold(),{}).items()}
    bank=native.get(code.casefold())
    source=bank['fileName'][:-4] if bank else None
    master=None
    if orig:
        master=safe(mods.MODS_DIR/tw.mod_name('unit',ident))
        meta=_read(master/'mod.json')
        spec=meta.get('voice_banks',{}).get(code)
        if spec:source=spec['from']
        for file in NAMES:
            for s in meta.get('profile_edits',{}).get(file,[]):
                bits=s.get('to','').split('|',2)
                if len(bits)==3 and bits[0].casefold()==code.casefold():
                    tag=bits[1].upper()
                    # The old profile calls the ring line Wedding, the new profile SOULCONTRACT.
                    # Keep each table's spelling when saving the single editor row.
                    if ident==8037 and tag=='WEDDING':tag='SOULCONTRACT'
                    text.setdefault(tag,{})[file]=(bits[1],bits[2])
    return dict(id=ident,name=actor['name'],code=code,original=orig,base=source,master=master,extra=parts,
                folder=folder,edit=edit,key=key,profile=text,rev=tw.revision(folder))

@lru_cache(maxsize=8)
def _bank(source):
    import game_assets as ga
    import voice_bank as vb
    entry=standard()[0].get(source.casefold())
    if not entry:return {},{}
    raw=ga.find_sound(entry)
    _,arc,table,_,_,mapping=vb.cues(raw)
    names={}
    for i in range(len(table.rows)):
        name=table.get(i,'CueName')
        m=re.fullmatch(r'.+?_([A-Z0-9]+)_JP(?:_[ab])?\s*',name,re.I)
        if not m:continue
        tag=m[1].upper()
        if name.endswith(('_a','_b')):tag+='_'+name[-1].upper()
        names[tag]=name
    audio={k:arc['files'][v[2]] for k,v in mapping.items()}
    return names,audio

def _tracks(b):
    return _bank(b['base']) if b['base'] else ({},{})

def _local(b,tag):
    return safe(b['folder']/'art'/(tag+'.adx'))

def _get(b,tag):
    changes=b['edit'].get('entries',{}).get(tag,{})
    if changes.get('audio'):return _local(b,tag).read_bytes()
    names,samples=_tracks(b)
    name=names.get(tag)
    if name and b['master']:
        spec=_read(b['master']/'mod.json')['voice_banks'][b['code']]
        path=spec['cues'].get(name)
        if path:
            f=safe(b['master']/path)
            need(f.is_relative_to(b['master']/'art'),'音轨路径无效。')
            return f.read_bytes()
    if name:return samples.get(name)
    line=labels().get(tag,{})
    if b['id']==8037 and line.get('key'):
        return safe(PREV/(line['key']+'.wav')).read_bytes()
    return None

def _info(b):
    names,clips=_tracks(b)
    edit=b['edit']
    cv=edit.get('cv',b['extra'][1])
    rows=[]
    source=labels()
    if b['id']!=8037 and 'WEDDING' not in source:
        # Other dolls keep their separate subtitle and audio entries.
        stock={}
        for tag,value in source.items():
            if tag=='SOULCONTRACT':
                stock['WEDDING']={'label':'誓约'}
                value={'label':'缔约'}
            stock[tag]=value
        source=stock
    keys=list(dict.fromkeys([k for k in source if not k.startswith('PREVIEW_') and k!='AMAZED']+list(names)+list(b['profile'])))
    if b['id']==8037:keys.extend(EXTRAS.values())
    for tag in keys:
        if not re.fullmatch('[A-Z0-9_]{1,48}',tag):continue
        label=source.get(tag,{})
        prev=b['id']==8037 and label.get('key')
        row=edit.get('entries',{}).get(tag,{})
        profile=b['profile'].get(tag,{})
        base=next((profile[k][1] for k in reversed(NAMES) if k in profile),label.get('cn','') if prev else '')
        if b['id']==8037 and tag=='SOULCONTRACT':base=base.replace('<>','')
        native=names.get(tag)
        in_game=tag not in TEXT_ONLY and not tag.startswith('PREVIEW_') and (tag in names or tag in source)
        audio=bool(row.get('audio') or native in clips or (prev and not in_game))
        rows.append(dict(tag=tag,label=label.get('label',tag),base_text=base,base_ja=label.get('ja','') if prev else '',text=row.get('text',base),
            ja=row.get('ja',label.get('ja','') if prev else ''),changed=bool(row),
            textChanged='text' in row or 'ja' in row,audioChanged=bool(row.get('audio')),
            audio=audio,game=in_game,canUpload=bool(in_game or prev),subtitle=not tag.startswith('PREVIEW_'),
            preview=prev or '',multi=bool(native and native not in clips and not row.get('audio'))))
    return dict(id=b['id'],name=b['name'],code=b['code'],cv=cv,baseCV=b['extra'][1],cvChanged='cv' in edit,
        revision=b['rev'],rows=rows,base=bool(b['base']),original=b['original'])

def _clean(v,n,cv=False):
    need(isinstance(v,str) and len(v)<=n,'输入文字过长。')
    need(not re.search(r'[\x00-\x1f\x7f|<>]',v),'请使用单行纯文本，不能包含竖线或标签。')
    if cv:need(not re.search(r'[,，]|//',v),'声优名不能包含逗号或控制符。')
    return v.strip()

def _write(b,folder,edit):
    """Build a standalone override. Portrait undo never touches this folder."""
    code=b['code']
    names,_=_tracks(b)
    cues={}; edits={}; texts={}
    if 'cv' in edit:
        parts=b['extra'][:]
        parts[1]=edit['cv']
        texts[b['key']]=','.join(parts)
    for tag,obj in edit['entries'].items():
        if obj.get('audio') and tag not in TEXT_ONLY and not tag.startswith('PREVIEW_'):
            original=names.get(tag)
            if original and b['original'] and original.lower().startswith(b['base'].lower()+'_'):
                original=code+original[len(b['base']):]
            key=original or code+'_'+tag+'_JP'
            cues[key]='art/'+tag+'.adx'
        if 'text' in obj and not tag.startswith('PREVIEW_'):
            existing=b['profile'].get(tag,{})
            files=existing or {NAMES[1]:(tag,'')}
            for file,(spelling,_) in files.items():
                edits.setdefault(file,[]).append(dict(voice_line=True,to=code+'|'+spelling+'|'+obj['text']))
    banks={code:{'from':code,'voice_overlay':True,'cues':cues}} if cues else {}
    data=dict(name=folder.name,version=str(time.time_ns()),enabled=True,voice_edit=edit,text=texts,
              profile_edits=edits,voice_banks=banks)
    _atomic(safe(folder/'mod.json'),(json.dumps(data,ensure_ascii=False,indent=1)+'\n').encode('utf8'))

def _save(b,body):
    from . import terminal_workshop as tw
    import voice_bank as vb
    need(body.get('revision')==b['rev'],'语音已发生变化，请重新打开后编辑。')
    edit=b['edit']
    edit.update(id=b['id'],code=b['code'])
    entries=edit.setdefault('entries',{})
    rows={r['tag']:r for r in _info(b)['rows']}
    if 'cv' in body:
        value=body['cv']
        if value is None or value==b['extra'][1]:edit.pop('cv',None)
        else:edit['cv']=_clean(value,64,True)
    changes=body.get('changes',{})
    need(isinstance(changes,dict) and len(changes)<=len(rows),'语音改动格式错误。')
    audio={}
    for tag,patch in changes.items():
        need(tag in rows and isinstance(patch,dict) and (rows[tag]['game'] or rows[tag]['preview'] or 'audio' not in patch) and set(patch)<={'audio','text','ja'},'台词条目错误。')
        change=entries.setdefault(tag,{})
        for field in ('text','ja'):
            if field not in patch:continue
            if patch[field] is None:change.pop(field,None)
            else:change[field]=_clean(patch[field],400)
        if 'audio' in patch:
            if patch['audio'] is None:
                audio[tag]=None
                change.pop('audio',None)
            else:
                obj=patch['audio']
                need(isinstance(obj,dict) and isinstance(obj.get('data'),str) and len(obj['data'])<17_000_000 and obj.get('ext') in ('wav','mp3'),'请上传 WAV 或 MP3。')
                try:
                    audio[tag]=vb.encode(obj['data'],obj['ext'])
                except (ValueError,RuntimeError) as exc:
                    raise SaveError('音频无法解码，请检查格式、时长和文件内容。') from exc
                change['audio']=True
        if not change:entries.pop(tag)
    folder=b['folder']
    need(bool(changes) or 'cv' in body,'没有修改。')
    with offline_write():
        tw.player()
        if 'cv' in edit:need(len(edit['cv'])<=64,'声优名过长。')
        need(b['rev']==tw.revision(folder),'其他操作已更新配音，请重新打开。')
        history=safe(HISTORY/folder.name)
        history.mkdir(exist_ok=True,parents=True)
        token=str(time.time_ns());before=history/token
        previous=folder.exists()
        if previous:shutil.copytree(folder,before)
        started=False
        try:
            folder.mkdir(exist_ok=True)
            for tag,raw in audio.items():
                p=_local(b,tag)
                if raw:
                    p.parent.mkdir(exist_ok=True)
                    _atomic(p,raw)
                elif p.exists():p.unlink()
            if entries or 'cv' in edit:_write(b,folder,edit)
            else:folder.rename(history/(token+'-cleared'))
            tw.w.changed()
            started=True
            tw.build()
            fresh=_info(_base(b['id']))
            if 'cv' in edit:need(fresh['cv']==edit['cv'],'声优保存校验失败。')
            return fresh
        except Exception:
            if folder.exists():folder.rename(history/(token+'-failed'))
            if previous:shutil.copytree(before,folder)
            tw.w.changed()
            if started:tw.build()
            raise

def hongyu_notes():
    # The compact audition tray remains independent of the heavy catalog.
    folder=safe(mods.MODS_DIR/'zz_voice_8037')
    edit=_read(folder/'mod.json').get('voice_edit',{}) if (folder/'mod.json').is_file() else {}
    rows=_read(PREV/'lines.json')
    for row in rows:
        key=row['key']
        tag=EXTRAS[key] if key in EXTRAS else key[3:].upper()
        patch=edit.get('entries',{}).get(tag,{})
        row['tag']=tag
        if 'text' in patch:row['cn']=patch['text']
        if 'ja' in patch:row['ja']=patch['ja']
        if patch.get('audio'):
            row['custom']=True
            row['emotion']='自定义语音'
            row.pop('seconds',None)
    return {'rows':rows,'cv':edit.get('cv','Irodori 情绪版')}

def _operate(op,body):
    if op=='voice-notes':return hongyu_notes()
    from . import terminal_workshop as tw
    import voice_bank as vb
    with tw.w.LOCK:
        b=_base(body.get('id'))
        if op=='voice-info':return _info(b)
        if op=='voice-save':return _save(b,body)
        tag=body.get('tag')
        need(isinstance(tag,str) and tag in {r['tag'] for r in _info(b)['rows']},'语音条目无效。')
        raw=_get(b,tag)
        need(raw,'此处尚无可试听的单轨语音。')
        if raw.startswith(b'RIFF'):return raw
        pcm=vb.convert(raw,'hca' if raw[:3]==b'HCA' else 'adx')
        data=pcm.tobytes()
        return struct.pack('<4sI4s4sIHHIIHH4sI', b'RIFF', 36+len(data), b'WAVE', b'fmt ', 16,1,1,
                           44100,88200,2,16,b'data',len(data))+data

def attach(app,terminal):
    async def handle(req):
        op=req.match_info['action']
        if req.content_type!='application/json' or req.content_length is None or req.content_length>(66*1024**2 if op=='voice-save' else 512):
            raise ValueError('请求过大，请分批保存。')
        body=await req.json()
        need(isinstance(body,dict),'请求格式无效。')
        def task():
            with terminal.lock:
                data=_operate(op,body)
                if op=='voice-save':terminal.catalogue=None
                return data
        try:data=await asyncio.to_thread(task)
        except (SaveError,ValueError):raise
        except Exception as exc:
            from .save_guard import BusyError
            if isinstance(exc,BusyError):raise
            from .diagnostics import _gm
            _gm(op,'error',[type(exc).__name__])
            raise SaveError('语音操作失败，请查看系统诊断或构建日志。') from exc
        if isinstance(data,bytes):return web.Response(body=data,content_type='audio/wav')
        return web.json_response(data)
    app.router.add_post('/api/{action:voice-info|voice-sample|voice-save|voice-notes}',handle)
