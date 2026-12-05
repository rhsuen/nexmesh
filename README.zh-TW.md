<p align="center">
  <img src="docs/images/hero-zh.jpg" alt="NexMesh：下一個時代的寫程式方式。隨時隨地開發。每台電腦都是一個節點，各家 agent 集中在一處。" width="100%">
</p>

<p align="center">
  <a href="https://github.com/rhsuen/nexmesh/actions/workflows/ci.yml"><img src="https://github.com/rhsuen/nexmesh/actions/workflows/ci.yml/badge.svg" alt="CI"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/platform-Linux-lightgrey.svg" alt="Platform: Linux">
</p>

<p align="center"><a href="README.md">English</a></p>

用任何瀏覽器（包括手機）操作你自己機器上的程式開發 agent。

NexMesh 是一個跑在 Linux 機器上的小型網頁應用程式。它可以操作你在那台機器上已經在用的 agent CLI
（Claude Code、Codex、OpenCode 和 Antigravity），讓你在同一個地方跟它們對話、看它們在做什麼、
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
- **多台機器。** 一行指令（頁面上就有）加入另一台電腦，就能在同一個頁面選它。
- **每台機器的狀況。** 在同一個視窗看到每台機器的處理器、記憶體、硬碟和溫度。
- **手機也好用。** 有小螢幕版面；可以安裝成 App，任務完成時會收到通知（需要 https 網址，
  例如 `tailscale serve` 提供的）。
- **語音。** 用說的送出訊息，並聽到回覆的一句話摘要。

## 畫面一覽

<table>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/images/chat.png" alt="跟 Claude Code 的對話：它執行的指令和修改都直接顯示在對話裡"><br>
      <b>跟任何 agent 對話</b><br>每個指令、每處修改，即時顯示。
    </td>
    <td width="50%" valign="top">
      <img src="docs/images/changes.png" alt="Changes 面板列出兩個已修改的檔案，可以直接 commit"><br>
      <b>檢查並 commit</b><br>看 diff、選檔案、commit。
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/images/files.png" alt="雙窗格檔案管理：把 gpu-box 上的模型檔複製到這台機器"><br>
      <b>跨機器的檔案</b><br>把檔案從一台機器拖到另一台。
    </td>
    <td width="50%" valign="top">
      <img src="docs/images/add-machine.png" alt="「Add a machine」對話框，顯示一行安裝指令"><br>
      <b>加入一台機器</b><br>在另一台電腦執行一行指令就加入。
    </td>
  </tr>
  <tr>
    <td width="50%" valign="top">
      <img src="docs/images/phones.png" alt="手機上的 NexMesh：專案清單，以及 gpu-box 上的對話"><br>
      <b>在手機上</b><br>隨時隨地接續任何機器上的對話。
    </td>
    <td width="50%" valign="top">
      <img src="docs/images/dashboard.png" alt="Machines 視窗：三台機器的處理器、記憶體、硬碟和 GPU"><br>
      <b>一眼看到每台機器</b><br>處理器、記憶體、硬碟和溫度，並排比較。
    </td>
  </tr>
</table>

## 架構

```
 瀏覽器 ──Tailscale──▶ hub（main.py）──ACP──▶ claude / codex / opencode / agy
                          │
                          └──Tailscale──▶ 另一台機器上的 agent ──ACP──▶ 那台機器的 agent CLI
```

- **Hub**（`main.py`、`backend/`）：網頁應用程式本身。一個 Python（FastAPI）程序，用 Redis 存即時的對話事件，
  用 SQLite 存自己的紀錄。
- **Agent**（`agent/`）：在另一台機器上跑同一套程式，但沒有網頁。它會向 hub 註冊，hub 再把請求轉給它。
- **ACP 轉接器**：NexMesh 透過 [Agent Client Protocol](https://agentclientprotocol.com)（ACP）
  跟各家 CLI 溝通。OpenCode 和 Antigravity 本身就支援；Claude Code 和 Codex 需要一個轉接器，
  也就是一個 Node.js 小程式。安裝腳本會把轉接器和一份私有的 Node.js 22 放在 NexMesh 的資料夾裡。

## 需求

- 有 systemd 的 Linux（Ubuntu、Debian 等），x86-64 或 ARM64
- hub 機器和每一台要打開 NexMesh 的裝置，都要有 Tailscale
- 至少一個 agent CLI：`claude`、`codex`、`opencode` 或 `agy`（Antigravity，Google 用來取代 Gemini CLI 的新 CLI）
- 磁碟空間：Claude Code 的轉接器約 600 MB，Codex 的約 450 MB，各自附帶一份完整的 CLI。
  要裝哪些由你選；OpenCode 和 Antigravity 不需要轉接器

Node.js 22 會自動幫你裝好。在 Debian 和 Ubuntu 上，缺少 Python 3.10 以上、git 或 Redis 時，安裝程式也會詢問後幫你裝；
其他發行版則會告訴你要先裝哪些。

## 安裝

在**每一台**要加入 NexMesh 的電腦上（包括第一台），用你自己的帳號（不要用 root）執行同一行：

```bash
curl -fsSL https://raw.githubusercontent.com/rhsuen/nexmesh/main/install.sh | bash
```

1. **先處理 Tailscale。** 電腦沒有 Tailscale 時，會問你要不要安裝，並引導你登入。
2. **當 hub 還是加入。** 它會在你的 tailnet 上找 NexMesh。第一台電腦找不到，就會設成 **hub**，
   也就是你從任何裝置打開的網頁。之後的電腦會找到 hub，並問你要不要**加入**。
3. **轉接器。** Claude Code 和 Codex 各需要一個幾百 MB 的 ACP 轉接器。它會問你要裝哪些，
   預設是這台電腦上找得到的工具；之後可以用 `nexmesh adapters add|remove` 增減。
4. **其他的東西。** 用 `sudo` 安裝任何東西前都會先問（Python venv；hub 另外需要 git 和 Redis）。
   程式碼放在 `~/nexmesh`，NexMesh 會以 systemd 使用者服務的形式，在這台電腦的 Tailscale 位址上執行。
   hub 會印出要打開的網址；加入的電腦會出現在 hub 上，可以在那台跑 agent、開檔案。

之後用 `nexmesh` 指令管理：

| | |
|---|---|
| `nexmesh status` | 是否在執行，以及網址 |
| `nexmesh logs -f` | 持續看紀錄 |
| `nexmesh update` | 更新到最新版並重啟（再跑一次安裝指令也一樣） |
| `nexmesh doctor` | 檢查它需要的所有東西 |
| `nexmesh config` | 編輯設定，之後執行 `nexmesh restart` |
| `nexmesh adapters add codex` | 安裝 Codex（或 Claude Code）需要的轉接器；`remove` 則是移除 |
| `nexmesh uninstall` | 移除。刪除任何資料前都會先問；也會詢問要不要移除安裝程式當初幫你裝的東西（套件、Tailscale），原本就有的一律不動 |

想手動安裝，或要看所有設定，請看 [deploy/README.md](deploy/README.md)。

### 加入另一台機器

在那台電腦上執行同一行就好。或是在 NexMesh 裡（選機器或選專案的視窗）按 **Add a machine**，
它給的那一行已經帶上你的 hub 位址，會直接加入、不用回答問題：

```bash
curl -fsSL https://raw.githubusercontent.com/rhsuen/nexmesh/main/install.sh | bash -s -- --hub http://<hub>:8089
```

那台電腦的 Tailscale 要用跟 hub 同一個帳號登入（或是 `NEXMESH_ALLOWED_USERS` 裡的帳號）。
程式碼從 hub 下載，所以兩邊版本一致；加入後頁面會告訴你。在那台電腦上，`nexmesh update`
會更新成 hub 目前的版本，`nexmesh uninstall` 也會把它從 hub 的清單移除。更多說明：[agent/README.md](agent/README.md)。

## 誰能使用

NexMesh 沒有密碼。每個請求都會透過 Tailscale（`tailscale whois`）檢查：

- 預設只有擁有 hub 機器的那個 Tailscale 帳號能進來。要加其他人，用 `NEXMESH_ALLOWED_USERS` 設定。
  你加進來的人會擁有跟你一樣的權限，包括 shell。
- 來自 tailnet 外面、Funnel，或有標籤裝置的請求一律拒絕。
- 你瀏覽器裡開著的其他網頁無法使用它：網址必須是這台機器自己的位址，而且任何會改動東西的請求都必須來自 NexMesh 自己的頁面。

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
