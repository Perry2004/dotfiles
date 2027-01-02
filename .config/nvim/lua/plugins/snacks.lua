return {
  "folke/snacks.nvim",
  opts = { image = { enabled = true } },
  keys = {
    {
      "<leader>op",
      function()
        local path = vim.api.nvim_buf_get_name(0)
        if not path:lower():match("%.pdf$") then
          path = vim.fn.expand("<cfile>:p")
        end
        if not path:lower():match("%.pdf$") or vim.fn.filereadable(path) ~= 1 then
          return vim.notify("Open a PDF or place the cursor on a PDF path", vim.log.levels.WARN)
        end
        if vim.env.TMUX then
          local tdf = vim.fn.exepath("tdf")
          if tdf == "" then
            return vim.notify("tdf not found on PATH", vim.log.levels.ERROR)
          end
          vim.fn.jobstart({ "tmux", "new-window", "-n", vim.fn.fnamemodify(path, ":t"), tdf, path })
        else
          vim.ui.open(path)
        end
      end,
      desc = "Open PDF in tdf",
    },
  },
}
