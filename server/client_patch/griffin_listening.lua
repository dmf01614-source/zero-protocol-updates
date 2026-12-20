-- CN 30810, Intelligence Center. Each device face uses its own native
-- label's click and drag handlers. Coordinates are relative to the label.
do
    local U=CS.UnityEngine
    local panel=CS.DormEstablishFloatingUIController
    local faces={
        ["501"]={"GriffinListeningDesk", .09,-2.05,.96,-.40},
        ["503"]={"GriffinRecorder",      .01,-2.25,.93,-.55},
        ["603"]={"GriffinTraining",     -.43,-1.95,.96,-.46},
    }
    local function attach(self)
        local tr=self.transform
        local face=faces[tr.name]
        if not face or not tr.parent or tr.parent.name~="EstablishUIHolder" then return end
        if tr:Find(face[1]) then return end
        local hit=U.GameObject(face[1])
        hit.layer=tr.gameObject.layer
        local rect=hit:AddComponent(typeof(U.RectTransform))
        rect:SetParent(tr,false)
        rect.anchorMin=U.Vector2(face[2],face[3])
        rect.anchorMax=U.Vector2(face[4],face[5])
        rect.offsetMin=U.Vector2.zero
        rect.offsetMax=U.Vector2.zero
        rect:SetAsFirstSibling()
        local image=hit:AddComponent(typeof(U.UI.Image))
        image.color=U.Color(0,0,0,0)
        image.raycastTarget=true
    end
    xlua.private_accessible(panel)
    require('xlua.util').hotfix_ex(panel,"Start",function(self)
        local ret=self:Start()
        local ok,err=pcall(attach,self)
        if not ok then GF_MOD_ERROR("intelligence facility",err) end
        return ret
    end)
end
