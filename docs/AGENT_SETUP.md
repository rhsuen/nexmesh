# Nexus Agent 安裝說明

Nexus Hub 的遠端執行節點使用 `claude-web/nexus-agent/`。請以該目錄的
`README.md` 為安裝、環境變數與 systemd 設定的正式指引；複製整個
`nexus-agent/` 目錄到遠端機器。

目前支援 Claude 和 Codex 任務、續聊、session 列表與歷史讀取。遠端機器
需要先安裝並登入要使用的 CLI；Hub 必須能連到節點的服務網址。

`deploy/legacy-agent/` 是舊版參考資料，不是目前的部署來源。舊版的
Docker、Redis 與手動登錄步驟不適用於這份現行指引。
