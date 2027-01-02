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
        Snacks.terminal({ "tdf", path }, { win = { position = "float" } })
      end,
      desc = "Open PDF in tdf",
    },
  },
}
