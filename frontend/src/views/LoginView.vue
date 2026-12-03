<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { BookOpen, Globe, Lock, Server, ShieldCheck, Wifi } from "lucide-vue-next";
import { api, apiUrl } from "../api/client";
import {
  getServerUrls,
  isNativeApp,
  probeServerHealth,
  resolveBestServerUrl,
  setServerUrls,
} from "../services/serverConfig";
import { useAppStore } from "../stores/app";

const pin = ref("");
const error = ref("");
const loading = ref(false);
const showCertGuide = ref(false);
const nativeMode = isNativeApp();
const showServerPanel = ref(nativeMode);
const lanUrl = ref("");
const remoteUrl = ref("");
const probeMsg = ref("");
const probing = ref(false);
const router = useRouter();
const store = useAppStore();

onMounted(() => {
  const urls = getServerUrls();
  lanUrl.value = urls.lanUrl;
  remoteUrl.value = urls.remoteUrl;
});

async function testConnections() {
  error.value = "";
  probeMsg.value = "";
  if (!lanUrl.value.trim() && !remoteUrl.value.trim()) {
    probeMsg.value = "请至少填写家里极空间地址或外出远程地址之一";
    return;
  }
  probing.value = true;
  try {
    await setServerUrls(lanUrl.value, remoteUrl.value);
    const parts: string[] = [];
    if (lanUrl.value.trim()) {
      const r = await probeServerHealth(lanUrl.value, 2200);
      parts.push(r.ok ? `局域网直连可用 (${r.provider || "ok"})` : `局域网未通 (${r.error})`);
    }
    if (remoteUrl.value.trim()) {
      const r = await probeServerHealth(remoteUrl.value, 3500);
      parts.push(r.ok ? `远程地址可用 (${r.provider || "ok"})` : `远程地址未通 (${r.error})`);
    }
    await resolveBestServerUrl();
    probeMsg.value = parts.join(" ｜ ");
  } finally {
    probing.value = false;
  }
}

async function handleLogin() {
  error.value = "";
  if (nativeMode && !lanUrl.value.trim() && !remoteUrl.value.trim()) {
    error.value = "请先填写极空间局域网地址或外出远程地址";
    showServerPanel.value = true;
    return;
  }
  if (!pin.value.trim()) {
    error.value = "请输入家庭 PIN";
    return;
  }
  loading.value = true;
  try {
    if (showServerPanel.value || lanUrl.value.trim() || remoteUrl.value.trim()) {
      await setServerUrls(lanUrl.value, remoteUrl.value);
      await resolveBestServerUrl();
    }
    await api.login(pin.value.trim());
    const h = await api.health();
    store.provider = h.provider;
    store.serverMode = h.serverMode || "full";
    store.hasRemoteSync = Boolean(h.hasRemoteSync);
    store.authenticated = true;
    router.replace("/");
  } catch (e: any) {
    error.value = e.message || "PIN 验证或服务器连接失败";
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <div class="min-h-screen flex items-center justify-center p-4 bg-gradient-to-b from-amber-50 to-orange-50 safe-y">
    <div class="w-full max-w-md bg-white rounded-3xl shadow-xl border border-amber-100 p-6 sm:p-8">
      <div class="flex flex-col items-center text-center mb-6">
        <div class="w-16 h-16 rounded-2xl bg-amber-500 text-white flex items-center justify-center shadow-md mb-4">
          <BookOpen class="w-8 h-8" />
        </div>
        <h1 class="text-2xl font-bold text-slate-800">RAZ 绘本听读乐园</h1>
        <p class="text-sm text-slate-500 mt-1">家庭私有书房 · 请输入家庭 PIN 进入</p>
      </div>

      <form @submit.prevent="handleLogin" class="space-y-4">
        <div v-if="showServerPanel" class="p-3.5 rounded-2xl bg-amber-50/70 border border-amber-200 space-y-3">
          <div class="flex items-center justify-between text-xs font-bold text-amber-900">
            <span class="flex items-center gap-1.5">
              <Server class="w-3.5 h-3.5" />
              极空间 / 服务器连接配置
            </span>
            <button
              type="button"
              @click="testConnections"
              :disabled="probing"
              class="px-2.5 py-1 rounded-lg bg-white border border-amber-300 text-amber-800 hover:bg-amber-100 cursor-pointer disabled:opacity-50"
            >
              {{ probing ? "探测中..." : "测试连接" }}
            </button>
          </div>

          <div>
            <label class="block text-[11px] font-semibold text-slate-600 mb-1">家里局域网地址（在家免开 VPN 秒连）</label>
            <div class="relative">
              <Wifi class="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                v-model="lanUrl"
                type="url"
                placeholder="例如 http://192.168.1.200:8000"
                class="w-full pl-8 pr-3 py-2 rounded-xl border border-slate-200 bg-white text-xs focus:border-amber-500 outline-none"
              />
            </div>
          </div>

          <div>
            <label class="block text-[11px] font-semibold text-slate-600 mb-1">外出远程地址（Tailscale HTTPS / EasyTier）</label>
            <div class="relative">
              <Globe class="w-3.5 h-3.5 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
              <input
                v-model="remoteUrl"
                type="url"
                placeholder="例如 https://raz-reader.xxx.ts.net"
                class="w-full pl-8 pr-3 py-2 rounded-xl border border-slate-200 bg-white text-xs focus:border-amber-500 outline-none"
              />
            </div>
          </div>

          <p v-if="probeMsg" class="text-[11px] text-amber-900 bg-white/90 px-2.5 py-1.5 rounded-lg border border-amber-200">
            {{ probeMsg }}
          </p>
        </div>

        <div>
          <label class="block text-xs font-semibold text-slate-500 mb-1.5 uppercase tracking-wide">家庭访问 PIN</label>
          <div class="relative">
            <Lock class="w-4 h-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
            <input
              v-model="pin"
              type="password"
              inputmode="numeric"
              placeholder="默认 1234"
              class="w-full pl-10 pr-4 py-3 rounded-xl border border-slate-200 focus:border-amber-500 focus:ring-2 focus:ring-amber-200 outline-none text-lg tracking-widest"
              :autofocus="!nativeMode"
            />
          </div>
        </div>

        <p v-if="error" class="text-sm text-rose-600 bg-rose-50 px-3 py-2 rounded-lg">{{ error }}</p>

        <button
          type="submit"
          :disabled="loading"
          class="w-full py-3.5 rounded-xl bg-amber-500 hover:bg-amber-600 active:scale-[0.99] text-white font-semibold shadow-md transition disabled:opacity-60 cursor-pointer"
        >
          {{ loading ? "正在验证..." : "进入书房" }}
        </button>
      </form>

      <div v-if="!nativeMode" class="mt-4 text-center">
        <button
          type="button"
          @click="showServerPanel = !showServerPanel"
          class="text-xs text-slate-400 hover:text-amber-700 cursor-pointer"
        >
          {{ showServerPanel ? "收起服务器配置" : "切换连接极空间 / 自定义服务器" }}
        </button>
      </div>

      <div v-if="!nativeMode" class="mt-5 pt-4 border-t border-slate-100">
        <button
          type="button"
          @click="showCertGuide = !showCertGuide"
          class="w-full flex items-center justify-center gap-2 text-xs text-slate-500 hover:text-amber-700 cursor-pointer"
        >
          <ShieldCheck class="w-4 h-4" />
          <span>iPad / 手机浏览器局域网录音？点此下载 HTTPS 根证书</span>
        </button>

        <div v-if="showCertGuide" class="mt-3 p-3.5 bg-amber-50/70 rounded-xl text-xs text-slate-600 space-y-2">
          <p>浏览器要求 <b>HTTPS 安全环境</b>才能使用麦克风录音。</p>
          <a
            :href="apiUrl('/api/cert/ca.crt')"
            class="inline-block px-3 py-1.5 bg-white border border-amber-300 text-amber-800 font-medium rounded-lg hover:bg-amber-100"
          >
            下载 raz-reader-root-ca.crt
          </a>
          <ol class="list-decimal list-inside space-y-1 text-slate-500">
            <li>iPad Safari 下载后，打开「设置 → 已下载描述文件」完成安装。</li>
            <li>前往「设置 → 通用 → 关于本机 → 证书信任设置」开启完全信任。</li>
            <li>点击 Safari 分享按钮「添加到主屏幕」，即可全屏离线缓存使用。</li>
          </ol>
        </div>
      </div>
    </div>
  </div>
</template>
