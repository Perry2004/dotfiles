# DotFiles

``` sh
.
├── .config
│   ├── mise
│   │   └── config.toml
│   ├── nvim # Neovim/LazyVim config linked to ~/.config/nvim.
│   │   ├── .neoconf.json # neoconf workspace settings.
│   │   ├── init.lua
│   │   ├── lazy-lock.json
│   │   ├── lazyvim.json # LazyVim feature config.
│   │   ├── lua
│   │   │   ├── config
│   │   │   │   ├── autocmds.lua
│   │   │   │   ├── keymaps.lua
│   │   │   │   ├── lazy.lua
│   │   │   │   └── options.lua
│   │   │   └── plugins
│   │   │       ├── colorscheme.lua # Auto-switching Tokyonight colorscheme.
│   │   │       ├── copilot.lua # GitHub Copilot config.
│   │   │       ├── example.lua
│   │   │       ├── markdown.lua
│   │   │       ├── neo-tree.lua
│   │   │       ├── statuscol.lua
│   │   │       ├── toggleterm.lua
│   │   │       └── wakatime.lua
│   │   └── stylua.toml
│   └── yazi
│       └── yazi.toml # Yazi file manager config.
├── .gitconfig
├── .gitignore
├── .gitignore_global
├── .skhdrc # skhd hotkeys for yabai.
├── .tmux.conf # tmux configs, tpm plugins, theme, session restore and keybindings.
├── .vimrc # Minimal sane default Vim config.
├── .yabairc # yabai layout and opacity settings.
├── .zshrc # zsh configuration with oh-my-zsh.
├── README.md
├── agents
│   ├── antigravity # Gateway and CLI preferences.
│   ├── codex # Portable Codex settings.
│   ├── pi # Pi settings and the llm-proxy extension.
│   ├── harness-sync.py # Merge settings for installed harnesses.
│   └── AGENTS.md # Shared global custom instructions linked to installed harnesses.
├── ghostty-config # Ghostty terminal settings with tmux integration.
├── firefox
│   └── userChrome.css # Firefox UI tweaks; hides extension-page labels.
├── k9s
│   ├── config.yaml
│   └── skins
│       └── skin.yaml # Rose Pine k9s color theme.
├── mcp
│   ├── mcp-sync.py # Sync mcp/servers.json across harnesses.
│   └── servers.json # Canonical MCP server definitions synced across harnesses.
├── skills
│   ├── skills-sync.py # Sync dotfiles/skills across harnesses.
│   └── skills.json # Canonical remote skill definitions and overrides.
├── scripts
│   ├── archive
│   │   ├── load-dotfiles.sh # Legacy copy/load script.
│   │   └── save-dotfiles.sh # Legacy copy/save script.
│   └── setup-symlinks.sh # Link all managed dotfiles into their expected locations.
└── vscode
    ├── chatLanguageModels.json
    ├── keybindings.json # VSCode keybindings inspired by LazyVim.
    ├── mcp.json
    └── settings.json
```
## Scripts

- `scripts/setup-symlinks.sh`: Links all managed dotfiles from this repo into the expected macOS locations under `$HOME` and app support folders. Existing nonmatching files are moved to `backups/<timestamp>/` before links are created.
  - VS Code `sync/` and `globalStorage/` are intentionally ignored because VS Code writes generated state there.
  - k9s is linked file-by-file so generated cluster state and logs stay outside the repo.
  - Firefox's active default profile is detected from `profiles.ini` before `firefox/userChrome.css` is linked.
- `scripts/archive/load-dotfiles.sh`: Legacy copy/load script kept for archive.
- `scripts/archive/save-dotfiles.sh`: Legacy copy/save script kept for archive.
