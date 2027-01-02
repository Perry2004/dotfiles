return {
  {
    "akinsho/bufferline.nvim",
    opts = {
      options = {
        always_show_bufferline = true,
        custom_filter = function(buf)
          return vim.api.nvim_buf_get_name(buf) ~= "" or vim.bo[buf].modified
        end,
      },
    },
  },
}
