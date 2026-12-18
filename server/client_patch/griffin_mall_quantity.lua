-- CN 30810. The quantity control calls GetMaxAffordNumForGem on both
-- plus and minus. Its flat-price branch divides the wallet by gemPrice.
-- Zero cost removes only the wallet bound. QuickPurchaseBox still applies
-- the remaining quota, per-order maximum and construction capacity.
do
    local function install()
        local good = CS.MallGood
        xlua.private_accessible(good)
        require("xlua.util").hotfix_ex(good, "GetMaxAffordNumForGem", function(self)
            if self.gemPrice == 0 then return 2147483647 end
            return self:GetMaxAffordNumForGem()
        end)
    end
    local ok, why = pcall(install)
    if not ok then GF_MOD_ERROR("mall quantity", why) end
end
