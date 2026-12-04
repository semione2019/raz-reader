# 腾讯云服务器部署指南（轻量应用服务器 / CVM）

把服务端部署到腾讯云服务器后，**安卓手机与平板无需安装 Tailscale / EasyTier**，打开 APK 即可直连（国内低延迟、全家人外出随时可用）。

---

## 第一步：服务器准备与安全组放行

1. 登录 **腾讯云控制台 -> 防火墙 / 安全组**，放行端口：
   - **TCP `80`**（HTTP / 证书申请）
   - **TCP `443`**（HTTPS 访问，有域名时使用）
2. 确保服务器已安装 **Docker** 与 **Docker Compose**（腾讯云“轻量应用服务器”可直接选 Docker 镜像，或通过 SSH 安装）：
   ```bash
   docker --version && docker compose version
   ```
3. （国内腾讯云建议）如果拉取基础镜像或构建较慢，可在 `/etc/docker/daemon.json` 配置镜像加速，或使用腾讯云内网源。

---

## 第二步：上传项目并启动容器

1. 将本地 `raz-reader` 目录（排除 `backend/.venv`、`frontend/node_modules`、`data`）上传到服务器，例如 `/opt/raz-reader`，**确保保留已经生成的 `deploy/.env.nas`**（里面已包含腾讯云评测、阿里百炼与 `SYNC_API_KEY`）。
   - 如果还没传本地文件，也可以在服务器上直接 `git clone` 你的私有仓库后，仅把本地电脑的 `deploy/.env.nas` 上传到服务器 `/opt/raz-reader/deploy/.env.nas`。
2. 在服务器执行启动：
   - **情况 A：你有已备案域名（推荐，自动免费 HTTPS）**
     假设域名 `raz.yourdomain.com` 已解析到腾讯云公网 IP：
     ```bash
     cd /opt/raz-reader/deploy
     RAZ_DOMAIN=raz.yourdomain.com docker compose -f docker-compose.cloud.yml up -d --build
     ```
     访问地址：`https://raz.yourdomain.com`
   - **情况 B：暂时没有域名（仅用公网 IP，供安卓 APK 使用）**
     ```bash
     cd /opt/raz-reader/deploy
     docker compose -f docker-compose.cloud.yml up -d --build
     ```
     访问地址：`http://<腾讯云公网IP>`
3. 验证是否成功：
   ```bash
   curl http://127.0.0.1/api/health
   ```
   看到 `"ok":true,"serverMode":"runtime"` 即部署成功。

---

## 第三步：从 Windows 电脑一键同步绘本与词典到腾讯云

在 Windows 电脑打开 PowerShell（把地址换成你的域名或公网 IP，`SYNC_API_KEY` 已预设在 `deploy/.env.nas` 中）：

```powershell
cd C:\Users\Administrator\.gemini\antigravity\scratch\raz-reader\backend
.\.venv\Scripts\python.exe scripts\sync_to_server.py --remote https://raz.yourdomain.com --sync-key razsync_f026caa0c304e0078817a68d --init-ecdict
```
*(若暂未配域名，将 `--remote` 改为 `http://<腾讯云公网IP>`；之后新导入绘本只需把 `REMOTE_SERVER_URL` 和 `SYNC_API_KEY` 填入电脑 [backend/.env](../backend/.env)，即可在电脑网页点按钮一键同步。)*

---

## 第四步：在安卓平板 / 手机 APK 中连接

1. 安装 `raz-reader-debug.apk` 后打开，在登录页填写服务器地址：
   - **外出远程地址**（也可直接填进第一栏）：`https://raz.yourdomain.com`（无域名填 `http://<腾讯云公网IP>`）
   - 另一栏可留空。
2. 点击 **“测试连接”** 看到可用提示后，输入家庭 PIN（默认 `1234`）即可使用。
