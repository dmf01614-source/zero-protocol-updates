-- Hongyu / seven login days. A poster click never grants a prize.
do
    local U = CS.UnityEngine
    local util = require 'xlua.util'
    local folder = U.Application.dataPath .. "/../../runtime/terminal-ui/hyweek-"
    local active
    local function node(parent, name)
        local go = U.GameObject(name)
        go.layer = parent.gameObject.layer
        local r = go:AddComponent(typeof(U.RectTransform))
        r:SetParent(parent, false)
        return r
    end
    local function paint(parent, name, x,y,w,h, tex)
        local r = node(parent,name)
        r.anchorMin, r.anchorMax, r.pivot = U.Vector2(0,1),U.Vector2(0,1),U.Vector2(0,1)
        r.anchoredPosition, r.sizeDelta = U.Vector2(x,-y),U.Vector2(w,h)
        local im = r.gameObject:AddComponent(typeof(U.UI.RawImage))
        im.texture, im.raycastTarget = tex,false
        return im
    end
    local function crop(im,x,y,w,h)
        im.uvRect = U.Rect(x/1400,(1500-y-h)/1500,w/1400,h/1500)
    end
    local function interact(im, listener)
        im.raycastTarget = true
        local b = im.gameObject:AddComponent(typeof(U.UI.Button))
        b.targetGraphic = im
        b.onClick:AddListener(function()
            local ok, why = pcall(listener)
            if not ok then GF_MOD_ERROR("Hongyu calendar action",why) end
        end)
        return b
    end
    -- Use the source's real aspect ratio. Find the top of the silhouette, including
    -- the ears, instead of sampling the middle of a fixed-size vertical sheet.
    local function portraitUV(tex, w, h)
        local width, height = tex.width, tex.height
        local top = .075
        local function measure()
            for iy=0,55 do
                local count=0
                for ix=0,28 do
                    if tex:GetPixelBilinear(.22+ix*.02, 1-iy/128).a > .45 then
                        count=count+1
                    end
                end
                if count>=2 then top=iy/128; break end
            end
        end
        pcall(measure)
        local bh = math.min(.332*height, width*h/w)
        local bw = bh*w/h
        local x = math.max(0,math.min(width-bw, .505*width-.5*bw))
        local y = math.max(0,math.min(height-bh, top*height-.15*bh))
        return U.Rect(x/width, 1-(y+bh)/height, bw/width, bh/height)
    end

    local function texture(info,name,art)
        local head = art == "0/portrait.png"
        local tex = U.Texture2D(2,2,U.TextureFormat.RGBA32,head)
        table.insert(info.textures,tex)
        local path
        if art then path=U.Application.dataPath .. "/../../runtime/mods/griffin_unit_8037/art/"..art
        else path=folder..name..".png" end
        assert(U.ImageConversion.LoadImage(tex,CS.System.IO.File.ReadAllBytes(path),not head),path)
        if head then tex.filterMode=U.FilterMode.Trilinear end
        tex.wrapMode = U.TextureWrapMode.Clamp
        return tex
    end
    local function close(info)
        if info ~= active then return end
        active = nil
        if info.root and not info.root:Equals(nil) then
            info.root.gameObject:SetActive(false)
            U.Object.Destroy(info.root.gameObject)
        end
        if info.req then info.req:Dispose(); info.req=nil end
        for _,tex in ipairs(info.textures) do U.Object.Destroy(tex) end
    end
    local function label(info,x,y,w,h,size,value,parent)
        local r=node(parent or info.sheet,"Label")
        r.anchorMin,r.anchorMax,r.pivot=U.Vector2(0,1),U.Vector2(0,1),U.Vector2(.5,.5)
        r.anchoredPosition,r.sizeDelta=U.Vector2(x,-y),U.Vector2(w,h)
        local t=r.gameObject:AddComponent(typeof(U.UI.Text))
        t.font=info.font
        t.fontSize=size
        t.alignment=U.TextAnchor.MiddleCenter
        t.horizontalOverflow=U.HorizontalWrapMode.Overflow
        t.verticalOverflow=U.VerticalWrapMode.Overflow
        t.color=U.Color(.19,.09,.12,1)
        t.raycastTarget=false
        t.text=value
        return t
    end
    local function describe(info, im, description)
        info.serial=(info.serial or 0)+1
        local serial=info.serial
        local r=im.transform
        info.caption.text=description
        info.caption.transform.parent.gameObject:SetActive(true)
        info.owner:StartCoroutine(util.cs_generator(function()
            local age=0
            while active==info and age<.30 and serial==info.serial do
                local t=age/.30
                local s=1+.12*math.sin(math.pi*t)*(1-t)
                r.localScale=U.Vector3(s,s,1)
                im.color=U.Color(1,1-.13*(1-t),1-.28*(1-t),1)
                coroutine.yield(nil)
                age=age+math.max(.001,U.Time.unscaledDeltaTime)
            end
            if active~=info or im:Equals(nil) then return end
            if info.focus~=im or serial==info.serial then
                r.localScale=U.Vector3(1,1,1)
                im.color=U.Color.white
            end
            while active==info and serial==info.serial and age<3 do
                coroutine.yield(nil)
                age=age+math.max(.001,U.Time.unscaledDeltaTime)
            end
            if active==info and serial==info.serial then info.caption.transform.parent.gameObject:SetActive(false) end
        end))
        info.focus=im
    end
    local function rewards(info,text,marks)
        local rows={}
        for row in text:gmatch("{[^{}]+}") do
            local day=tonumber(row:match('"day"%s*:%s*([1-7])'))
            local key=row:match('"icon"%s*:%s*"([%w_/]+)"')
            local title=row:match('"label"%s*:%s*"([^"]+)"')
            local count=row:match('"quantity"%s*:%s*(%d+)')
            if day and key and title and count then
                rows[day]=rows[day] or {}
                table.insert(rows[day],{icon=key,title=title,n=count})
            end
        end
        for i=1,7 do assert(rows[i] and #rows[i]>0,"missing reward "..i) end
        for i,items in ipairs(rows) do
            for j,it in ipairs(items) do
                local x,y,w,h
                if i%2==1 then
                    local left=632+231*(i-1)/2
                    local size=({26,21,19,23})[(i+1)/2]
                    label(info,left+107,559,210,36,size,it.title)
                    if i==1 then x,y,w,h=left+107,444,210,176
                    else x,y,w,h=left+107,440,180,180 end
                else
                    local span=#items==2 and 76 or 43
                    x=754+308*(i/2-1)+(j-(#items+1)/2)*span
                    y,w,h=670,42,42
                    label(info,x,703,span,21,16,(#items<4 and "×" or "")..it.n)
                end
                local r=node(info.sheet,"Day"..i.."_"..j)
                r.anchorMin,r.anchorMax,r.pivot=U.Vector2(0,1),U.Vector2(0,1),U.Vector2(.5,.5)
                r.anchoredPosition,r.sizeDelta=U.Vector2(x,-y),U.Vector2(w,h)
                local im
                if it.icon=="Own8037" then
                    im=r.gameObject:AddComponent(typeof(U.UI.RawImage))
                    im.texture=texture(info,nil,"0/portrait.png")
                    im.uvRect=portraitUV(im.texture,w,h)
                    im.texture:Apply(true,true)
                elseif it.icon:match("^Equip/GkEq%d+$") then
                    im=r.gameObject:AddComponent(typeof(U.UI.RawImage))
                    im.texture=texture(info,nil,"assets/equip/"..it.icon:sub(7)..".png")
                else
                    im=r.gameObject:AddComponent(typeof(U.UI.Image))
                    im.sprite=CS.CommonController.LoadPngCreateSprite("Pics/Icons/"..it.icon)
                    im.preserveAspect=true
                end
                local status=({["0"]="未解锁",["1"]="待领取",["2"]="已领取"})[marks:sub(i,i)]
                local caption="第"..i.."天    "..it.title.."  ×"..it.n.."    ·    "..status
                interact(im,function() describe(info,im,caption) end)
            end
        end
    end
    local function show(info, day, marks)
        crop(info.count,954,150*day,153,150)
        crop(info.days,0,150*day+35,920,94)
        for i,im in ipairs(info.tags) do
            local mode = tonumber(marks:sub(i,i))
            if i%2==1 then crop(im,1200,220+48*mode,154,40)
            else crop(im,1200,470+48*mode,77,38) end
            im.raycastTarget = mode==1
        end
    end
    local function request(info)
        local uid = tostring(CS.GameData.userInfo.userId)
        if uid ~= info.uid or not uid:match("^%d+$") then return close(info) end
        local req = U.Networking.UnityWebRequest.Get("{{LOCAL_BASE}}gfoffline/hongyu-week?uid="..uid)
        info.req = req
        req.timeout = 4
        req:SendWebRequest()
        while active==info and not req.isDone do coroutine.yield(nil) end
        if active~=info then return end
        local text = req.responseCode==200 and req.downloadHandler.text or ""
        req:Dispose()
        info.req = nil
        if uid~=tostring(CS.GameData.userInfo.userId) then return close(info) end
        local day = tonumber(text:match('"day"%s*:%s*([0-7])'))
        local marks = text:match('"marks"%s*:%s*"([012]+)"')
        if day and marks and #marks==7 and uid==text:match('"uid"%s*:%s*"(%d+)"') then
            show(info,day,marks)
            local ok,why=pcall(rewards,info,text,marks)
            if not ok then GF_MOD_ERROR("Hongyu icons",why) end
            return true
        end
    end
    local function create(owner, info)
        local canvas = owner.transform:GetComponentInParent(typeof(U.Canvas)).rootCanvas.transform
        local frame = node(canvas, "HongyuWeek")
        info.root = frame
        frame.anchorMin, frame.anchorMax = U.Vector2(0,0),U.Vector2(1,1)
        frame.offsetMin, frame.offsetMax = U.Vector2.zero,U.Vector2.zero
        local bg = frame.gameObject:AddComponent(typeof(U.UI.Image))
        bg.color, bg.raycastTarget = U.Color(0.05,0.015,0.04,0.84),true
        local sheet = node(frame,"Calendar")
        sheet.anchorMin,sheet.anchorMax,sheet.pivot = U.Vector2(.5,.5),U.Vector2(.5,.5),U.Vector2(.5,.5)
        sheet.sizeDelta,sheet.anchoredPosition = U.Vector2(1600,900),U.Vector2.zero
        local scale = math.min(canvas.rect.width/1600,canvas.rect.height/900)*.97
        assert(scale>0,"empty canvas")
        sheet.localScale = U.Vector3(scale,scale,1)
        info.sheet,info.owner=sheet,owner
        local sample=canvas:GetComponentInChildren(typeof(U.UI.Text),true)
        if sample then info.font=sample.font end
        if not info.font then info.font=U.Resources.GetBuiltinResource(typeof(U.Font),"Arial.ttf") end
        local base = paint(sheet,"Rewards",0,0,1600,900,texture(info,"page"))
        base.raycastTarget = true
        local tex = texture(info,"atlas")
        info.count = paint(sheet,"Count",1300,92,153,150,tex)
        info.days = paint(sheet,"Progress",631,716,920,94,tex)
        local back = paint(sheet,"Close",1489,43,76,76,tex)
        crop(back,1108,17,76,76)
        interact(back,function() close(info) end)
        local function mailbox()
            if active~=info or info.uid~=tostring(CS.GameData.userInfo.userId) then return close(info) end
            local page=CS.GameData.GetCarnivalGotoPage("mail",257)
            if page==nil then page=CS.GameData.listCarnivalGotoPage:GetDataById(257) end
            assert(page,"mail page")
            close(info)
            CS.CommonController.QuickJump(page,nil,nil)
        end
        local open = paint(sheet,"Mail",1290,815,250,60,tex)
        crop(open,925,1380,250,60)
        interact(open,mailbox)
        for i=1,7 do
            local im
            if i%2==1 then im=paint(sheet,"Reward"..i,662+231*(i-1)/2,580,154,40,tex)
            else im=paint(sheet,"Supply"..i,843+308*(i/2-1),663,77,38,tex) end
            interact(im,mailbox)
            info.tags[i]=im
        end
        local hint=node(sheet,"DayDetails")
        hint.anchorMin,hint.anchorMax,hint.pivot=U.Vector2(0,1),U.Vector2(0,1),U.Vector2(0,1)
        hint.anchoredPosition,hint.sizeDelta=U.Vector2(632,-816),U.Vector2(640,58)
        local panel=hint.gameObject:AddComponent(typeof(U.UI.Image))
        panel.color,panel.raycastTarget=U.Color(.35,.05,.12,1),false
        info.caption=label(info,320,29,635,56,25,"",hint)
        info.caption.color=U.Color(1,.965,.87,1)
        hint.gameObject:SetActive(false)
        show(info,8,"3333333")
        owner:StartCoroutine(util.cs_generator(function()
            for attempt=1,2 do
                if info~=active then return end
                local ok,done=pcall(request,info)
                if ok and done then return end
                if info.req then info.req:Dispose(); info.req=nil end
                if not ok then GF_MOD_ERROR("Hongyu progress",done) end
                coroutine.yield(nil)
            end
            if info==active then
                crop(info.days,0,1360,920,120)
                GF_MOD_ERROR("Hongyu progress","unavailable")
            end
        end))
    end
    function GF_HONGYU_WEEK(owner)
        if active then close(active) end
        local info={textures={},tags={},uid=tostring(CS.GameData.userInfo.userId)}
        active=info
        local ok,why=pcall(create,owner,info)
        if not ok then close(info); GF_MOD_ERROR("Hongyu week",why) end
    end
end
