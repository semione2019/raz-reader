import {
  clearAuthToken,
  getApiBaseUrl,
  getAuthToken,
  resolveBestServerUrl,
  setAuthToken,
} from "../services/serverConfig";

export interface BookIndexItem {
  id: string;
  level: string;
  title: string;
  review_status: "pending" | "confirmed";
  page_count: number;
  content_page_count: number;
  cover_thumb: string;
  coverThumbUrl: string;
  last_page: number;
  best_stars: number;
  avg_score: number | null;
  attempt_count: number;
}

export interface TokenItem {
  word: string;
  lemma: string;
  leadPunctuation?: string;
  punctuation: string;
  engineWords: string[];
  scored: boolean;
  pron?: string;
  bbox?: number[] | null;
}

export interface SentenceItem {
  id: string;
  text: string;
  evalMode: "word" | "sentence";
  engineText: string;
  tokenMap: number[][];
  contentHash: string;
  audioStartSec?: number;
  audioEndSec?: number;
  clip?: string;
  tokens: TokenItem[];
}

export interface BookPage {
  pageNumber: number;
  pageType: "cover" | "content" | "ignored";
  image: { full: string; thumb: string };
  audioStartSec: number;
  audioEndSec: number;
  clip: string;
  alignConfidence: number;
  textSource: { extracted: string; extractMethod: string };
  sentences: SentenceItem[];
  warnings?: string[];
}

export interface BookData {
  schemaVersion: number;
  id: string;
  title: string;
  level: string;
  sourcePdf: string;
  audioFile: string;
  coverPageNumber: number;
  review: { status: "pending" | "confirmed"; confirmedAt: string };
  alignment: { method: string; lowConfidencePages: number[] };
  wordOverrides?: Record<string, { scored?: boolean; pron?: string }>;
  wordAudioOverrides?: Record<string, string>;
  unknownWords?: string[];
  polyphones?: Array<{ word: string; sentence: string; options: Array<{ key: string; label: string; hint: string }> }>;
  pages: BookPage[];
}

export interface WordEvalResult {
  display_index: number | null;
  engine_index: number;
  word: string;
  status: "ok" | "mispronounced" | "missing" | "inserted" | "unscored";
  tier: "green" | "orange" | "red" | "missing" | "inserted" | "unscored";
  score: number;
  phones: Array<{ phone: string; score: number }>;
}

export interface AssessmentResponse {
  attemptId: string;
  provider: string;
  evalMode: "word" | "sentence";
  overall: {
    score: number;
    accuracy: number;
    fluency: number | null;
    integrity: number;
    stars: number;
  };
  words: WordEvalResult[];
  recordingUrl: string;
  bookBestStars: number;
  createdAt: string;
}

export function apiUrl(path: string): string {
  if (/^https?:\/\//i.test(path)) return path;
  const base = getApiBaseUrl();
  if (!base) return path;
  return `${base}${path.startsWith("/") ? path : `/${path}`}`;
}

export function mediaUrl(path: string): string {
  const full = apiUrl(path);
  const tok = getAuthToken();
  if (!tok || !path) return full;
  // Append token query param when cross-origin (APK) or explicit token exists so <img>/<audio>/<EventSource> authenticate seamlessly
  if (getApiBaseUrl()) {
    const sep = full.includes("?") ? "&" : "?";
    return `${full}${sep}token=${encodeURIComponent(tok)}`;
  }
  return full;
}

async function req<T>(url: string, init?: RequestInit, retriedFailover = false): Promise<T> {
  const fullUrl = apiUrl(url);
  const headers = new Headers(init?.headers || {});
  const tok = getAuthToken();
  if (tok && !headers.has("Authorization")) {
    headers.set("Authorization", `Bearer ${tok}`);
  }

  let res: Response;
  try {
    res = await fetch(fullUrl, {
      credentials: getApiBaseUrl() ? "omit" : "include",
      ...init,
      headers,
    });
  } catch (err: any) {
    if (!retriedFailover && getApiBaseUrl()) {
      const nextUrl = await resolveBestServerUrl();
      if (nextUrl && nextUrl !== getApiBaseUrl()) {
        return req<T>(url, init, true);
      }
      // Retry once after resolving best server URL even if URL stayed same or changed
      if (nextUrl) {
        return req<T>(url, init, true);
      }
    }
    throw new Error(err?.message === "Failed to fetch" ? "无法连接到服务器，请检查网络或服务器地址设置" : err?.message || "网络请求失败");
  }

  if (res.status === 401) {
    await clearAuthToken();
    window.dispatchEvent(new CustomEvent("raz:unauthorized"));
    throw new Error("请先输入家庭 PIN 登录");
  }
  if (!res.ok) {
    let msg = `请求失败 (${res.status})`;
    try {
      const data = await res.json();
      if (data?.detail) msg = data.detail;
    } catch {
      // ignore
    }
    throw new Error(msg);
  }
  return res.json() as Promise<T>;
}

export interface ScanItem {
  bookId: string;
  title: string;
  level: string;
  pdfPath: string;
  audioPath: string;
  reviewStatus: "none" | "pending" | "confirmed";
}

export interface BatchJobItem {
  bookId: string;
  title: string;
  level: string;
  status: "pending" | "running" | "done" | "error" | "cancelled";
  reviewStatus: string;
  lowConfidencePages: number[];
  error: string;
}

export interface BatchJob {
  jobId: string;
  status: "running" | "completed" | "cancelled" | "failed";
  cancelRequested: boolean;
  total: number;
  completedCount: number;
  successCount: number;
  failedCount: number;
  currentIndex: number;
  currentTitle: string;
  currentStep: string;
  startedAt: string;
  finishedAt: string;
  items: BatchJobItem[];
}

export const api = {
  health: () =>
    req<{
      ok: boolean;
      provider: string;
      hasBailian: boolean;
      serverMode?: "full" | "runtime";
      hasRemoteSync?: boolean;
      lanUrls: string[];
    }>("/api/health"),
  authStatus: () => req<{ authenticated: boolean }>("/api/auth/status"),
  login: async (pin: string) => {
    const res = await req<{ ok: boolean; token?: string }>("/api/auth/login", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ pin }),
    });
    if (res.token) {
      await setAuthToken(res.token);
    }
    return res;
  },
  logout: async () => {
    try {
      return await req<{ ok: boolean }>("/api/auth/logout", { method: "POST" });
    } finally {
      await clearAuthToken();
    }
  },

  listBooks: () => req<{ books: BookIndexItem[] }>("/api/books"),
  getBook: (id: string) => req<{ book: BookData; bestBySentence: Record<string, any> }>(`/api/books/${id}`),
  deleteBook: (id: string) => req<{ ok: boolean }>(`/api/books/${id}`, { method: "DELETE" }),
  parentStats: () => req<{ usage: any; recentAttempts: any[]; weakWords: Array<{ word: string; count: number }> }>("/api/stats/parent"),

  scanImport: () => req<{ roots: string[]; items: ScanItem[] }>("/api/import/scan"),
  importLocal: (payload: { pdfPath: string; audioPath: string; title: string; level: string; useCloudOcr: boolean; hasIntroAudio: boolean }) =>
    req<{ book: BookData }>("/api/import/from-local", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  startBatchImport: (payload: {
    items: Array<{ pdfPath: string; audioPath: string; title: string; level: string }>;
    useCloudOcr: boolean;
    hasIntroAudio: boolean;
    autoConfirmClean: boolean;
  }) =>
    req<{ job: BatchJob }>("/api/import/batch", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  getLatestBatchJob: () => req<{ job: BatchJob | null }>("/api/import/batch/latest"),
  getBatchJob: (jobId: string) => req<{ job: BatchJob }>(`/api/import/batch/${jobId}`),
  cancelBatchJob: (jobId: string) => req<{ job: BatchJob }>(`/api/import/batch/${jobId}/cancel`, { method: "POST" }),
  batchConfirmClean: () => req<{ confirmedIds: string[]; skippedIds: string[] }>("/api/import/batch-confirm-clean", { method: "POST" }),
  importUpload: (formData: FormData) =>
    req<{ book: BookData }>("/api/import/upload", {
      method: "POST",
      body: formData,
    }),
  updateDraft: (bookId: string, payload: any) =>
    req<{ book: BookData }>(`/api/import/${bookId}/draft`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    }),
  confirmBook: (bookId: string) =>
    req<{ book: BookData; pregen: { tts_generated: number; gloss_generated: number } }>(`/api/import/${bookId}/confirm`, {
      method: "POST",
    }),
  pushBookToRemote: (bookId: string) =>
    req<{ ok: boolean; bookId: string; title: string; glossSynced: number; wordAudioSynced: number }>(
      `/api/sync/push/${bookId}`,
      { method: "POST" }
    ),

  lookupWord: (word: string, sentenceId: string, overrideKey = "") =>
    req<{ word: string; lemma: string; phonetic: string; pos: string; zhBasic: string; zhContext: string; audioUrl: string }>(
      `/api/dictionary/lookup?word=${encodeURIComponent(word)}&sentence_id=${encodeURIComponent(sentenceId)}&override_key=${encodeURIComponent(overrideKey)}`
    ),

  submitAssessment: (formData: FormData) =>
    req<AssessmentResponse>("/api/assessments", {
      method: "POST",
      body: formData,
    }),
};
