# NexMesh Agent

讓 hub 使用另一台機器：在那台機器上跑聊天、終端機，並提供它的檔案、git、舊對話和各工具的登入。

agent 和 hub 共用同一套程式（repo 裡的 `backend/`），所以遠端機器要放**整個 repo**，不是只放這個資料夾。檔案、git、對話、登入這些 API 寫在 `backend/machine.py`，hub 和 agent 都掛同一份；agent 只多了 token 檢查、向 hub 註冊、在記憶體裡保存聊天事件，以及終端機入口。

## 安裝（建議）

在這台機器上執行跟 hub 一樣的安裝指令，它會在 tailnet 上找到 hub 並問你要不要加入。或是在 hub 的網頁按
**Add a machine**，它給的那一行已經帶上 hub 位址：

```bash
curl -fsSL https://raw.githubusercontent.com/rhsuen/nexmesh/main/install.sh | bash -s -- --hub http://<hub>:8089
```

這台還沒有 Tailscale 時，它會先幫你安裝並登入。之後從 hub 下載同一版本的程式碼到 `~/nexmesh`、裝好 Python 套件和 ACP 轉接器、把設定寫進
`~/.config/nexmesh/nexmesh.env`，然後以 systemd 使用者服務 `nexmesh-agent` 在這台機器的 Tailscale
位址（port 8001）上執行，並確認 hub 已經列出它。之後用 `nexmesh status | logs | update | doctor | uninstall` 管理。

## 手動安裝

```bash
git clone <repo> ~/nexmesh && cd ~/nexmesh/agent
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
./install-acp.sh          # 在 ~/.config/nexmesh-agent/acp 安裝 Node.js 22 和 ACP 轉接器（需要 npm）
cp .env.example .env      # 然後填入下面的設定
```

更新時在 repo 裡 `git pull`，再重啟 agent。hub 和 agent 用同一個版本，兩邊的功能就會一致。

## 設定 `.env`

至少要填：

```bash
export HUB_URL=http://your-hub.tailnet.ts.net:8089
export AGENT_PUBLIC_URL=http://this-node.tailnet.ts.net:8001
```

可選設定：

```bash
# export AGENT_NAME=my-node          # hub 上顯示的名稱（預設是主機名稱）
# export AGENT_PORT=8001
# export AGENT_HOST=100.x.y.z        # 只聽 Tailscale 位址（預設 0.0.0.0）
# export CLAUDE_BIN=/home/youruser/.local/bin/claude
# export CODEX_BIN=/home/youruser/.local/bin/codex
# export DEFAULT_WORKDIR=/home/youruser
```

agent 第一次啟動時會產生一組 token，存在 `~/.config/nexmesh-agent/agent_config.json`，註冊時交給 hub。之後每個請求（包括終端機）都要帶這組 token。hub 那邊要讓這台機器註冊，它在 Tailscale 上必須屬於 hub 允許的帳號（見 `deploy/README.md`）。

## 引擎

聊天、舊對話列表、歷史、模型與設定選項全部透過 ACP（Agent Client Protocol）取得。

1. 執行 `./install-acp.sh` 安裝轉接器。
2. 要用哪個引擎，就要先安裝並登入那個 CLI（`claude`、`codex`，或 `opencode`、`gemini`、`agy`（Antigravity））。Claude、Codex、Antigravity 也可以在 NexMesh 網頁上直接登入。

沒有安裝的引擎不會出現在選單裡。

## 以 systemd 執行

`agent.service` 是範本：把 `AGENT_DIR` 換成 `agent` 資料夾的完整路徑，再依你的系統安裝。
