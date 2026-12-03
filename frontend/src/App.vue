<script setup lang="ts">
import { onBeforeUnmount, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { App as CapApp } from "@capacitor/app";
import { Network } from "@capacitor/network";
import { StatusBar, Style } from "@capacitor/status-bar";
import { isNativeApp, resolveBestServerUrl } from "./services/serverConfig";
import { useAppStore } from "./stores/app";

const store = useAppStore();
const router = useRouter();
const exitToast = ref(false);
let lastBackAt = 0;
let networkHandle: { remove: () => Promise<void> } | null = null;
let backHandle: { remove: () => Promise<void> } | null = null;

onMounted(async () => {
  window.addEventListener("raz:unauthorized", () => {
    store.authenticated = false;
    router.replace("/login");
  });

  if (isNativeApp()) {
    try {
      await StatusBar.setStyle({ style: Style.Light });
      await StatusBar.setBackgroundColor({ color: "#FFFFFF" });
    } catch {
      // ignore
    }

    backHandle = await CapApp.addListener("backButton", () => {
      const path = router.currentRoute.value.path;
      if (path === "/" || path === "/login") {
        const now = Date.now();
        if (now - lastBackAt < 2000) {
          CapApp.exitApp();
        } else {
          lastBackAt = now;
          exitToast.value = true;
          window.setTimeout(() => {
            exitToast.value = false;
          }, 1800);
        }
      } else {
        router.back();
      }
    });

    networkHandle = await Network.addListener("networkStatusChange", async (status) => {
      if (status.connected) {
        await resolveBestServerUrl();
      }
    });
  }

  await store.init();
  if (!store.authenticated && router.currentRoute.value.path !== "/login") {
    router.replace("/login");
  }
});

onBeforeUnmount(() => {
  backHandle?.remove().catch(() => {});
  networkHandle?.remove().catch(() => {});
});
</script>

<template>
  <div v-if="!store.authChecked" class="min-h-screen flex items-center justify-center text-amber-700 font-medium">
    正在加载 RAZ 绘本听读乐园...
  </div>
  <router-view v-else />
  <div
    v-if="exitToast"
    class="fixed bottom-12 left-1/2 -translate-x-1/2 z-50 px-4 py-2 rounded-full bg-slate-900/85 text-white text-xs shadow-lg pointer-events-none"
  >
    再按一次返回键退出应用
  </div>
</template>
