return {
  "stevearc/conform.nvim",
  opts = {
    formatters_by_ft = { helm = { "helmfmt" } },
    formatters = { helmfmt = { command = "helmfmt", args = { "--stdout" } } },
  },
}
