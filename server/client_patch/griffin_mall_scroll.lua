-- CN 30810, outfit gift packs. The tag strip has its own ScrollRect.
-- A goods-list refresh must not pull a manually scrolled strip back to the old tag.
do
    local function install()
        local Tag, U = CS.MallSkinDisplayItemListTag, CS.UnityEngine
        local util = require 'xlua.util'
        xlua.private_accessible(Tag)
        local classes = {}
        local function reveal(tr)
            local list = tr:GetComponentInParent(typeof(U.UI.ScrollRect))
            if list == nil or not list.vertical or list.content == nil then return end
            if list.content:GetInstanceID() ~= tr.parent:GetInstanceID() then return end
            local view = list.viewport or list.transform
            local canvas = tr:GetComponentInParent(typeof(U.Canvas))
            local cam = canvas and canvas.rootCanvas.worldCamera or nil
            if U.RectTransformUtility.RectangleContainsScreenPoint(view,U.Input.mousePosition,cam)
                or math.abs(list.velocity.y) > 1 then return end
            local bounds, row = view.rect, tr.rect
            local range = list.content.rect.height - bounds.height
            if range <= 0 then return end
            local function project(y)
                return view:InverseTransformPoint(tr:TransformPoint(U.Vector3(0,y,0))).y
            end
            local top, bottom = project(row.yMax), project(row.yMin)
            local dy = 0
            if bottom < bounds.yMin - .5 then dy = bounds.yMin - bottom
            elseif top > bounds.yMax + .5 then dy = bounds.yMax - top end
            if dy ~= 0 then
                local pos = list.verticalNormalizedPosition
                local target = math.max(0, math.min(1, pos - dy / range))
                if math.abs(pos-target) > .0001 then list.verticalNormalizedPosition = target end
            end
        end
        util.hotfix_ex(Tag, 'Init', function(self,index,group,selected,title)
            self:Init(index,group,selected,title)
            if index == 0 then classes = {} end
            classes[self:GetInstanceID()] = group
        end)
        local reported = false
        local function selectTag(self,group)
            local key = classes[self:GetInstanceID()]
            if key == nil then return false end
            local mark = self.select
            if mark == nil then return false end
            local selected = key == group
            if mark.activeSelf == selected then return true end
            mark:SetActive(selected)
            if selected and self.gameObject.activeInHierarchy then reveal(self.transform) end
            return true
        end
        util.hotfix_ex(Tag, 'UpdateSelectState', function(self,group)
            local ok, handled = pcall(selectTag,self,group)
            if not ok and not reported then
                reported=true
                GF_MOD_ERROR('outfit tag',tostring(handled))
            end
            if not ok or not handled then return self:UpdateSelectState(group) end
        end)
    end
    local ok, err = pcall(install)
    if not ok then GF_MOD_ERROR('outfit tags',tostring(err)) end
end
