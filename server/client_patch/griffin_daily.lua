-- CN 30810. OpenPresentBox and QuickGetResourceInQuests normally force
-- factory animations. Keep the native inventory insertion and the calling
-- screen's own reward popup for the marked exploration replies.
do
    if CS.UnityEngine.Application.dataPath:gsub("\\", "/"):match("/GrilsFrontLine_Data$") then
        local function install()
            local packageType = CS.Package
            xlua.private_accessible(packageType)
            local function daily(self)
                local data = self.jsonData
                return data ~= nil and data:Contains("daily_inventory")
            end
            require("xlua.util").hotfix_ex(packageType, "GetPackage",
                function(self, source, extra, force, playNow, mail, json, limit)
                    if force and (source == "presentBox" or source == "Quest") then
                        local ok, marked = pcall(daily, self)
                        if ok and marked then force = false end
                    end
                    return self:GetPackage(source, extra, force, playNow, mail, json, limit)
                end)
        end
        local ok, err = pcall(install)
        if not ok then GF_MOD_ERROR("CN exploration rewards", err) end
    end
end

-- A relog recreates the map's team objects. The surviving auto steps
-- already have the new controllers but can retain the old team references.
-- FindMoveStep compares those references before allocating action points.
do
    local function install()
        local auto = CS.DeploymentAutoBattleController
        local background = CS.DeploymentBackgroundController
        xlua.private_accessible(auto)
        xlua.private_accessible(background)
        xlua.private_accessible(CS.DeploymentAutoMoveStep)
        local function rebind(step, controllers, id, kind)
            if not controllers or id <= 0 or step.teamId ~= id or step:GetID() ~= id then return end
            local old = step.deploymentTeam
            if not old or old:GetType().Name ~= kind then return end
            for i = 0, controllers.Count - 1 do
                local controller = controllers[i]
                if controller and controller == step.teamController and controller.teamId == id then
                    local live = controller.deploymentTeam
                    if live and live ~= old and live:GetType().Name == kind then
                        step.deploymentTeam = live
                    end
                    return
                end
            end
        end
        local function sync()
            local bg, steps = background.Instance, auto.currentAutoMoveSteps
            if not bg or not steps then return end
            for i = 0, steps.Count - 1 do
                local step = steps:GetDataByIndex(i)
                if step and step.sangcisTeamId > 0 then
                    rebind(step, bg.sangvisTeams, step.sangcisTeamId, "SangvisTeam")
                elseif step and step.friendTeamId > 0 then
                    rebind(step, bg.playerTeams, step.friendTeamId, "Team")
                end
            end
        end
        require("xlua.util").hotfix_ex(auto, "CheckAllTeamStepAp", function()
            local ok, err = pcall(sync)
            if not ok then GF_MOD_ERROR("auto step teams", err) end
            return auto.CheckAllTeamStepAp()
        end)
    end
    if CS.UnityEngine.Application.dataPath:gsub("\\", "/"):match("/GrilsFrontLine_Data$") then
        local ok, err = pcall(install)
        if not ok then GF_MOD_ERROR("auto step binding", err) end
    end
end

-- The stock exploration client only sees a static prize template.
-- Apply the one server-issued fairy record, without replaying cost or rewards.
do
    local function install()
        local Shop = CS.ExploreMall
        xlua.private_accessible(Shop)
        require("xlua.util").hotfix_ex(Shop, "RequestExchangeHandle", function(self, data)
            self:RequestExchangeHandle(data)
            if data == nil or not data.IsObject or not data:Contains("weekly_fairy") then return end
            local ok, err = pcall(function()
                local receipt = data:GetValue("weekly_fairy")
                local id = tonumber(receipt:GetValue("instance"):ToString())
                local roster = CS.GameData.listFairy
                if id == nil or id <= 0 or roster:GetDataById(id) ~= nil then return end
                local package = CS.Package(receipt:GetValue("package"))
                package:GetPackage("presentBox", nil, false, false, false, nil, false)
                if roster:GetDataById(id) == nil then error("missing fairy after exchange " .. id) end
                print("[gf-offline] exploration fairy received " .. id)
            end)
            if not ok then GF_MOD_ERROR("exploration exchange", err) end
        end)
    end
    local ok, err = pcall(install)
    if not ok then GF_MOD_ERROR("exploration exchange registration", err) end
end


-- Keep the actual season rewards and the two supply offers. These two
-- images are optional promo layers, including the offline error posters.
do
    local ok, err = pcall(function()
        local Panel = CS.PassOrderController
        xlua.private_accessible(Panel)
        require("xlua.util").hotfix_ex(Panel, "ChangeSprite", function(self)
            local backdrop, poster = self.img_BgpassContent, self.imgSkinBg
            if backdrop then backdrop.enabled = false end
            if poster then poster.enabled = false end
        end)
    end)
    if not ok then GF_MOD_ERROR("pass promo",err) end
end


-- The pass page reads MallGood.displayPrice without building a mall card.
-- Format its six native slots in the same currency as the local confirmation.
do
    local function install()
        local Box = CS.PassBuyPassBoxController
        xlua.private_accessible(Box)
        local slots
        local function prices(panel)
            if not slots then
                local fields = panel:GetType():GetFields(CS.System.Reflection.BindingFlags.__CastFrom(54))
                slots = {}
                for i=0,fields.Length-1 do
                    if fields[i].FieldType.Name=="MallGood" then slots[#slots+1]=fields[i] end
                end
            end
            for _,field in ipairs(slots) do
                local good = field:GetValue(panel)
                if good and tonumber(good.gemValue) and good.gemValue > 0 then
                    good.displayPrice = tostring(good.gemValue).." 钻石"
                end
            end
        end
        require("xlua.util").hotfix_ex(Box, "InitSixGood", function(self)
            self:InitSixGood()
            local ok, why = pcall(prices,self)
            if not ok then GF_MOD_ERROR("pass prices",why) end
        end)
    end
    local ok, why = pcall(install)
    if not ok then GF_MOD_ERROR("pass price registration",why) end
end


-- 30810 still reads both daily and weekly arrays and has native daily row/claim methods.
-- Bind both to the shared quest scroll. Keep weekly locks, the pass and progress boxes.
do
    local function install()
        local util = require("xlua.util")
        local Panel, Row = CS.DailyWeekQuestCtrl, CS.DWQuestLableCtrl
        local Data, Item = CS.DailyWeeklyQuestData, CS.DailyWeekItem
        for _, cls in ipairs({Panel, Row, Data, Item, CS.DailyQuestInfo, CS.DailyQuestOverallInfo}) do
            xlua.private_accessible(cls)
        end
        local function textAt(root, path, value)
            local node = root:Find(path)
            if node ~= nil then
                local text = node:GetComponent(typeof(CS.UnityEngine.UI.Text))
                if text ~= nil then text.text = value end
            end
        end
        local function readDaily(makeRows)
            local data = Data.Instance
            local info = data and data.dailyQuestAllInfo
            local ids = info and info.DailyArr
            local ready, todo, done = {}, {}, {}
            if ids == nil then return ready, todo, done end
            for i = 0, ids.Length - 1 do
                local id = ids[i]
                local def = CS.GameData.listDailyQuestInfo:GetDataById(id)
                if def ~= nil then
                    local claimed = info:CheckQuestAccomplish(id)
                    local list = claimed and done or (def.IsAccomplished and ready or todo)
                    if makeRows then
                        local item = Item()
                        item.isDaily, item.dailyInfo, item.refresh_index = true, def, i
                        list[#list + 1] = item
                    elseif list == ready then
                        ready[1] = true
                        break
                    end
                end
            end
            return ready, todo, done
        end
        local function dailyPrize()
            local mails = CS.GameData.listMail
            if mails == nil then return nil end
            for i=0,mails.Count-1 do
                local m = mails:GetDataByIndex(i)
                if m ~= nil and m.type == CS.MailType.dailyQuest and not m.ifGet then return m end
            end
        end
        local function claimButton(self)
            local hasTask = self.exixtsCompleteQuest
            local prize = not hasTask and dailyPrize()
            local button = self.btnCompleteAllQuest
            if button ~= nil then
                local enabled = hasTask or (prize ~= nil and prize ~= false)
                button.gameObject:SetActive(enabled)
                if enabled then
                    textAt(button.transform,"Text_CS",hasTask and "一键完成" or "领取日奖")
                end
            end
        end
        local function insertDaily(self)
            local ready, todo, done = readDaily(true)
            if #ready + #todo + #done == 0 then return end
            local rows = self.QuestListDatas
            local original, weekReady, rest = {}, {}, {}
            for i=0,rows.Count-1 do
                local entry = rows[i]
                original[#original+1] = entry
                if not entry.isDaily then
                    local info = entry.weekInfo
                    local group = info and not info.IsReceived and info.IsAccomplished and weekReady or rest
                    group[#group+1] = entry
                end
            end
            local function fill(groups)
                rows:Clear()
                for _,group in ipairs(groups) do
                    for i=1,#group do rows:Add(group[i]) end
                end
            end
            local ok, err = pcall(fill,{ready, weekReady, todo, rest, done})
            if not ok then fill({original}); error(err) end
            self.exixtsCompleteQuest = self.exixtsCompleteQuest or #ready > 0
            print("[ZeroProtocol] quest list daily=" .. (#ready+#todo+#done) .. " weekly=" .. (#rest+#weekReady) ..
                  " ready=" .. #ready .. " done=" .. #done)
            claimButton(self)
        end
        util.hotfix_ex(Panel,"InitData",function(self)
            self:InitData()
            local ok, err = pcall(insertDaily,self)
            if not ok then GF_MOD_ERROR("daily list",err) end
        end)
        util.hotfix_ex(Row,"OnClickReceive",function(self)
            local item = self.questItem
            if item ~= nil and item.isDaily then
                if item.dailyInfo ~= nil and not item.dailyInfo.IsReceived then self:DailyCommplete() end
                return
            end
            return self:OnClickReceive()
        end)
        util.hotfix_ex(Data,"ExistDWQuestAccomplish",function()
            if Data.ExistDWQuestAccomplish() then return true end
            local ok, daily = pcall(readDaily,false)
            return ok and #daily > 0
        end)
        util.hotfix_ex(Panel,"OnClickCompleteAllQuest",function(self)
            if self.exixtsCompleteQuest then return self:OnClickCompleteAllQuest() end
            local prize = dailyPrize()
            if prize ~= nil then
                self.dailyRewardMail = prize
                self:ReceiveDailyPrize()
            end
        end)
        util.hotfix_ex(Panel,"OnGetOneMailHandle",function(self)
            self:OnGetOneMailHandle()
            claimButton(self)
        end)
        util.hotfix_ex(CS.QuestsController,"InitUIElements",function(self)
            self:InitUIElements()
            local ok, err = pcall(function()
                local path = "SideBar/CommonToggleGroupControlller/Daily/"
                textAt(self.transform,path.."txChs","每日/每周")
                textAt(self.transform,path.."txEng","DAILY / WEEKLY")
            end)
            if not ok then GF_MOD_ERROR("daily tab",err) end
        end)
    end
    if CS.UnityEngine.Application.dataPath:gsub(string.char(92),"/"):match("/GrilsFrontLine_Data$") then
        local ok, err = pcall(install)
        if not ok then GF_MOD_ERROR("daily quest registration",err) end
    end
end
