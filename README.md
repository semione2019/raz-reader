# raz-reader — RAZ 英语绘本听读与 AI 语音评测

一个给家庭用的开源应用：孩子在 iPad/手机上点读英语绘本（RAZ 分级读物）、用麦克风跟读，AI 给出发音评测和老师式点评。部署在家里电脑、NAS 或云服务器上，数据不出家门；没有云端 API 密钥时也能用内置 mock 评测 + 本地 OCR + 离线词库完整演示。

## 功能

- **点读与跟读**：绘本页面点读、整句朗读、麦克风跟读录音，iPad/手机局域网全屏使用（PWA 式添加到主屏幕）
- **AI 发音评测**：腾讯云智聆口语评测（SOE）或科大讯飞 ISE 二选一；无密钥时自动切换内置 mock 演示评测
- **AI 老师增强**（阿里云百炼）：语境释义、老师点评、Qwen3-TTS 单词发音、扫描件 VL 识字
- **离线兜底**：本地 RapidOCR 识字 + 离线 ECDICT 词库，断网也能查词
- **多端部署**：Windows 一键启动脚本、Android Capacitor App、极空间 NAS / 腾讯云 Docker Compose + Caddy 部署配置
- **家庭 PIN 登录**：局域网访问用家庭 PIN，默认 `1234`，可在 `backend/.env` 修改

## 技术栈

- 后端：Python（`backend/`）
- 前端：Web（`frontend/`），Android 端 Capacitor 封装
- 部署：Docker Compose + Caddy（`deploy/`），HTTPS 单服务

## 一键启动（HTTPS 单服务）

1. 在 PowerShell 中运行：
   ```powershell
   .\start_raz.ps1
   ```
2. 电脑浏览器访问控制台打印的 `https://localhost:8443`（首次自签名证书点击「高级 → 继续访问」即可）；默认家庭 PIN 为 `1234`（可在 `backend/.env` 修改 `FAMILY_PIN`）。
3. **iPad / 手机局域网录音配置**：
   - 使用 Safari 打开控制台打印的局域网 `https://192.168.x.x:8443`；
   - 在登录页点击「下载 raz-reader-root-ca.crt」，并在 iPad「设置 → 已下载描述文件 → 安装」，然后到「设置 → 通用 → 关于本机 → 证书信任设置」开启完全信任；
   - 点击 Safari 分享按钮 →「添加到主屏幕」，即可全屏使用点读与麦克风跟读功能。

## 配置真实 AI 评测与百炼增强

编辑 `backend/.env`：
- **腾讯云智聆口语评测（新版）**：设置 `EVAL_PROVIDER=tencent-soe` 并填入 `TENCENT_APP_ID`、`TENCENT_SECRET_ID`、`TENCENT_SECRET_KEY`。
- **科大讯飞 ISE（备用）**：设置 `EVAL_PROVIDER=iflytek-ise` 并填入 `IFLYTEK_APP_ID`、`IFLYTEK_API_KEY`、`IFLYTEK_API_SECRET`。
- **阿里云百炼（语境释义 / AI 老师点评 / Qwen3-TTS 单词发音 / 扫描件 VL 识字）**：填入 `BAILIAN_API_KEY`。
- 未填密钥时自动使用内置 `mock` 演示评测、本地 `RapidOCR` 识字与本地离线 `ECDICT` 词库。

## 参与贡献

欢迎 issue 和 PR：报 bug 请附部署方式（Windows / NAS / 云）和浏览器；iPad 录音、证书信任这类环境问题请写清 iOS 版本。改代码请保持无密钥时 mock 模式可完整跑通。

## 许可证

MIT，见 [LICENSE](LICENSE)。
