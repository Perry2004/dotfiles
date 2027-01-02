-- Options are automatically loaded before lazy.nvim startup
-- Default options that are always set: https://github.com/LazyVim/LazyVim/blob/main/lua/lazyvim/config/options.lua
-- Add any additional options here
vim.opt.cursorcolumn = true
vim.opt.number = false
vim.opt.relativenumber = false
vim.opt.mousemoveevent = true
vim.opt.spell = false
vim.g.lazyvim_prettier_needs_config = true
vim.g.lazyvim_python_lsp = "basedpyright"

-- Point nvim's Python host to the virtual environment created by `jupyter-venv`. `
local bin = vim.fn.stdpath("data") .. "/jupyter-venv/bin"
if vim.fn.executable(bin .. "/python") == 1 then
  vim.g.python3_host_prog = bin .. "/python"
  -- jupytext.nvim invokes the CLI by name. Keep project interpreters first.
  vim.env.PATH = vim.env.PATH .. ":" .. bin
end
