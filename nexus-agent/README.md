# Nexus Agent

遠端節點部署包。這個資料夾裡的檔案就是遠端機器需要同步的最小集合。

目前支援：

- `Claude` 執行與續聊
- `Codex` 執行與續聊
- `Claude` / `Codex` session 列表
- `source=claude|codex` 歷史讀取

## 需要的檔案

把整個 `nexus-agent/` 複製到遠端機器即可，至少包含：

- `agent.py`
- `acp.py`、`acp_settings.py`、`install-acp.sh`
- `requirements.txt`
- `.env.example`
- `agent.service`

## 安裝

```bash
mkdir -p ~/nexus-agent
scp -r hub-machine:~/claude-web/nexus-agent/* ~/nexus-agent/
cd ~/nexus-agent
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
cp .env.example .env
```

## 設定 `.env`

至少要填：

```bash
export HUB_URL=http://your-hub.tailnet.ts.net:8089
export AGENT_PUBLIC_URL=http://this-node.tailnet.ts.net:8001
```

可選設定：

```bash
# export AGENT_NAME=my-node
# export CLAUDE_BIN=/home/youruser/.local/bin/claude
# export CODEX_BIN=/home/youruser/.local/bin/codex
# export DEFAULT_WORKDIR=/home/youruser
```

## 前置條件（ACP）

2.0 版起，聊天、舊對話列表、歷史、模型與設定選項全部透過 ACP（Agent Client Protocol）取得，不再自己解析各家 CLI。

1. 遠端機器要有 `npm`，然後執行 `./install-acp.sh`（會在 `~/.config/nexus-agent/acp` 安裝私有的 Node.js 22 和 Claude、Codex 轉接器）。
2. 要用哪個引擎，就要先安裝並登入那個 CLI（`claude`、`codex`，或 `opencode`、`gemini`、`agy`（Antigravity））。轉接器沿用它們現有的登入。
3. `acp.py` 是 hub 的 `backend/acp.py` 的複本；改了 hub 那份要同步複製過來。

沒有安裝轉接器的引擎不會出現在選單裡。
