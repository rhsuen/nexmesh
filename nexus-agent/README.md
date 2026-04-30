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

## 前置條件

遠端機器若要支援對應引擎，該 CLI 必須已安裝且可直接執行：

```bash
claude --version
codex --version
```

如果只安裝了 `claude`，那遠端選 `codex` 仍然不會成功。

## 測試啟動

```bash
cd ~/nexus-agent
source .env
.venv/bin/python agent.py
```

看到 `Registered with Hub at ...` 後，到 Hub 機器確認：

```bash
curl http://127.0.0.1:8089/api/nodes
```

## systemd

```bash
cd ~/nexus-agent
sed "s|AGENT_DIR|$(pwd)|g" agent.service | sudo tee /etc/systemd/system/nexus-agent@$(whoami).service
sudo systemctl daemon-reload
sudo systemctl enable nexus-agent@$(whoami)
sudo systemctl restart nexus-agent@$(whoami)
sudo systemctl status nexus-agent@$(whoami)
```

## 更新遠端

Hub 這邊更新後，遠端至少要同步：

```bash
scp hub-machine:~/claude-web/nexus-agent/agent.py ~/nexus-agent/
scp hub-machine:~/claude-web/nexus-agent/README.md ~/nexus-agent/
scp hub-machine:~/claude-web/nexus-agent/requirements.txt ~/nexus-agent/
sudo systemctl restart nexus-agent@$(whoami)
```
