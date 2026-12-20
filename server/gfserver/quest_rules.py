"""CN 30810 quest evidence. No changes to account data on inspection."""
from collections import Counter, defaultdict
from functools import lru_cache
import time
from . import stc

# These activities have no remote participants, downloadable client, or local start endpoint.
OFFLINE = frozenset("""friend_visit friend_praise friend_apply friend_count borrow_friend_team
from_friend_build_coin number_of_game number_of_wingame number_of_losegame chess_num_circle chess_num_kill
download_success""".split())

def num(x, default=0):
    try: return int(x or 0)
    except (TypeError, ValueError, OverflowError): return default

def items(data):
    return data.values() if isinstance(data, dict) else data or ()

def rows(s, key):
    return [v for v in items(s.get(key)) if isinstance(v, dict)]

def ids(text):
    return {num(t) for t in str(text or '').replace(';', ',').split(',') if num(t)>0}

@lru_cache(None)
def table(name):
    return {num(x['id']):x for x in stc.table(name)}

@lru_cache(None)
def targets():
    from . import quests
    caps = Counter()
    for data in (quests.career_rows(),quests.achievement_rows()):
        for row in data.values():
            k = row['type']
            if k in OFFLINE:
                caps[k] = max(caps[k],num(row['count']))
    return dict(caps)

def equipped(s):
    guns = rows(s,'gun_with_user_info')
    gear = rows(s,'equip_with_user_info')
    owned = {num(e.get('id')):e for e in gear}
    units = {num(g.get('id')):g for g in guns}
    used = defaultdict(set)
    for e in gear:
        uid = num(e.get('gun_with_user_id'))
        if uid in units:
            used[uid].add(num(e.get('id')))
    teams = defaultdict(list)
    types = defaultdict(set)
    for uid,g in units.items():
        gid = num(g.get('gun_id'))
        kind = num(table('gun').get(gid,{}).get('type'))
        if num(g.get('team_id'))>0 and 1<=num(g.get('location'))<=5:
            teams[num(g['team_id'])].append((num(g['location']),kind))
        for eid in used[uid] | {num(g.get('equip'+str(j))) for j in range(1,5)}:
            equip = owned.get(eid)
            if not equip or num(equip.get('gun_with_user_id')) not in (0,uid):continue
            t = num(table('equip').get(num(equip.get('equip_id')),{}).get('type'))
            if (t==4 and kind in (1,2)) or (t==5 and kind in (3,5)):
                types[t].add(uid)
    full = {i:sorted(k for _,k in v) for i,v in teams.items() if len(v)==5 and len({a for a,_ in v})==5}
    v = dict(gun5_into_team=int(bool(full)),gun5_into_team2=int(2 in full),
             gun_equip_type_4=int(len(types[4])>=3),gun_equip_type_5=int(len(types[5])>=2))
    for i,comp in enumerate(([1,2,2,4,4],[1,1,2,3,3],[1,2,2,5,5],[1]*5,[1,5,5,6,6]),1):
        v['team_from_'+str(i)]=int(comp in full.values())
    return v

def gear_count(s):
    from . import workshop
    eq=rows(s,'equip_with_user_info')
    cats=Counter()
    for e in eq:
        model=table('equip').get(num(e.get('equip_id')), {})
        cats['get_equip_category'+str(model.get('category'))]+=1
        cats['get_equip_rank'+str(model.get('rank'))]+=1
        stats=[k for k in workshop.STAT_KEYS if ',' in str(model.get(k) or '') and k in e]
        if stats and all(num(e[k])>=10000 for k in stats):cats['adjust_equip_attr_100']+=1
    for i in range(1,4):cats['get_equip_category'+str(i)]+=0
    for i in range(3,6):cats['get_equip_rank'+str(i)]+=0
    cats['rank5_equip']=cats['get_equip_rank5']
    cats['adjust_equip_attr_100']+=0
    return cats

def furniture(s):
    have=Counter()
    for row in rows(s,'_furniture') or rows(s,'furniture_with_user_info'):
        cls=table('furniture').get(num(row.get('furniture_id')),{}).get('classes')
        if cls:have[num(cls)]+=1
    result=Counter()
    for cls,n in have.items():
        d=table('furniture_classes').get(cls,{})
        rank=num(d.get('rank'))
        result['rank%d_furniture_count'%rank]+=n
        limits=[num(k.partition(':')[0]) for k in str(d.get('k_bonus') or '').split(',') if ':' in k]
        for i,t in enumerate(limits,1):
            if t and n>=t:
                result['rank%d_furniture_addition'%rank]+=1
                result['rank%d_furniture_step%d_addition'%(rank,i)]+=1
        if limits and n>=max(limits):result['different_rank%d_furniture_classes'%rank]+=1
    for k in ('rank4_furniture_count','rank5_furniture_count','different_rank4_furniture_classes',
              'different_rank5_furniture_classes','rank4_furniture_addition','rank5_furniture_step1_addition',
              'rank5_furniture_step2_addition','rank5_furniture_step3_addition'):
        result[k]+=0
    return result

def vehicles(s):
    vs=rows(s,'vehicle_with_user_info')
    vsids={num(v.get('vehicle_id')) for v in vs}
    parts=rows(s,'vehicle_component_with_user_info')
    have={num(i.get('item_id')) for i in rows(s,'item_with_user_info') if num(i.get('number'))}
    nodes={k for v in vs for k in ids(v.get('unlocked_nodes'))}
    tech=table('vehicle_tech_tree')
    result=dict(different_vehicle=len(vsids),different_vehicle_1=int(1 in vsids),
        get_vehicle_component=len(parts),vehicle_progress=len(nodes),
        vehicle_skill_progress=sum(num(tech.get(i,{}).get('node_type'))==2 for i in nodes),
        vehicle_unlock_slot1=sum(num(tech.get(i,{}).get('vehicle_id'))==1 and num(tech.get(i,{}).get('slot_id'))>0 for i in nodes),
        vehicle_component_level=sum(num(x.get('level')) for x in parts),get_vehicle_component_rank5=0,
        vehicle_skin=len({i for i,t in table('vehicle_skin').items() if num(t.get('item_id')) in have}|
                        {num(v.get('skin')) for v in vs if num(v.get('skin'))}))
    for i in range(5):
        result['get_vehicle_component_type'+str(i)]=result['vehicle_component_level_type'+str(i)]=0
    for x in parts:
        part=table('vehicle_component').get(num(x.get('component_id')), {})
        t=str(part.get('type'))
        if t in '01234':
            result['get_vehicle_component_type'+t]+=1
            result['vehicle_component_level_type'+t]=max(result['vehicle_component_level_type'+t],num(x.get('level')))
        result['get_vehicle_component_rank5']+=num(part.get('rank'))==5
    return result

@lru_cache(None)
def uniform_sets():
    classes=defaultdict(lambda:defaultdict(set))
    for t in table('commander_uniform').values():
        if num(t['uniform_class'])>0 and 1<=num(t['type'])<=5:classes[num(t['uniform_class'])][t['type']].add(t['id'])
    return dict(classes)

def stories(s):
    story={num(t.get('fetter_story_id')) for t in rows(s,'fetter_story_with_user')}
    sets=defaultdict(set)
    for t in table('fetter_story').values():sets[t['fetter_id']].add(t['id'])
    complete={fid for fid,group in sets.items() if group<=story}
    voice=skill=milestones=claimed=0
    for t in rows(s,'fetter_with_user'):
        fid=num(t.get('fetter_id'))
        flags=str(t.get('milestone_reward') or '').split(',')
        if fid in complete and flags[:5]==['1']*5:claimed+=1
        for step,flag in enumerate(flags[:5],1):
            if flag!='1':continue
            milestones+=1
            reason=str(table('fetter').get(fid,{}).get('milestone%d_reward'%step,''))
            voice+=reason.startswith('v:')
            skill+=reason.startswith('s:')
    guns=ids((s.get('user_info') or {}).get('gun_collect'))|{num(x.get('gun_id')) for x in rows(s,'gun_with_user_info')}
    skill=max(skill,sum(bool(ids(d.get('gun_group'))) and ids(d['gun_group'])<=guns for d in table('fetter_skill').values()))
    voice=max(voice,sum(num(t.get('milestone'))>=num(table('fetter').get(num(t.get('fetter_id')),{}).get('milestone1'))>0 for t in rows(s,'fetter_with_user')))
    return dict(fetter_read_story=len(story),fetter_clear_fetter=len(complete),fetter_clear=claimed,
        fetter_unlock_milestone=milestones,fetter_voice=voice,fetter_skill=skill)

def data(s):
    hocs=rows(s,'squad_with_user_info')
    chips=rows(s,'chip_with_user_info')
    actors=rows(s,'sangvis_with_user_info')
    sfchip=rows(s,'sangvis_chip_with_user_info')
    sizes=Counter(num(x.get('sangvis_shape_n')) for x in actors)
    return dict(squad_get_type1_unit=len(hocs),squad_up_rank=sum(max(0,num(t.get('rank'))-1) for t in hocs),
        squad_rank_max=sum(num(t.get('rank'))>=5 for t in hocs),squad_level_max=sum(num(t.get('squad_level'))>=100 for t in hocs),
        squad_up_skill_times=sum(max(0,num(t.get('skill'+str(i)))-1) for t in hocs for i in (1,2,3)),
        squad_up_advanced_times=sum(num(t.get('advanced_level')) for t in hocs),squad_get_chip=len(chips),
        squad_eat_chip_num=sum(num(t.get('chip_level'))>=20 for t in chips),
        sangvis_wear_chip=sum(num(t.get('sangvis_with_user_id'))>0 for t in sfchip),
        different_sangvis_chip=len({num(t.get('chip_id')) for t in sfchip if num(t.get('dev_time'))<=int(time.time())}),
        sangvis_diffrolenum_captured=len({num(t.get('sangvis_id')) for t in actors}|
                                      {num(i) for i in s.get('sangvis_capture_collect_info') or [] if num(i)}),
        sangvis_level_max=sum(num(x.get('sangvis_level'))>=100 for x in actors),
        sangvis_advance_max=sum(num(x.get('sangvis_advance'))>=5 for x in actors),
        sangvis_specialnum_max=sizes[5],sangvis_specialnum_min=sizes[1],
        sangvis_skillpractic=sum(max(0,num(x.get('skill'+str(i)))-1) for x in actors for i in (1,2,3)))

def snapshot(s):
    ui=s.get('user_info') or {}
    guns=rows(s,'gun_with_user_info')
    owned=ids(ui.get('gun_collect'))|{num(x.get('gun_id')) for x in guns}
    models=table('gun')
    types=Counter(num(models.get(i,{}).get('type')) for i in owned)
    ranks=Counter(num(models.get(i,{}).get('rank')) for i in owned)
    fairies=rows(s,'fairy_with_user_info')
    clothes=rows(s,'commander_uniform_info')
    suits={num(x.get('commander_uniform_id')) for x in clothes}
    complete={cls for cls,part in uniform_sets().items() if part and all(bool(opt&suits) for opt in part.values())}
    active=sum(num(table('commander_class').get(cls,{}).get('skill_id'))>0 for cls in complete)
    cafe=s.get('coffeeshop_with_user_info') or {}
    trial=num((s.get('trial_with_user_info') or {}).get('max_trial'))
    out=dict(up_mod3=sum(num(g.get('if_modification'))>=3 for g in guns),
        favor100_gun=sum(num(g.get('favor'))>=1000000 for g in guns),
        favor150_gun=sum(num(g.get('favor'))>=1500000 for g in guns),
        soul_bond_gun=sum(num(g.get('soul_bond'))>0 for g in guns),
        get_skill2=sum(num(g.get('skill2'))>0 and num(g.get('if_modification'))>0 for g in guns),
        different_skin=len(s.get('skin_with_user_info') or []),maxdorm=num(ui.get('maxdorm')),
        get_uniform_num=len(suits),get_uniform_class_num=len(complete),activation_uniform_skill=active,
        coffeeshop_comic=len(cafe.get('comic') or []),coffeeshop_pv=len(cafe.get('pv') or []),
        doll_memoris=len(s.get('gun_memoir_list') or []),trial_layer=trial,trial_mission=int(trial>0))
    for n in range(1,7):out['different_type%d_gun'%n]=types[n]
    for n in (3,4,5):
        out['if_rank%d_gun'%n]=int(ranks[n]>0)
        out['fairy_rank%d'%n]=sum(num(x.get('quality_lv'))>=n for x in fairies)
    for k in ('mp','ammo','mre','part'):out['max_'+k]=num(ui.get(k))
    for fn in (equipped,gear_count,data,stories,vehicles,furniture):out.update(fn(s))
    return out

@lru_cache(None)
def finite_catalogs():
    # Only the final, out-of-catalog thresholds can be satisfied at exhaustion.
    # Never raise progress on a partial collection. Recalculate when new tables ship.
    from . import quests
    caps={'vehicle_progress':len(table('vehicle_tech_tree')), 'different_vehicle':len(table('vehicle')),
          'fetter_clear':len(table('fetter')),
          'different_rank4_furniture_classes':sum(num(v.get('rank'))==4 and ':' in str(v.get('k_bonus')) for v in table('furniture_classes').values()),
          'sangvis_diffrolenum_captured':len(table('sangvis'))}
    return {k:(n,max((int(row['count']) for row in quests.achievement_rows().values() if row['type']==k),default=0))
            for k,n in caps.items() if n>0}

def credit_at_exhaustion(k,value):
    if value and k in finite_catalogs():
        maximum,goal=finite_catalogs()[k]
        if value>=maximum:return max(value,goal)
    return value

def unavailable(s,kind):
    if kind in {'friend_visit','friend_praise','friend_apply','friend_count','borrow_friend_team','from_friend_build_coin'}:
        return not (s.get('friend_with_user_info') or s.get('_friend_removed') or s.get('_friend_black'))
    return kind in OFFLINE

# Rows without a direct snapshot are populated by the transaction hooks below.
ACTIONS=set("""adopt_pet dorm_change exchange_squad_report gasha_count gun_getexp special_develop_fairy_notexp upgrade2 upgrade_fairy write_report write_squad_report
map_refresh friend_apply friend_praise friend_visit from_friend_build_coin auto_mission_1 operation_5 reinforce_team2 mission_duplicate_type1 mission_duplicate_type2
mission_duplicate_type3 mission_duplicate_type5 friend_card_change friend_headpic_change eat_equip
sun_friend_team_into night_friend_team_into squad_base_data_analyse squad_senior_data_analyse
explore_auto_team explore_first_times explore_replay explore_get_prize explore_change_item
uniform_get_color change_gender sangvis_daily_retrieval sangvis_aided_retrieval sangvis_exercise_exp
sangvis_exercise_star sangvis_exercise_analysis sangvis_advance sangvis_getexp sangvis_transport
sangvis_disassemble targettrain_paas_1 targettrain_paas_2 targettrain_paas_3 targettrain_paas_4 targettrain_paas_5
retire_gun_core participate_theater complete_campaign elite_medal explore_has_time minigame_count costume_memoris
daily_game_boss_win daily_game_reward vehicle_shooting_range vehicle_kill vehicle_daily_game vehicle_daily_game_boss
vehicle_consume teammove_random collect_gunlove click_kalina get_ssoc retire_fairy mission_win_no_battle
12_enemy_kill_by_hostage s_win_2_team night_all_spots_belong1 all_team_without_ammo no_skip_winter_activity
squad_break_building save_fulllife_hostage_nobattle no_skip_winter_activity2 all_spots_belong1
all_team_without_ammomre hostage_die_2nd explore_event_num explore_event_prize_num explore_type7_item
hostage_die fetter_dep_energetic ally_die_intime daily_encounter daily_game_bonus""".split())

def derived(ctx,k,cond):
    ext=ctx.extended
    if k=='explore_has_time':return num(ctx.q['counters'].get('explore_seconds'))//3600
    if k=='sangvis_diffrolenum_enemy':return len(ctx.q.get("seen_enemies",[]))
    if k=='friend_count':return len(ctx.state.get("friend_with_user_info") or [])
    if k=='minigame_count':return sum(num(x)for x in (ctx.q.get("chess_counts") or {}).values())
    if k=='elite_medal':return sum(num(t.get('number')) for t in rows(ctx.state,'item_with_user_info')if num(t.get("item_id")) in (100,104))
    if k=='vehicle_shooting_range':return int(bool(ctx.cleared.intersection(range(11482,11488))))
    if k.startswith("vehicle_defeat_challenge_"):
        mode=num(k[-1])
        return max((TOWER[i][1] for i in ctx.cleared if i in TOWER and TOWER[i][0]==mode),default=0)
    if k in ext:return ext[k]
    if k in ('c_enemy_die','c_hostage_die','c_win_without_squad','c_ally_betray','c_mission_win_type',
             'c_mission_win_no_battle','c_appoint_battle','c_no_skip_activity','c_item_collect_num'):
        return num(ctx.q.get('conditional',{}).get(k+':'+str(cond)))
    if k=='speical_mission_final':
        return int(all(part & ctx.cleared for part in required_missions()))
    return None

@lru_cache(None)
def required_missions():
    from . import quests
    return [ids(t['condition']) for t in quests.achievement_rows().values() if t['type']=='c_mission' and ids(t['condition'])]

def earned(s,k,n=1):
    from . import quests
    if n>0:quests.record(s,k,n)

def special(s,k,cond,n=1):
    from . import quests
    d=quests._state(s).setdefault('conditional',{})
    key=k+':'+str(cond)
    d[key]=max(num(d.get(key)),n)

def floored(s,values):
    d=s.setdefault('_quest',{}).setdefault('counters',{})
    for k,n in values.items():
        if n>num(d.get(k)):d[k]=n

@lru_cache(None)
def blueprint_items():
    return {num(v.get('item_id')) for v in table('vehicle_skin').values() if num(v.get('item_id'))}

def observe(s,fn):
    """Snapshot only fields needed by the receipt. Skip polling/quest reads."""
    if fn.startswith('Index/') and fn not in ('Index/getResourceInMail','Index/quickGetResourceInMails','Index/QuickGetQuestsResourceInMails','Index/home','Index/recoverSsoc','Index/getExploreMail'):
        return None
    ui=s.get('user_info',{})
    d={k:num(ui.get(k)) for k in ('mp','mre','ammo','part','bp','core')}
    for row in rows(s,'item_with_user_info'):
        i=str(row.get('item_id'))
        if i in ('14','15','44','506','509','523','10'):d[i]=num(row.get('number'))
    for gift in rows(s,'gift_with_user_info'):
        i=str(gift.get('item_id') or gift.get('gift_id'))
        if i in ('100001','100002'):d[i]=num(gift.get('number'))
    d['blueprints']={num(x.get('item_id')):num(x.get('number')) for x in rows(s,'item_with_user_info') if num(x.get('item_id')) in blueprint_items()}
    if fn.startswith(('Dorm/','Index/','Giftbox/','Mall/','Fetter/','Explore/')):
        d['furn']={str(x.get('id')) for x in rows(s,'_furniture')}
    d['gun_levels']={g.get('id'):num(g.get('gun_level')) for g in rows(s,'gun_with_user_info')}
    if fn.startswith(('Index/','Mission/','Vehicle/','Gun/','Equip/','Mall/','Giftbox/','Dorm/','Daily/','Explore/','Sangvis/')):
        for short in ('equip','vehicle_component','gun'):
            d[short]={str(x.get('id')) for x in rows(s,short+'_with_user_info')}
    d['kalina']=num((s.get('kalina_with_user_info') or {}).get('favor'))
    d['energy']=sum(num(v.get('energy')) for v in rows(s,'vehicle_with_user_info'))
    d['sf_skill']=sum(num(x.get('skill'+str(i))) for x in rows(s,'sangvis_with_user_info') for i in (1,2,3))
    d['squad_skill']=sum(num(x.get('skill'+str(i))) for x in rows(s,'squad_with_user_info') for i in (1,2,3))
    d['gender']=(s.get('commander_with_user_info') or {}).get('gender')
    d['card']=dict(s.get('user_friend_info') or {})
    return d

def changed(s,fn,b,old,reply):
    if old is None or reply is None:return
    new=observe(s,fn)
    b=b if isinstance(b,dict)else {}
    for k,kind in [('14','squad_base_data_analyse'),('15','squad_senior_data_analyse'),('506','consume_build_coin'),('44','consume_voucher'),('energy','vehicle_consume'),('bp','consume_bp'),('mp','consume_mp'),('ammo','consume_ammo'),('mre','consume_mre'),('part','consume_part')]:
        earned(s,kind,old.get(k,0)-new.get(k,0))
    for i,k in [('100001','get_lollipop'),('100002','get_icecream')]:
        earned(s,k,new.get(i,0)-old.get(i,0))
    earned(s,'vehicle_skin',sum(max(0,v-old['blueprints'].get(i,0)) for i,v in new['blueprints'].items()))
    if 'furn' in old and new['furn']-old['furn']:
        for x in rows(s,'_furniture'):
            if str(x.get('id')) in old['furn']:continue
            cls=num(table('furniture').get(num(x.get('furniture_id')),{}).get('classes'))
            rank=num(table('furniture_classes').get(cls,{}).get('rank'))
            if rank in (4,5):earned(s,'rank%d_furniture_count'%rank)
    earned(s,'get_core',max(new.get(i,0)-old.get(i,0) for i in ('core','10')))
    earned(s,'get_ssoc',new.get('509',0)-old.get('509',0))
    if new.get('523',0)>old.get('523',0):special(s,'c_item_collect_num','523',new['523'])
    earned(s,'gun_level_up_count',sum(max(0,v-old['gun_levels'].get(i,v))for i,v in new['gun_levels'].items()))
    if fn=='Gun/retireGun':
        earned(s,'retire_gun_core',max(new.get('10',0)-old.get('10',0),new['core']-old['core']))
    if fn=='Dorm/kalinaFavor' and new['kalina']>old['kalina']:earned(s,'click_kalina')
    if fn=='Commander/changeGender' and old['gender']!=new['gender']:earned(s,'change_gender')
    if fn=='Friend/setCard':
        for key,k in [('card_id','friend_card_change'),('headpic_id','friend_headpic_change')]:
            if key in b and num(old['card'].get(key))!=num(b[key]):earned(s,k)
    if 'skill' in fn.lower() or 'upgrade' in fn.lower():
        earned(s,'sangvis_skillpractic',new['sf_skill']-old['sf_skill'])
        earned(s,'squad_up_skill_times',new['squad_skill']-old['squad_skill'])
    for kind in ('vehicle_component','equip','gun'):
        if kind not in old or not (new[kind]-old[kind]):continue
        for unit in rows(s,kind+'_with_user_info'):
            if str(unit.get('id')) in old[kind]:continue
            model=table(kind).get(num(unit.get('component_id' if kind=='vehicle_component' else kind+'_id')), {})
            rank=num(model.get('rank'))
            if kind=='vehicle_component':
                earned(s,'get_vehicle_component')
                earned(s,'get_vehicle_component_type'+str(model.get('type')))
                if rank==5:earned(s,'get_vehicle_component_rank5')
            elif kind=='equip':
                cat=num(model.get('category'))
                earned(s,'get_equip_category'+str(cat))
                earned(s,'get_equip_rank'+str(rank))
                if rank==5:earned(s,'rank5_equip')
                if cat in (1,2,3):earned(s,('gain_fittings','gain_magazine','gain_equipment')[cat-1])
            elif fn.startswith('Mission/'):
                earned(s,'collect_gun');earned(s,'rescue')
                t=num(model.get('type'))
                if 1<=t<=6:earned(s,'gain_'+('hg','smg','rf','ar','mg','sg')[t-1])
    if fn.startswith(('Gun/team','Gun/presetToTeam','Gun/quickTeam','Gun/exchangeTeam','Equip/gunEquip')):
        floored(s,equipped(s))
    if fn=='Equip/adjust':floored(s,gear_count(s))
    floored(s,{'max_'+k:max(old[k],new[k]) for k in ('mp','mre','ammo','part')})

def simulate(s,mid,n,coalition=False):
    from . import missions
    if coalition:
        if mid in (1,2,3):
            earned(s,'sangvis_exercise',n)
            earned(s,('sangvis_exercise_exp','sangvis_exercise_star','sangvis_exercise_analysis')[mid-1],n)
            earned(s,'combat_simulation',n)
    else:
        t=num(missions._missions().get(mid,{}).get('duplicate_type'))
        if t in (1,2,3,5):
            earned(s,'mission_duplicate_type'+str(t),n)
            earned(s,'coin_mission',n);earned(s,'combat_simulation',n)

def after(s,fn,b,reply):
    from . import missions
    a=reply if isinstance(reply,dict) else {}
    if a.get('status') in (0,False,'0'):return
    if fn=='Operation/finishOperation' and isinstance(reply,list) and reply:
        op=num(b.get('operation_id'));count=len(reply)
        earned(s,'operation',count)
        if op==5:earned(s,'operation_5',count)
        earned(s,'operation_big_success',sum(bool(x.get('big_success')) for x in reply))
        earned(s,'operation_seconds',count*num(missions._operations().get(op,{}).get('duration')))
        for x in reply:
            for pair in str(x.get('item_id','')).split(','):
                item,_,qty=pair.partition('-')
                k={'1':'operation_iop_contract','2':'operation_equip_contract','3':'operation_quick_develop'}.get(item)
                if k:earned(s,k,num(qty) or 1)
    elif fn in ('Automission/finishAutomission','Automission/quickAutomission') and num(a.get('success_number'))>0:
        n=num(a.get('success_number'))
        earned(s,'auto_battle',n);earned(s,'auto_mission',n)
        if num(b.get('auto_mission_id'))==5:earned(s,'auto_mission_1',n)
    elif fn=='Mission/simulation':
        mid=num(b.get('m_id'))
        simulate(s,mid,max(1,num(b.get('count'))),mid in (1,2,3))
    elif fn=='Sangvis/duplicateBattlefinish' and num(b.get('if_win'))==1:
        simulate(s,num(b.get('challenge_type')),1,True)
    elif fn=='Sangvis/gashaDraw' and 'sangvis_gasha_info' in a:
        if num(b.get('draw_type'))==2:
            # One unit or failure prize per settled attempt. The trial's
            # selector value in the request can exceed the actual award.
            attempts = len(a['sangvis_info']) + len(a['prize_info'])
            earned(s,'sangvis_aided_retrieval',attempts)
        else:earned(s,'sangvis_daily_retrieval')
    elif fn=='Sangvis/advance':
        earned(s,'sangvis_advance');earned(s,'upgrade_value')
    elif fn=='Sangvis/trans':earned(s,'sangvis_transport')
    elif fn=='Dorm/giftToSangvis' and num(b.get('item_id'))==400001:
        earned(s,'sangvis_getexp',num(b.get('num')) or 1)
    elif fn=='Sangvis/retireSangvis':earned(s,'sangvis_disassemble',max(1,len(b.get('sangvises') or [])))
    elif fn=='Fairy/retireFairy':earned(s,'retire_fairy',max(1,len(b.get('fairys') or [])))
    elif fn in ('Dorm/receive_favor','Dorm/receiveSangvisFavor'):earned(s,'collect_gunlove')
    elif fn=='Dorm/gasha_draw':earned(s,'procurement')
    elif fn=='Equip/eatEquip':earned(s,'eat_equip')
    elif fn in ('Chip/strengthen','Chip/strengthenMax'):earned(s,'chip_strengthen')
    elif fn=='Daily/resetMap':earned(s,'map_refresh')
    elif fn=='Friend/praise':earned(s,'friend_praise')
    elif fn=='Friend/apply':earned(s,'friend_apply')
    elif fn in ('Friend/dormInfo','Friend/visit','Friend/visitRandom') and reply:earned(s,'friend_visit')
    elif fn=='Mission/reinforceFriendTeam':earned(s,'borrow_friend_team')
    elif fn=='Dorm/get_build_coin' and num(b.get('v_user_id')) not in (0,num(s.get('user_info',{}).get('user_id'))) and num(a.get('build_coin')):earned(s,'from_friend_build_coin')
    elif fn=='Explore/setTeam' and b.get('guns') and num(b.get('is_auto')):earned(s,'explore_auto_team')
    elif fn=='Explore/getAdaptiveTeam' and reply:earned(s,'explore_auto_team')
    elif fn=='Explore/start' and a.get('end_time'):earned(s,'explore_first_times');earned(s,'explore_start')
    elif fn=='Explore/getEvent' and reply:earned(s,'explore_replay')
    elif fn=='Index/getExploreMail' and a.get('get_list'):earned(s,'explore_get_prize')
    elif fn=='Explore/buy' and a.get('status')==1:earned(s,'explore_change_item')
    elif fn=='Commander/getColor':earned(s,'uniform_get_color')
    elif fn=='Dorm/skinRead' and num(b.get('skin_id')):earned(s,'costume_memoris')
    elif fn in ('Fetter/receiveOrgBounty','Fetter/receiveAllOrgBounty'):
        reward=a.get('prize') if fn=='Fetter/receiveOrgBounty' else a
        if isinstance(reward,dict):
            earned(s,'fetter_dep_energetic',sum(bool(i.strip()) for i in str(reward.get('furniture') or '').split(',')))
    elif fn=='Friend/setTeam' and b:
        night=num(b.get('is_night') or b.get('night') or b.get('if_night')) or num(b.get('type'))==2
        earned(s,'night_friend_team_into' if night else 'sun_friend_team_into')
    elif fn=='Targettrain/endBattle' and num(b.get('is_win')) and not num(b.get('is_invincible')):
        target=table('mission_targettrain').get(num(b.get('mission_id')), {})
        if num(target.get('target_type'))==2 and num(b.get('is_attack',1)):
            earned(s,'targettrain_paas_'+str(target['difficult_level']))
    elif fn=='Mission/no_skip_winter_activity':
        mid=num(b.get('mission_id') or b.get('id') or b.get('activity_id'))
        if mid:special(s,'c_no_skip_activity',mid)
        if not mid or mid<10100:earned(s,'no_skip_winter_activity')
        elif mid<10300:earned(s,'no_skip_winter_activity2')
    elif fn in ('Mission/startMission','Mission/reinforceTeam','Mission/reinforceSquad'):
        m=s.get('_mission') or {}
        if len(m.get('teams') or [])>=2:earned(s,'reinforce_team2')
        if m.get('squads'):m['_deployed_hoc']=1
    if fn.startswith("Mission/") and s.get("_mission"):
        m=s["_mission"]
        m["_peak_teams"]=max(num(m.get("_peak_teams")),len(m.get("teams") or ()))
        check_field(s,m)

def defeat(s,m,team):
    from . import missions as ms
    seen=s.setdefault('_quest',{}).setdefault('seen_enemies',[])
    members=ms._team_members().get(team,())
    for i in set(members):
        if i not in seen:seen.append(i)
    if any(ms._enemy_types().get(i,{}).get('code')=='Ares' for i in members):earned(s,'ares_kill')
    if num(m.get('mission_id'))==10128 and (team==91066 or 91066 in members):special(s,'c_enemy_die','91066')
    for i in members:
        model=ms._enemy_types().get(i,{})
        if num(model.get('armor')):earned(s,'win_armorrobot')
        elif num(model.get('type'))==2:earned(s,'win_robot')
        else:earned(s,'win_person')

def victory(s,m,won,rank):
    from . import missions as ms,quests
    mid=int(m['mission_id'])
    row=ms._missions().get(mid,{})
    kind=num(row.get('if_emergency'))
    if kind==2:simulate(s,mid,1)
    if kind in (0,1,3) and num(row.get('campaign'))>=0:
        earned(s,{0:'mission_common_win',1:'mission_emergent_win',3:'mission_night_win'}[kind])
    teams=m.get('teams') or []
    if len(teams)>=2:floored(s,{"reinforce_team2":1})
    if m.get('squads') or m.get('_deployed_hoc'):earned(s,'use_squad')
    if mid==10121 and not m.get('squads') and not m.get('_deployed_hoc'):special(s,'c_win_without_squad','1')
    battles=num(m.get('battles'))
    steps={num(i) for i in (won or ())}|{num(i)for i in m.get('steps_won',())}
    for task in quests.achievement_rows().values():
        k,cond=task['type'],str(task.get('condition') or '')
        if k=='c_mission_win_no_battle' and mid in ids(cond) and not battles and m.get('had_units'):
            special(s,k,cond)
        elif k=='c_mission_win_type':
            for pair in cond.split(','):
                stage,_,step=pair.partition(':')
                if num(stage)==mid and num(step) in steps:special(s,k,cond)
        elif k=='c_appoint_battle' and m.get('_appointed'):special(s,k,cond)
    if mid==10088 and not battles and m.get('had_units'):earned(s,'mission_win_no_battle')
    if mid==10076 and num(m.get('npc_kills'))>=12:earned(s,'12_enemy_kill_by_hostage')
    if mid==10080 and rank==ms.RANK_S and num(m.get('_peak_teams') or len(teams))==2:earned(s,'s_win_2_team')
    if mid in (10074,10196,10254) and m.get('spots') and all(num(sp.get('belong'))==ms.BELONG_OURS for sp in items(m['spots'])):
        earned(s,'night_all_spots_belong1' if mid==10074 else 'all_spots_belong1')
    if mid in (10082,10199,10255) and teams:
        onmap=[g for g in rows(s,'gun_with_user_info') if str(g.get('team_id')) in set(map(str,teams))]
        if onmap and not any(num(g.get('ammo')) or (mid!=10082 and num(g.get('mre'))) for g in onmap):
            earned(s,'all_team_without_ammo' if mid==10082 else 'all_team_without_ammomre')
    if mid==10155 and m.get('_rescued_intact') and not battles:earned(s,'save_fulllife_hostage_nobattle')
    if mid==10545 and num(m.get('turn'))<=1:earned(s,'ally_die_intime')
    if mid in (11482,11483,11484,11485,11486,11487):earned(s,'vehicle_shooting_range')
    if mid in TOWER:
        mode,level=TOWER[mid];floored(s,{'vehicle_defeat_challenge_'+str(mode):level})
    if num(row.get('campaign'))<0 and 10000<=mid<90000 and kind==-1:
        earned(s,'complete_campaign')
        if ms.score_rule(mid) is not None:earned(s,'participate_theater')
    check_field(s,m)

def check_field(s,m):
    from . import missions as ms
    mid=num(m.get('mission_id'))
    if mid not in (10124,10129,10210,10258,10392):return
    if num(m.get('hostages_lost')):
        if mid==10124:special(s,'c_hostage_die','10124')
        if mid in (10210,10258):floored(s,{'hostage_die_2nd':1})
        if mid==10392:floored(s,{'hostage_die':1})
    if mid==10129 and any(num(t.get('ally_team_id'))==92019 and num(t.get('belong'))==ms.ALLY_FRIENDLY for t in items(m.get('allies'))):
        special(s,'c_ally_betray','92019')

def guide_update(state,body=None):
    import json
    def decode(value):
        if isinstance(value,str):
            try:value=json.loads(value)
            except (ValueError,TypeError):return {}
        return value if isinstance(value,dict) else {}
    info=state.get('guide_info')
    if not isinstance(info,dict):info=state['guide_info']={}
    old=decode(info.get('guide'))
    payload=decode((body or {}).get('guide')) if isinstance(body,dict) else {}
    before=old.get('course')
    after=payload.get('course')
    if not isinstance(before,list):before=[]
    if not isinstance(after,list):after=[]
    # A short, delayed tutorial packet must not rewind the saved flags.
    flags=[0]*max(len(before),len(after),247)
    for source in (before,after):
        for i,x in enumerate(source):
            if num(x)>0:flags[i]=max(num(x),flags[i])
    if num(state.get('_aid_stage'))>=2 or state.get('_capture_introduced'):
        for idx in (134,135,136):flags[idx]=1
    old.update(payload)
    old['course']=flags
    info['guide']=json.dumps(old,ensure_ascii=False,separators=(',',':'))
    info.setdefault('user_id',state.get('user_info',{}).get('user_id',0))
    return '1'

def migrate(s):
    # Previously recorded captures are reliable. Normal chapter wins alone are not.
    from . import quests
    q=quests._state(s)
    if not q.get('cn106'):
        counts=q['counters']
        if any(any(num(v)>0 for v in str(pool.get('draw_type_count','')).split(',')) for pool in rows(s,'_sangvis_gasha')):
            s['_capture_introduced']=1
        for k,base in {'eat_equip':'upgrade_equip','collect_gunlove':'heart_collect','explore_first_times':'explore','procurement':'gasha_count'}.items():
            if counts.get(base):counts[k]=max(num(counts.get(k)),num(counts[base]))
        if 'gray_capture' not in counts:
            counts['gray_capture']=num(((s.get('_daily_run')or{}).get('status')or{}).get('total_complete_num'))
        q['cn106']=1
    if s.get('_aid_stage') or s.get('_capture_introduced'):guide_update(s)

TOWER = {560001: (1, 5), 560002: (1, 6), 560003: (1, 11), 560004: (1, 16), 560005: (1, 21), 560006: (1, 26), 560007: (1, 31), 560011: (1, 1), 560012: (1, 10), 560013: (1, 12), 560014: (1, 17), 560015: (1, 22), 560016: (1, 27), 560017: (1, 32), 560021: (1, 2), 560022: (1, 7), 560023: (1, 15), 560024: (1, 18), 560025: (1, 23), 560026: (1, 30), 560027: (1, 33), 560031: (1, 3), 560032: (1, 8), 560033: (1, 13), 560034: (1, 20), 560035: (1, 24), 560036: (1, 28), 560037: (1, 34), 560041: (1, 4), 560042: (1, 9), 560043: (1, 14), 560044: (1, 19), 560045: (1, 25), 560046: (1, 29), 560047: (1, 35), 560101: (2, 5), 560102: (2, 6), 560103: (2, 11), 560104: (2, 16), 560105: (2, 21), 560106: (2, 26), 560107: (2, 31), 560111: (2, 1), 560112: (2, 10), 560113: (2, 12), 560114: (2, 17), 560115: (2, 22), 560116: (2, 27), 560117: (2, 32), 560121: (2, 2), 560122: (2, 7), 560123: (2, 15), 560124: (2, 18), 560125: (2, 23), 560126: (2, 30), 560127: (2, 33), 560131: (2, 3), 560132: (2, 8), 560133: (2, 13), 560134: (2, 20), 560135: (2, 24), 560136: (2, 28), 560137: (2, 34), 560141: (2, 4), 560142: (2, 9), 560143: (2, 14), 560144: (2, 19), 560145: (2, 25), 560146: (2, 29), 560147: (2, 35)}
