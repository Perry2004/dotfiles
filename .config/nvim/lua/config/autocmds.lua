vim.api.nvim_create_user_command("Home", function()
  require("snacks").dashboard.open()
end, { desc = "Open LazyVim Dashboard (Home)" })

vim.api.nvim_create_user_command("BufCloseAll", ":%bd", {
  desc = "Close all listed buffers",
})

vim.api.nvim_create_autocmd("FileType", {
  pattern = "*",
  callback = function()
    vim.opt_local.spell = false
  end,
})

-- Automatically save modified files when focus is lost
vim.api.nvim_create_autocmd("FocusLost", {
  desc = "Save modified files on focus loss",
  callback = function()
    for _, buf in ipairs(vim.api.nvim_list_bufs()) do
      local bo = vim.bo[buf]
      if
        vim.api.nvim_buf_is_loaded(buf)
        and bo.modified
        and bo.buftype == ""
        and not bo.readonly
        and bo.modifiable
        and vim.api.nvim_buf_get_name(buf):match("^/")
      then
        vim.api.nvim_buf_call(buf, function()
          vim.cmd("silent! update")
        end)
      end
    end
  end,
})
