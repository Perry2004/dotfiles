-- For Copilot's NES
return {
  "folke/sidekick.nvim",
  event = "VeryLazy",
  opts = function()
    LazyVim.cmp.actions.ai_nes = function()
      local nes = require("sidekick.nes")
      if nes.have() and (nes.jump() or nes.apply()) then
        return true
      end
    end
    Snacks.toggle({
      name = "Sidekick NES",
      get = function()
        return require("sidekick.nes").enabled
      end,
      set = function(state)
        require("sidekick.nes").enable(state)
      end,
    }):map("<leader>uN")
    return { nes = { enabled = true } }
  end,
  keys = {
    { "<tab>", LazyVim.cmp.map({ "ai_nes" }, "<tab>"), mode = "n", expr = true },
  },
}
