# Nexus Agent 安裝說明

在遠端機器上執行 Claude 任務。不需要 Docker，不需要 Redis，只需要 Python。

## 需求

- Python 3.9+
- Claude Code 已安裝並登入（`claude --version` 可執行）
- Hub 能透過網路連到這台機器的 port 8001（Tailscale 最方便）

---

## 安裝步驟

### 1. 取得檔案

在遠端機器上執行：

```bash
git clone <hub 的 repo> ~/nexus-agent
# 或者只複製需要的檔案：
mkdir ~/nexus-agent
scp hub-machine:~/claude-web/agent.py ~/nexus-agent/
scp hub-machine:~/claude-web/requirements-agent.txt ~/nexus-agent/
```

### 2. 安裝 Python 依賴

```bash
cd ~/nexus-agent
python3 -m venv .venv
.venv/bin/pip install -r requirements-agent.txt
```

### 3. 建立 `.env`

```bash
cat > ~/nexus-agent/.env << 'EOF'
HUB_URL=https://your-hub.tailnet.ts.net:8090
AGENT_PUBLIC_URL=http://this-machine.tailnet.ts.net:8001
# AGENT_NAME=my-node   # 預設用 hostname
EOF
```

Token 和 Node ID 第一次啟動時**自動產生**，存在 `~/.config/nexus-agent/agent_config.json`。

### 4. 啟動（測試）

```bash
cd ~/nexus-agent
source .env && .venv/bin/python agent.py
```

看到 `Registered with Hub at ...` 表示成功。

### 5. 設定為系統服務（開機自動啟動）

```bash
# 將 USERNAME 替換為你的使用者名稱
sudo cp ~/nexus-agent/agent.service /etc/systemd/system/nexus-agent@USERNAME.service
sudo systemctl daemon-reload
sudo systemctl enable nexus-agent@USERNAME
sudo systemctl start nexus-agent@USERNAME
```

確認狀態：

```bash
sudo systemctl status nexus-agent@USERNAME
journalctl -u nexus-agent@USERNAME -f
```

---

## 確認連線

在 Hub 機器上執行：

```bash
curl http://localhost:8089/api/nodes
```

應該看到這台機器出現在節點清單中，`status: "online"`。

---

## 已知限制

- Session 只能在原本開啟的節點上 resume，不支援跨節點
- 請確保 port 8001 不對外公開，只開放給 Hub（Tailscale 網路本身已提供隔離）
