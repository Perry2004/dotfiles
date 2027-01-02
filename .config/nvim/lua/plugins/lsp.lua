return {
  {
    "neovim/nvim-lspconfig",
    opts = {
      inlay_hints = { enabled = true },
      codelens = { enabled = true },
      -- lang.java already enables java.inlayHints.parameterNames = "all".
      servers = {
        gopls = {
          settings = {
            gopls = {
              hints = { ignoredError = true },
            },
          },
        },
        basedpyright = {
          settings = {
            basedpyright = {
              analysis = {
                typeCheckingMode = "standard",
                inlayHints = {
                  variableTypes = true,
                  callArgumentNames = true,
                  functionReturnTypes = true,
                  genericTypes = true,
                },
              },
            },
          },
        },
        vtsls = {
          settings = {
            typescript = {
              inlayHints = {
                parameterNames = { enabled = "all" },
                variableTypes = { enabled = true },
              },
            },
          },
        },
        lua_ls = {
          settings = {
            Lua = {
              hint = {
                setType = true,
                paramName = "All",
                arrayIndex = "Auto",
              },
            },
          },
        },
      },
    },
  },
  { "soulis-1256/eagle.nvim", event = "VeryLazy", opts = {} },
}
