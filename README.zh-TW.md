# Nexus

[English](README.md)

用任何瀏覽器（包括手機）操作你自己機器上的程式開發 agent。

Nexus 是一個跑在 Linux 機器上的小型網頁應用程式。它透過
[Agent Client Protocol](https://agentclientprotocol.com) 連接你在那台機器上已經在用的 agent CLI
（Claude Code、Codex、OpenCode、Gemini CLI 和 Antigravity），讓你在同一個地方跟它們對話、看它們在做什麼、
回答它們的問題，並查看它們改了哪些檔案。其他機器也可以加入，一個頁面就能操作所有機器。

這是個人工具：它以你的身分執行，用的是你的 shell 和你在各 agent 的登入。誰能打開它由
[Tailscale](https://tailscale.com) 決定，不是密碼。

## 功能

- **跟各個 agent 對話。** 回覆即時串流顯示，工具呼叫、diff、權限詢問和 agent 的提問都直接出現在對話裡。
  可以選模型、模式和推理強度；能用 agent 的斜線指令、用 `@` 提及檔案，也能貼上或附加圖片。
- **你原本的對話。** 在終端機裡開始的對話會出現在側邊欄，依專案分組，可以接著聊。
- **在網頁上登入。** Claude Code、Codex 和 Antigravity 不用開終端機就能登入。
- **網頁終端機**，會開在目前對話的專案資料夾。
- **檔案。** 瀏覽、預覽（程式碼、圖片、PDF，以及透過 LibreOffice 預覽 Office 檔）、上傳、下載、
  重新命名、搬移、刪除，以及在機器之間複製檔案。
- **Git 變更。** 查看 agent 改了什麼、看 diff、只 commit 你選的檔案、還原變更、切換分支。
- **多台機器。** 在另一台電腦上跑 agent，就能在同一個頁面選它。
- **手機也好用。** 有小螢幕版面；可以安裝成 App，任務完成時會收到通知。

## 架構

```
 瀏覽器 ──Tailscale──▶ hub（main.py）──ACP──▶ claude / codex / opencode / gemini / agy
                          │
                          └──Tailscale──▶ 另一台機器上的 agent ──ACP──▶ 那台機器的 agent CLI
```

- **Hub**（`main.py`、`backend/`）：網頁應用程式本身。一個 Python（FastAPI）程序，用 Redis 存即時的對話事件，
  用 SQLite 存自己的紀錄。
- **Agent**（`nexus-agent/`）：在另一台機器上跑同一套程式，但沒有網頁。它會向 hub 註冊，hub 再把請求轉給它。
- **ACP 轉接器**：讓 Nexus 能驅動各家 CLI 的 Node.js 小程式。安裝腳本會把它們和一份私有的 Node.js 22
  放在 Nexus 的資料夾裡。

## 需求

- 有 systemd 的 Linux、Python 3.10 以上、Redis、`git`，以及 `npm`（裝轉接器用）
- hub 機器和每一台要打開 Nexus 的裝置，都要安裝並登入 Tailscale
- 至少裝一個 agent CLI：`claude`、`codex`、`opencode`、`gemini` 或 `agy`

## 安裝

一行安裝腳本即將推出。在那之前：

```bash
git clone https://github.com/rhsuen/nexus.git ~/nexus && cd ~/nexus
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt
deploy/install-acp.sh
NEXUS_HOST=$(tailscale ip -4) .venv/bin/python main.py
```

接著在你的任何裝置上打開 `http://<這台機器的 Tailscale 名稱或 IP>:8089`。
要讓它一直執行，請把它裝成 systemd 服務，說明在 [deploy/README.md](deploy/README.md)，裡面也列出所有設定。

要加入其他機器，請看 [nexus-agent/README.md](nexus-agent/README.md)。

## 誰能使用

Nexus 沒有密碼。每個請求都會透過 Tailscale（`tailscale whois`）檢查：

- 預設只有擁有 hub 機器的那個 Tailscale 帳號能進來。要加其他人，用 `NEXUS_ALLOWED_USERS` 設定。
  你加進來的人會擁有跟你一樣的權限，包括 shell。
- 來自 tailnet 外面、Funnel，或有標籤裝置的請求一律拒絕。
- 你瀏覽器裡開著的其他網頁無法使用它：網址必須是這台機器自己的位址，而且任何會改動東西的請求都必須來自 Nexus 自己的頁面。

遠端 agent 只接受 hub 的請求，靠的是它第一次啟動時產生的 token。

## 開發

```bash
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/pytest
```

測試會把每個機器 API 對 hub 和 agent 各跑一次，在暫時的 home 資料夾裡執行
（會用到 Redis 的第 15 號資料庫，跑完會清空）。

## 授權

[MIT](LICENSE)。`static/vendor/` 裡的第三方檔案保有各自的授權（[清單](static/vendor/README.md)）。

Nexus 與 Anthropic、OpenAI、Google 或 OpenCode 的開發者沒有任何關係。
