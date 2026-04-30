# Nexus Agent

不需要 Docker，不需要 Redis。

## 安裝

```bash
# 1. 安裝依賴
cd ~/My_Projects/nexus-agent
python3 -m venv .venv
.venv/bin/pip install -r requirements.txt

# 2. 建立 .env
cp .env.example .env
nano .env   # 填入 HUB_URL 和 AGENT_PUBLIC_URL

# 3. 測試啟動
source .env && .venv/bin/python agent.py
# 看到 "Registered with Hub at ..." 表示成功，Ctrl+C 停止
```

## 設為系統服務（開機自動啟動）

```bash
# 從 Hub 拉最新 agent.service
scp sk-eol-check-emtb-line3.local:~/claude-web/nexus-agent/agent.service ~/My_Projects/nexus-agent/

# 安裝（自動填入正確路徑）
cd ~/My_Projects/nexus-agent
sed "s|AGENT_DIR|$(pwd)|g" agent.service | sudo tee /etc/systemd/system/nexus-agent@$(whoami).service

# 啟動
sudo systemctl daemon-reload
sudo systemctl enable nexus-agent@$(whoami)
sudo systemctl start nexus-agent@$(whoami)
sudo systemctl status nexus-agent@$(whoami)
```

看到 `Active: active (running)` 就完成了。

## 查看 log

```bash
journalctl -u nexus-agent@$(whoami) -f
```
