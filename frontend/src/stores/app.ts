import { defineStore } from "pinia";
import { ref } from "vue";
import { api } from "../api/client";
import { loadPersistedServerConfig, resolveBestServerUrl } from "../services/serverConfig";

export const useAppStore = defineStore("app", () => {
  const authenticated = ref(false);
  const authChecked = ref(false);
  const viewMode = ref<"kid" | "parent">((localStorage.getItem("raz_view_mode") as "kid" | "parent") || "kid");
  const ageGroup = ref<"3-5" | "6-8" | "9+">((localStorage.getItem("raz_age_group") as "3-5" | "6-8" | "9+") || "6-8");
  const provider = ref("mock");
  const serverMode = ref<"full" | "runtime">("full");
  const hasRemoteSync = ref(false);
  const lanUrls = ref<string[]>([]);

  async function init() {
    try {
      await loadPersistedServerConfig();
      await resolveBestServerUrl();
      const [h, st] = await Promise.all([api.health(), api.authStatus()]);
      provider.value = h.provider;
      serverMode.value = h.serverMode || "full";
      hasRemoteSync.value = Boolean(h.hasRemoteSync);
      lanUrls.value = h.lanUrls;
      authenticated.value = st.authenticated;
    } catch {
      authenticated.value = false;
    } finally {
      authChecked.value = true;
    }
  }

  function setViewMode(mode: "kid" | "parent") {
    viewMode.value = mode;
    localStorage.setItem("raz_view_mode", mode);
  }

  function setAgeGroup(age: "3-5" | "6-8" | "9+") {
    ageGroup.value = age;
    localStorage.setItem("raz_age_group", age);
  }

  return {
    authenticated,
    authChecked,
    viewMode,
    ageGroup,
    provider,
    serverMode,
    hasRemoteSync,
    lanUrls,
    init,
    setViewMode,
    setAgeGroup,
  };
});
