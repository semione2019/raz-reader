import { Capacitor } from "@capacitor/core";
import { Preferences } from "@capacitor/preferences";

const KEY_LAN_URL = "raz_lan_server_url";
const KEY_REMOTE_URL = "raz_remote_server_url";
const KEY_ACTIVE_URL = "raz_active_server_url";
const KEY_AUTH_TOKEN = "raz_auth_token";

let lanServerUrl = localStorage.getItem(KEY_LAN_URL) || "";
let remoteServerUrl = localStorage.getItem(KEY_REMOTE_URL) || "";
let activeServerUrl = localStorage.getItem(KEY_ACTIVE_URL) || "";
let authToken = localStorage.getItem(KEY_AUTH_TOKEN) || "";

export function isNativeApp(): boolean {
  return Capacitor.isNativePlatform();
}

export function isNativeAndroid(): boolean {
  return Capacitor.isNativePlatform() && Capacitor.getPlatform() === "android";
}

export function normalizeServerUrl(raw: string): string {
  let s = raw.trim().replace(/\/+$/, "");
  if (!s) return "";
  if (!/^https?:\/\//i.test(s)) {
    const isPrivateIp = /^(192\.168\.|10\.|172\.(1[6-9]|2\d|3[01])\.|localhost|127\.0\.0\.1)/i.test(s);
    s = `${isPrivateIp ? "http" : "https"}://${s}`;
  }
  return s;
}

async function setPref(key: string, val: string): Promise<void> {
  if (val) {
    localStorage.setItem(key, val);
  } else {
    localStorage.removeItem(key);
  }
  if (isNativeApp()) {
    try {
      if (val) {
        await Preferences.set({ key, value: val });
      } else {
        await Preferences.remove({ key });
      }
    } catch {
      // ignore
    }
  }
}

export async function loadPersistedServerConfig(): Promise<void> {
  if (!isNativeApp()) return;
  try {
    const [lan, rem, act, tok] = await Promise.all([
      Preferences.get({ key: KEY_LAN_URL }),
      Preferences.get({ key: KEY_REMOTE_URL }),
      Preferences.get({ key: KEY_ACTIVE_URL }),
      Preferences.get({ key: KEY_AUTH_TOKEN }),
    ]);
    if (lan.value !== null && lan.value !== undefined) {
      lanServerUrl = lan.value;
      localStorage.setItem(KEY_LAN_URL, lan.value);
    }
    if (rem.value !== null && rem.value !== undefined) {
      remoteServerUrl = rem.value;
      localStorage.setItem(KEY_REMOTE_URL, rem.value);
    }
    if (act.value !== null && act.value !== undefined) {
      activeServerUrl = act.value;
      localStorage.setItem(KEY_ACTIVE_URL, act.value);
    }
    if (tok.value !== null && tok.value !== undefined) {
      authToken = tok.value;
      localStorage.setItem(KEY_AUTH_TOKEN, tok.value);
    }
  } catch {
    // ignore
  }
}

export function getServerUrls(): { lanUrl: string; remoteUrl: string; activeUrl: string } {
  return {
    lanUrl: lanServerUrl,
    remoteUrl: remoteServerUrl,
    activeUrl: activeServerUrl,
  };
}

export function getApiBaseUrl(): string {
  if (!isNativeApp() && !lanServerUrl && !remoteServerUrl) {
    return "";
  }
  return activeServerUrl || lanServerUrl || remoteServerUrl || "";
}

export async function setServerUrls(lanUrl: string, remoteUrl: string): Promise<void> {
  lanServerUrl = normalizeServerUrl(lanUrl);
  remoteServerUrl = normalizeServerUrl(remoteUrl);
  await Promise.all([
    setPref(KEY_LAN_URL, lanServerUrl),
    setPref(KEY_REMOTE_URL, remoteServerUrl),
  ]);
  if (!lanServerUrl && !remoteServerUrl) {
    activeServerUrl = "";
    await setPref(KEY_ACTIVE_URL, "");
  } else if (activeServerUrl !== lanServerUrl && activeServerUrl !== remoteServerUrl) {
    activeServerUrl = lanServerUrl || remoteServerUrl;
    await setPref(KEY_ACTIVE_URL, activeServerUrl);
  }
}

export async function setActiveServerUrl(url: string): Promise<void> {
  activeServerUrl = normalizeServerUrl(url);
  await setPref(KEY_ACTIVE_URL, activeServerUrl);
}

export function getAuthToken(): string {
  return authToken;
}

export async function setAuthToken(token: string): Promise<void> {
  authToken = token.trim();
  await setPref(KEY_AUTH_TOKEN, authToken);
}

export async function clearAuthToken(): Promise<void> {
  authToken = "";
  await setPref(KEY_AUTH_TOKEN, "");
}

export interface HealthProbeResult {
  ok: boolean;
  url: string;
  provider?: string;
  hasBailian?: boolean;
  serverMode?: "full" | "runtime";
  hasRemoteSync?: boolean;
  lanUrls?: string[];
  error?: string;
}

export async function probeServerHealth(baseUrl: string, timeoutMs = 2000): Promise<HealthProbeResult> {
  const normalized = normalizeServerUrl(baseUrl);
  if (!normalized && isNativeApp()) {
    return { ok: false, url: "", error: "未填写服务器地址" };
  }
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(`${normalized}/api/health`, {
      method: "GET",
      signal: controller.signal,
      credentials: normalized ? "omit" : "include",
    });
    if (!res.ok) {
      return { ok: false, url: normalized, error: `HTTP ${res.status}` };
    }
    const data = await res.json();
    return {
      ok: Boolean(data?.ok),
      url: normalized,
      provider: data?.provider,
      hasBailian: data?.hasBailian,
      serverMode: data?.serverMode,
      hasRemoteSync: data?.hasRemoteSync,
      lanUrls: data?.lanUrls,
    };
  } catch (err: any) {
    return {
      ok: false,
      url: normalized,
      error: err?.name === "AbortError" ? "连接超时" : err?.message || "无法连接",
    };
  } finally {
    window.clearTimeout(timer);
  }
}

export async function resolveBestServerUrl(): Promise<string> {
  if (!isNativeApp() && !lanServerUrl && !remoteServerUrl) {
    return "";
  }
  const candidates = [lanServerUrl, remoteServerUrl].filter(Boolean);
  if (candidates.length === 0) {
    return "";
  }
  if (candidates.length === 1) {
    await setActiveServerUrl(candidates[0]);
    return candidates[0];
  }

  // Race/probe LAN & Remote in parallel; strongly prefer LAN when reachable
  const [lanRes, remoteRes] = await Promise.all([
    probeServerHealth(lanServerUrl, 1600),
    probeServerHealth(remoteServerUrl, 2800),
  ]);
  if (lanRes.ok) {
    await setActiveServerUrl(lanServerUrl);
    return lanServerUrl;
  }
  if (remoteRes.ok) {
    await setActiveServerUrl(remoteServerUrl);
    return remoteServerUrl;
  }
  return activeServerUrl || lanServerUrl || remoteServerUrl;
}
