-- collapse directories when possible
return {
  "nvim-neo-tree/neo-tree.nvim",
  opts = {
    window = { mappings = { ["|"] = "open_vsplit", ["-"] = "open_split" } },
    filesystem = {
      group_empty_dirs = true,
      scan_mode = "deep",
      filtered_items = {
        hide_dotfiles = false,
        hide_gitignored = false,
        never_show = { ".git", ".DS_Store", "Thumbs.db" },
      },
    },
  },
}
