# 极空间 NAS + 安卓设备部署指南

本方案无需公网 IP、无需购买域名、无需自签证书。PC 端负责 PDF/MP3 解析与家长校对，极空间负责轻量化服务与数据持久化，安卓平板与手机安装 APK 实现“在家直连 + 外出远程”双模式使用。

---

## 第一步：在极空间启动 Docker 服务

1. 将整个 `raz-reader` 目录拷贝到极空间共享文件夹（例如 `/Docker/raz-reader`）。
2. 复制环境变量模板 `deploy/.env.nas.example` 为 `deploy/.env.nas`，填写以下内容：
   - `FAMILY_PIN`：家庭登录 PIN（默认 `1234`）；
   - `SYNC_API_KEY`：自定义一串同步密码（Windows 电脑端同步时需要填同一串）；
   - `TENCENT_*` 与 `BAILIAN_API_KEY`：从你电脑现有 `backend/.env` 原样复制；
   - `TS_AUTHKEY`：登录 [Tailscale Admin](https://login.tailscale.com/admin/settings/keys) 生成一个 Auth Key（建议勾选 Reusable / 长期有效并在 DNS 页面开启 `HTTPS Certificates`）。
3. 在极空间 **Docker -> Compose** 中新建项目，路径选择 `deploy/docker-compose.yml` 并启动。
4. 验证是否成功：
   - **家里局域网**：在浏览器打开 `http://<极空间局域网IP>:8000/api/health`，看到 `"serverMode": "runtime"` 即成功；
   - **外出远程地址**：在 Tailscale 后台查看 `raz-reader` 分配到的域名，例如 `https://raz-reader.tailxxxx.ts.net`。

> **提示**：如家里没有 IPv6 且担心 Tailscale 走海外中继较慢，可用 `deploy/docker-compose.easytier.yml` 替代（手机端安装 EasyTier，填入相同网络名与密码，远程地址填写 `http://10.144.144.10:8000`）。

---

## 第二步：从 Windows 电脑一键同步绘本与词典到极空间

在 Windows 电脑打开终端进入 `backend` 目录，执行一次同步（首次加 `--init-ecdict` 同步全部词典）：

```powershell
cd C:\Users\Administrator\.gemini\antigravity\scratch\raz-reader\backend
.\.venv\Scripts\python.exe scripts\sync_to_server.py --remote http://<极空间局域网IP>:8000 --sync-key <你的SYNC_API_KEY> --init-ecdict
```

后续在电脑上新导入并校对完绘本后：
- 方式 A：再次运行上述命令（不带 `--init-ecdict`），自动仅上传新增/修改的绘本；
- 方式 B：在电脑端 `backend/.env` 配置 `REMOTE_SERVER_URL=http://<极空间IP>:8000` 与 `SYNC_API_KEY`，直接在网页端点击**“同步到极空间/云端”**按钮。

> 所有绘本同步均**不会覆盖**极空间上已有孩子的跟读分数、录音和平均分记录。

---

## 第三步：安装并配置安卓平板 / 手机 APK

1. 从 GitHub Actions 构建产物下载 `raz-reader-debug.apk` 并安装到安卓设备。
2. 首次打开 App 在登录页配置双地址：
   - **家里极空间地址**：`http://<极空间局域网IP>:8000`（在家连 Wi-Fi 自动秒连，无需开 Tailscale）；
   - **外出远程地址**：`https://raz-reader.<你的tailnet>.ts.net`（外出时手机打开 Tailscale 开关即可用）。
3. 输入家庭 PIN 登录。后续每次打开 App 会自动探测连通最快的地址，首次点击“开始跟读”时允许系统麦克风权限即可。
