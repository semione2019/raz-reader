# RAZ 英语绘本听读与 AI 语音评测应用（MVP）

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
