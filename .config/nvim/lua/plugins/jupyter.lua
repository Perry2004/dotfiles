local function run_cell()
  local marker = [[^#\s*%%]]
  local first = vim.fn.search(marker, "bcnW") + 1
  local next_cell = vim.fn.search(marker, "nW")
  local last = next_cell == 0 and vim.fn.line("$") or next_cell - 1
  if first <= last then
    vim.fn.MoltenEvaluateRange(first, last)
  end
end

return {
  -- Jupytext handles BufReadCmd itself, bypassing LazyFile on notebook startup.
  { "neovim/nvim-lspconfig", ft = "python" },
  {
    "GCBallesteros/jupytext.nvim",
    event = "BufReadCmd *.ipynb",
    opts = {
      custom_language_formatting = {
        R = { extension = "R", style = "hydrogen", force_ft = "r" },
        r = { extension = "R", style = "hydrogen", force_ft = "r" },
      },
    },
  },
  {
    "benlubas/molten-nvim",
    lazy = false,
    build = ":UpdateRemotePlugins",
    init = function()
      vim.g.molten_image_provider = "snacks.nvim"
      vim.g.molten_output_virt_lines = true
      vim.g.molten_auto_open_output = false
      vim.g.molten_wrap_output = true
      vim.g.molten_virt_text_output = true
      vim.g.molten_virt_lines_off_by_1 = true
    end,
    keys = {
      { "<leader>mi", "<cmd>MoltenInit<cr>", desc = "Initialize Kernel" },
      { "<leader>mc", run_cell, desc = "Run Cell" },
      { "<leader>mv", ":<C-u>MoltenEvaluateVisual<cr>gv", mode = "x", desc = "Run Selection" },
      { "<leader>ms", "<cmd>MoltenShowOutput<cr>", desc = "Show Output" },
    },
  },
}
