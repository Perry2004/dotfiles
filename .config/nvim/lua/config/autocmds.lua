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

-- Auto-open Neo-tree on startup unless opening a single file (e.g. `nvim temp.txt`)
local function auto_open_neotree()
  local uis = vim.api.nvim_list_uis()
  if #uis == 0 or (uis[1].stdout_tty and not uis[1].stdin_tty) then
    return
  end
  local argc = vim.fn.argc()
  if argc == 1 then
    local stats = vim.uv.fs_stat(vim.fn.argv(0))
    if not (stats and stats.type == "directory") then
      return
    end
  end
  vim.schedule(function()
    for _, win in ipairs(vim.api.nvim_tabpage_list_wins(0)) do
      if vim.bo[vim.api.nvim_win_get_buf(win)].filetype == "neo-tree" then
        return
      end
    end
    require("neo-tree.command").execute({ action = "show", dir = LazyVim.root() })
  end)
end

if vim.v.vim_did_enter == 1 then
  auto_open_neotree()
else
  vim.api.nvim_create_autocmd("VimEnter", {
    desc = "Auto-open Neo-tree unless opening a single file",
    once = true,
    callback = auto_open_neotree,
  })
end

-- Open Home dashboard in place of the empty [No Name] buffer after closing the last file
vim.api.nvim_create_autocmd("BufDelete", {
  desc = "Show dashboard when last real buffer is closed",
  callback = function(ev)
    vim.schedule(function()
      if vim.v.exiting ~= vim.NIL then
        return
      end
      for _, buf in ipairs(vim.api.nvim_list_bufs()) do
        if buf ~= ev.buf and vim.api.nvim_buf_is_valid(buf) then
          if vim.bo[buf].filetype == "snacks_dashboard" then
            return
          end
          if vim.bo[buf].buflisted and (vim.api.nvim_buf_get_name(buf) ~= "" or vim.bo[buf].modified) then
            return
          end
        end
      end

      for _, win in ipairs(vim.api.nvim_tabpage_list_wins(0)) do
        if vim.api.nvim_win_get_config(win).relative == "" then
          local buf = vim.api.nvim_win_get_buf(win)
          local bo = vim.bo[buf]
          local lines = vim.api.nvim_buf_get_lines(buf, 0, 2, false)
          if
            bo.buftype == ""
            and vim.api.nvim_buf_get_name(buf) == ""
            and not bo.modified
            and #lines <= 1
            and (lines[1] or "") == ""
          then
            local dashboard = Snacks.dashboard
            local saved_wo = {}
            for k in pairs(Snacks.config.styles.dashboard.wo) do
              saved_wo[k] = vim.wo[win][k]
            end
            local dash = dashboard.open({ win = win })
            vim.api.nvim_create_autocmd("BufWinLeave", {
              buffer = dash.buf,
              once = true,
              callback = function()
                vim.schedule(function()
                  if vim.api.nvim_win_is_valid(win) then
                    Snacks.util.wo(win, saved_wo)
                  end
                end)
              end,
            })
            if vim.api.nvim_buf_is_valid(buf) and buf ~= dash.buf then
              pcall(vim.api.nvim_buf_delete, buf, { force = true })
            end
            return
          end
        end
      end
    end)
  end,
})
