-- CN 30810: user preference belongs to this installation, never to a commander.
do
    local U, util = CS.UnityEngine, require 'xlua.util'
    local file = CS.System.IO.File
    local path = U.Application.dataPath .. "/../gf_teaching_assistant.txt"
    local enabled, homeDepth = true, 0
    local function report(name, err) GF_MOD_ERROR("teaching/" .. name, err) end
    local function hook(class, name, callback)
        local ok, err = pcall(function()
            xlua.private_accessible(class)
            util.hotfix_ex(class, name, callback)
        end)
        if not ok then report(name, err) end
        return ok
    end
    local function alive(obj)
        return obj ~= nil and not obj:Equals(nil)
    end
    local function read()
        return not file.Exists(path) or not tostring(file.ReadAllText(path)):match("^%s*0%s*$")
    end
    local ok, value = pcall(read)
    if ok then enabled=value else report("read",value) end
    local function course(kind)
        if type(kind)=="number" then return kind end
        local n=tonumber(tostring(kind))
        if n then return n end
        if tostring(kind)=="isFriend" then return 75 end
        local good,id=pcall(function() return kind:GetHashCode() end)
        if good then return id end
    end
    -- A completed story aid can open Capture before the next Index/index.
    -- Retire just its three forced steps while this commander is active.
    local captureOwner
    local function owner()
        local user=CS.GameData.userInfo
        if user and user.userId and tostring(user.userId)~="0" then
            return tostring(user.userId)
        end
    end
    local aidOwner,aidStage
    local function readAid(json)
        aidOwner,aidStage=owner(),0
        if json and json:Contains("zp_aid_stage") then
            local stage=tonumber(json:GetValue("zp_aid_stage"):ToString())
            if stage and stage>=1 and stage<=3 then aidStage=stage end
        end
    end
    hook(CS.RequestHomeData,"SuccessJsonHandleData",function(self,json)
        local good,why=pcall(readAid,json)
        if not good then report("home aid",why) end
        return self:SuccessJsonHandleData(json)
    end)
    hook(CS.RequestMissionSkip,"SuccessJsonHandleData",function(self,json)
        local success,why=pcall(function()
            if json and json:Contains("zp_aid_stage") then readAid(json) end
            if json and json:Contains("zp_capture_ready") and
                tonumber(json:GetValue("zp_capture_ready"):ToString())==1 then
                captureOwner=owner()
            end
        end)
        if not success then report("capture",why) end
        return self:SuccessJsonHandleData(json)
    end)
    local function suppressed(id)
        if captureOwner and (id==134 or id==135 or id==136) and captureOwner==owner() then return true end
        -- First login (0) controls account creation/prologue. Keep it and unknown IDs native.
        return not enabled and id and id>=1 and id<=246
    end
    local C = CS.CommonGuideController
    local checkOK=hook(C,"CheckGuide",function(self,kind)
        if not enabled or homeDepth>0 or captureOwner then
            local id=course(kind)
            if (homeDepth>0 and id==75) or suppressed(id) then return true end
        end
        return self:CheckGuide(kind)
    end)
    -- The native home reply forces badge 12 while isFriend is incomplete.
    -- Scope this one read to the home callback so its real unread and pending
    -- checks (badges 12 and 13) still run. Never touch the user's course array.
    hook(CS.HomeController,"RequestHomeDataHandler",function(self,req)
        homeDepth=homeDepth+1
        local good,why=pcall(self.RequestHomeDataHandler,self,req)
        homeDepth=homeDepth-1
        if not good then error(why) end
    end)

    local G=CS.GuideManagerController
    local current
    local function release(s)
        if not s then return end
        if s.pass and alive(s.group) then s.group.blocksRaycasts=s.wasBlocking end
        s.pass=false
    end
    local function reset(s)
        if not s then return end
        pcall(release,s)
        s.action=nil
        s.target=nil
        s.group=nil
        s.name=nil
    end
    local function bind(manager,id)
        if not alive(manager) then return end
        if current and current.owner==manager then return end
        reset(current)
        current={owner=manager,id=id,serial=0,accepted=false,duplicates=0,last=-1}
    end
    -- 3070 registers the same entry after PatchList. Keep its daily-prize
    -- condition in the single active hook so load order cannot undo this gate.
    local function dailyAvailable(kind)
        if kind~=CS.GuideType.dailyStep1 then return true end
        local rewards=CS.GameData.listDailyPointPrize
        if not rewards then return false end
        for i=0,rewards.Count-1 do
            local prize=rewards[i]
            if prize.Type==1 and prize:isOpenTime() then return true end
        end
        return false
    end
    local pending
    local legacyOK=hook(C,"InstantiateGuideCanvas",function(self,resource,kind,flag)
        local id=course(kind)
        if suppressed(id) then return end
        if not dailyAvailable(kind) then return end
        local previous=pending
        pending=id
        local good,err=pcall(self.InstantiateGuideCanvas,self,resource,kind,flag)
        pending=previous
        if not good then error(err) end
        -- Init can be followed by a delayed Start. Track the actual owner.
        if id==5 or id==8 or id==9 or id==134 or id==135 or id==136 then
            pcall(function() bind(G.Instance,id) end)
        end
    end)
    if legacyOK and type(patch3070)=="table" then
        for i=#patch3070,1,-1 do
            if patch3070[i]=="3070/CommonGuideController" then table.remove(patch3070,i) end
        end
    end
    local commonOK=hook(C,"InstantiateNewGuideCanvas",function(self,kind)
        if suppressed(course(kind)) then return end
        return self:InstantiateNewGuideCanvas(kind)
    end)
    hook(C,"InstantiateImageGuideCanvas",function(self,kind)
        if suppressed(course(kind)) then return end
        return self:InstantiateImageGuideCanvas(kind)
    end)
    hook(G,"Init",function(self)
        local id=pending
        if not id then
            local good,kind=pcall(function() return self.currentGuide end)
            if good then id=course(kind) end
        end
        if id then bind(self,id) end
        return self:Init()
    end)
    hook(G,"OnDestroy",function(self)
        if current and current.owner==self then reset(current); current=nil end
        return self:OnDestroy()
    end)
    -- One recruitment lesson spans the lobby, the base and the result.
    -- Arm on the skip button, but change nothing until the native confirmation.
    -- Skip() itself is also used for automatic guide transitions.
    local function captureLesson(s)
        return s and (s.id==134 or s.id==135 or s.id==136)
    end
    hook(G,"OnClickSkipButton",function(self,...)
        local s=current
        if captureLesson(s) and s.owner==self then s.skipOwner=owner() end
        return self:OnClickSkipButton(...)
    end)
    hook(G,"Skip",function(self,...)
        local s=current
        if captureLesson(s) and s.owner==self and s.skipOwner and s.skipOwner==owner() then
            s.skipOwner=nil
            local good,why=pcall(function()
                local flags=C.Instance.arrGuideStatus
                if flags and flags.Length>136 then
                    local done=type(flags[134])=="boolean" or 1
                    for i=134,136 do flags[i]=done end
                end
            end)
            if not good then report("capture skip",why) end
        end
        -- Native code writes the current course and sends the single guide update.
        return self:Skip(...)
    end)
    local function formation(s)
        return s and (s.id==5 or s.id==8 or s.id==9)
    end
    local picks={Items0=true,Items4=true,Items5=true,Team1_5=true}
    local function defer(s,reason)
        if not s.action then
            s.action={serial=s.serial,frame=U.Time.frameCount,reason=reason}
        end
    end
    hook(G,"GetTargetByName",function(self,name,retry)
        local s=current
        if captureLesson(s) and s.owner==self then
            s.skipOwner=nil
            -- The original dorm shortcut was replaced by the stronghold button.
            if s.id==134 and name=="btnDorm" and not U.GameObject.Find("btnDorm")
                    and U.GameObject.Find("Btn_MotherBase") then
                name="Btn_MotherBase"
            end
        end
        if s and s.owner==self and formation(s) then
            reset(s)
            s.serial=s.serial+1
            s.name=tostring(name)
            if s.name~="Items4" then s.accepted=false; s.duplicates=0 end
            -- Course 9 contains three consecutive Items4/150069 entries.
            -- Only collapse trailing hints after a real increase in team size.
            if s.id==9 and s.name=="Items4" and s.accepted and s.duplicates<2 then
                s.duplicates=s.duplicates+1
                defer(s,"duplicate")
            end
        end
        return self:GetTargetByName(name,retry)
    end)
    -- Use the rect the native guide resolved for the current team and frame.
    -- Only its own overlay can pass through, and only within the highlighted
    -- target. No synthetic button presses or hard-coded screen coordinates.
    local function pointer(s,tr)
        if not alive(tr) or not tr.gameObject.activeInHierarchy then release(s);s.target=nil;return end
        if not alive(s.group) then
            local owner=s.owner
            if tr:IsChildOf(owner.transform) then s.target=nil;return end
            local group=owner:GetComponent(typeof(U.CanvasGroup))
            if not alive(group) then group=owner.gameObject:AddComponent(typeof(U.CanvasGroup)) end
            s.group=group
        end
        local canvas=tr:GetComponentInParent(typeof(U.Canvas))
        local cam=nil
        if alive(canvas) then cam=canvas.rootCanvas.worldCamera end
        if U.RectTransformUtility.RectangleContainsScreenPoint(tr,U.Input.mousePosition,cam) then
            if not s.pass then s.wasBlocking=s.group.blocksRaycasts; s.pass=true end
            s.group.blocksRaycasts=false
        else release(s) end
    end
    hook(G,"Mask",function(self,tr)
        self:Mask(tr)
        local s=current
        if s and s.owner==self and formation(s) and (s.name=="Labels" or picks[s.name] or s.name=="SureFormation") then
            s.target=tr
        end
    end)
    -- Input listeners and the native button can report the same gesture.
    -- Coalesce button callbacks only. Automatic non-click transitions remain native.
    local seen=setmetatable({},{__mode="k"})
    local function clicked(self)
        local frame=U.Time.frameCount
        if seen[self]==frame then return end
        seen[self]=frame
        local s=current
        if s and s.owner==self then
            s.lastName=s.name
            reset(s)
            s.last=frame
        end
        return self:OnClickTargetButton()
    end
    hook(G,"OnClickTargetButton",clicked)
    hook(CS.CommonGuideManagerController,"OnClickTargetButton",clicked)
    hook(CS.FormationController,"OnClickCharacterSlot",function(self,slot)
        local s=current
        local serial=s and s.serial
        local result=self:OnClickCharacterSlot(slot)
        if s and s==current and s.serial==serial and formation(s) and s.name=="Labels" then
            defer(s,"slot")
        end
        return result
    end)
    local function count(self) return self:GetEditorGunCount() end
    hook(CS.CommonCharacterMemberSelection,"OnSelectGun",function(self,gun)
        local s=current
        if not formation(s) then return self:OnSelectGun(gun) end
        local afterClick=s.last==U.Time.frameCount and picks[s.lastName]
        if not picks[s.name] and not afterClick then return self:OnSelectGun(gun) end
        local serial=s.serial
        local ok1,n=pcall(count,self)
        local ret=self:OnSelectGun(gun)
        local ok2,m=pcall(count,self)
        if ok1 and ok2 and type(n)=="number" and type(m)=="number" and m>n and s==current then
            if s.id==9 then s.accepted=true end
            if not afterClick and s.serial==serial and picks[s.name] then
                defer(s,"member")
            elseif s.id==9 and s.name=="Items4" and not s.action and s.duplicates<2 then
                s.duplicates=s.duplicates+1
                defer(s,"duplicate")
            end
        end
        return ret
    end)
    local function tick(s)
        local action=s.action
        if action and action.serial==s.serial and action.frame<U.Time.frameCount and s.last~=U.Time.frameCount then
            s.action=nil
            if not alive(s.owner) or not s.owner.gameObject.activeInHierarchy then return end
            s.owner:OnClickTargetButton()
            return
        end
        if s.target then pointer(s,s.target) end
    end
    hook(G,"Update",function(self)
        self:Update()
        local s=current
        if s and s.owner==self and formation(s) then
            local good,err=pcall(tick,s)
            if not good then
                pcall(release,s)
                if not s.warned then s.warned=true;report("formation",err) end
            end
        end
    end)

    local function notify(text)
        pcall(function() CS.CommonController.LightMessageTips(text) end)
    end
    local function node(parent,name,w,h,x,y)
        local go=U.GameObject(name)
        go.layer=parent.gameObject.layer
        local rect=go:AddComponent(typeof(U.RectTransform))
        rect:SetParent(parent,false)
        rect.anchorMin=U.Vector2(.5,.5);rect.anchorMax=rect.anchorMin
        rect.pivot=U.Vector2(.5,.5)
        rect.anchoredPosition=U.Vector2(x,y)
        rect.sizeDelta=U.Vector2(w,h)
        return go,rect
    end
    local function paint(go,color,raycast)
        local image=go:AddComponent(typeof(U.UI.Image))
        image.color=color;image.raycastTarget=raycast
        return image
    end
    -- Preserve the original controls for every tier not redeemed by this UID.
    local function showAid(self)
        local list=self.transform:Find("Main/Scroll/List")
        if not alive(list) then return end
        local stage=aidOwner and aidOwner==owner() and aidStage or 0
        for i=1,3 do
            local item=list:Find("MissionSkipItem"..i)
            local price=alive(item) and item:Find("Price") or nil
            if alive(price) then
                local tag=item:Find("GriffinAidApplied")
                if i<=stage then
                    if not alive(tag) then
                        local go,rect=node(item,"GriffinAidApplied",1,1,0,0)
                        rect.anchorMin=price.anchorMin;rect.anchorMax=price.anchorMax
                        rect.pivot=price.pivot;rect.sizeDelta=price.sizeDelta
                        rect.anchoredPosition=price.anchoredPosition
                        rect.localScale=price.localScale
                        paint(go,U.Color(.08,.19,.20,1),true)
                        local label,area=node(rect,"Text",0,0,0,0)
                        area.anchorMin=U.Vector2.zero;area.anchorMax=U.Vector2.one
                        local text=label:AddComponent(typeof(U.UI.Text))
                        local sample=item:GetComponentInChildren(typeof(U.UI.Text),true)
                        text.font=sample and sample.font or U.Resources.GetBuiltinResource(typeof(U.Font),"Arial.ttf")
                        text.fontSize=42;text.color=U.Color(.57,1,.86,1)
                        text.alignment=U.TextAnchor.MiddleCenter;text.raycastTarget=false
                        text.text="已生效"
                        tag=rect
                    end
                    tag.gameObject:SetActive(true)
                    price.gameObject:SetActive(false)
                elseif alive(tag) then
                    tag.gameObject:SetActive(false)
                    price.gameObject:SetActive(true)
                end
            end
        end
    end
    hook(CS.MissionSkipController,"Init",function(self,...)
        local result=self:Init(...)
        local ok,why=pcall(showAid,self)
        if not ok then report("aid display",why) end
        return result
    end)
    local function settings(self)
        local back=self.btnReturn
        if not alive(back) then back=self end
        local canvas=back:GetComponentInParent(typeof(U.Canvas))
        if not alive(canvas) then canvas=self:GetComponentInChildren(typeof(U.Canvas),true) end
        assert(alive(canvas),"settings canvas")
        local root=canvas.rootCanvas.transform
        local parent=back.transform.parent
        -- Use the return bar if it spans this screen, otherwise the settings canvas.
        while alive(parent) and parent~=root do
            local rect=parent:GetComponent(typeof(U.RectTransform))
            if alive(rect) and rect.rect.width>=root.rect.width*.84 and rect.rect.height>=52 then break end
            parent=parent.parent
        end
        if not alive(parent) then parent=root end
        if alive(parent:Find("GriffinTeachingAssistant")) then return end
        local font
        local texts=self:GetComponentsInChildren(typeof(U.UI.Text),true)
        for i=0,texts.Length-1 do
            local item=texts[i]
            if item.font and tostring(item.text):find("[\228-\233]") then font=item.font; break end
        end
        if not font then font=U.Resources.GetBuiltinResource(typeof(U.Font),"Arial.ttf") end
        local go,rect=node(parent,"GriffinTeachingAssistant",224,52,0,0)
        rect.anchorMin=U.Vector2(.54,1);rect.anchorMax=rect.anchorMin
        rect.anchoredPosition=U.Vector2(0,-math.min(48,parent.rect.height*.5))
        local base=paint(go,U.Color(.12,.13,.14,.96),true)
        local textGO=node(rect,"Title",142,48,-35,0)
        local title=textGO:AddComponent(typeof(U.UI.Text))
        title.font=font;title.fontSize=23;title.text="教学助手"
        title.alignment=U.TextAnchor.MiddleCenter;title.raycastTarget=false
        title.color=U.Color(1,1,1,1)
        local status=node(rect,"State",69,42,72,0)
        local bg=paint(status,U.Color(0,0,0,1),false)
        local caption=node(status.transform,"Value",68,42,0,0)
        local txt=caption:AddComponent(typeof(U.UI.Text))
        txt.font=font;txt.fontSize=23;txt.raycastTarget=false;txt.alignment=U.TextAnchor.MiddleCenter
        local button=go:AddComponent(typeof(U.UI.Button))
        button.targetGraphic=base
        local function draw()
            txt.text=enabled and "开" or "关"
            bg.color=enabled and U.Color(1,.76,.06,1) or U.Color(.34,.36,.39,1)
            txt.color=enabled and U.Color(.09,.09,.09,1) or U.Color(1,1,1,1)
        end
        draw()
        local last=-1
        button.onClick:AddListener(function()
            local frame=U.Time.frameCount
            if frame==last then return end
            last=frame
            local wanted=not enabled
            if not wanted and not (checkOK and legacyOK and commonOK) then
                notify("教学助手未能加载，请重新启动游戏");return
            end
            local good,err=pcall(function()
                file.WriteAllText(path,wanted and "1" or "0")
                assert(read()==wanted,"preference readback")
            end)
            if not good then report("save",err);notify("教学助手设置保存失败");return end
            enabled=wanted
            draw()
            notify(enabled and "教学助手已开启，后续引导按原进度显示" or "教学助手已关闭，保留原有教学进度")
        end)
    end
    hook(CS.SettingController,"Start",function(self)
        self:Start()
        local good,err=pcall(settings,self)
        if not good then report("settings",err) end
    end)
end