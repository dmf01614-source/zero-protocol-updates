-- The welcome letters share small IDs across accounts. The native mailbox
-- checks a global string using Contains(id), so "10" also matches "1".
-- Namespace only these letters. Honor the server's read bit and the native
-- mail type, expiry, deletion and reward checks.
do
    local function install()
        local Mail, Data = CS.Mail, CS.Data
        local util = require 'xlua.util'
        xlua.private_accessible(Mail)
        xlua.private_accessible(Data)
        local titles = {["1"]="欢迎报到，指挥官",["2"]="装备制造委托",["10"]="灰域探查许可"}
        local reading, bindings = nil, {}
        local function owner()
            local user=CS.GameData.userInfo
            local uid=user and tostring(user.userId) or ""
            if uid:match("^%d+$") and uid~="0" then return uid end
        end
        local function identify(m)
            local id=tostring(m:GetID())
            if not titles[id] then return nil end
            local uid=owner()
            if not uid then return nil end
            if m.title==titles[id] or string.find(m.content or "", "红酒巧克力大列巴",1,true) then
                return {uid=uid,id=id}
            end
            bindings[id]=nil
        end
        local function writeKey(key,value)
            local row=bindings[value]
            if row and row.key==key and row.uid==owner() then return row.scoped end
            return key
        end
        util.hotfix_ex(Data,"SetPlayerPrefStrings",function(key,value)
            return Data.SetPlayerPrefStrings(writeKey(key,value),value)
        end)
        util.hotfix_ex(Data,"DelPlayerPrefStrings",function(key,value)
            return Data.DelPlayerPrefStrings(writeKey(key,value),value)
        end)
        util.hotfix_ex(Data,"GetPlayerPrefStringsExists",function(key,value)
            local row=reading
            if row and row.id==value then
                row.key=key
                row.scoped=key..".ZeroProtocol.Welcome."..row.uid.."."..row.id
                bindings[value]=row
                return Data.GetPlayerPrefStringsExists(row.scoped,value)
            end
            return Data.GetPlayerPrefStringsExists(key,value)
        end)
        local function nativeRead(m) return m.ifRead end
        util.hotfix_ex(Mail,"get_ifRead",function(self)
            local ok,row=pcall(identify,self)
            if not ok or not row then return self.ifRead end
            local saved=reading
            reading=row
            local success,flag=pcall(nativeRead,self)
            reading=saved
            if not success then error(flag) end
            return flag
        end)
    end
    local ok,err=pcall(install)
    if not ok then GF_MOD_ERROR("welcome mail",tostring(err)) end
end
