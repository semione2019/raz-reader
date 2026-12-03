<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import WaveSurfer from "wavesurfer.js";
import RegionsPlugin from "wavesurfer.js/dist/plugins/regions.esm.js";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  FolderSearch,
  Pause,
  Play,
  RefreshCw,
  Save,
  Sparkles,
  Upload,
} from "lucide-vue-next";
import { api, mediaUrl, type BatchJob, type BookData, type ScanItem } from "../api/client";
import { useAppStore } from "../stores/app";

const route = useRoute();
const router = useRouter();
const store = useAppStore();

const book = ref<BookData | null>(null);
const scanRoots = ref<string[]>([]);
const scanItems = ref<ScanItem[]>([]);
const selectedPdfPaths = ref<Set<string>>(new Set());
const autoConfirmClean = ref(true);
const batchJob = ref<BatchJob | null>(null);
let batchPollTimer: number | null = null;
const scanning = ref(false);
const importing = ref(false);
const saving = ref(false);
const confirming = ref(false);
const statusMsg = ref("");
const errorMsg = ref("");

// Upload fallback form
const uploadPdf = ref<File | null>(null);
const uploadAudio = ref<File | null>(null);
const uploadTitle = ref("");
const uploadLevel = ref("J");
const useCloudOcr = ref(false);
const hasIntroAudio = ref(true);

// Active page in workbench
const activePageNum = ref<number>(1);

// Wavesurfer
const waveContainer = ref<HTMLDivElement | null>(null);
let ws: WaveSurfer | null = null;
let regionsPlugin: RegionsPlugin | null = null;
const wsPlaying = ref(false);
const wsReady = ref(false);
const wsLoadingMsg = ref("");
const currentTime = ref(0);
const totalDuration = ref(0);
const zoomPxPerSec = ref(15);
const stopAtSec = ref<number | null>(null);
const pushingRemote = ref(false);
const fullAudioUrl = computed(() => (book.value ? mediaUrl(`/api/books/${book.value.id}/assets/${book.value.audioFile}`) : ""));

function fmtTime(sec: number): string {
  const m = Math.floor(sec / 60);
  const s = Math.floor(sec % 60);
  const ds = Math.floor((sec % 1) * 10);
  return `${String(m).padStart(2, "0")}:${String(s).padStart(2, "0")}.${ds}`;
}

const contentPages = computed(() => (book.value?.pages || []).filter((p) => p.pageType === "content"));
const activePage = computed(() => book.value?.pages.find((p) => p.pageNumber === activePageNum.value) || null);

const selectableItems = computed(() => scanItems.value.filter((i) => !!i.audioPath));
const selectedCount = computed(() => selectedPdfPaths.value.size);
const pendingCleanCount = computed(() => scanItems.value.filter((i) => i.reviewStatus === "pending").length);

function selectAllUnimported() {
  const next = new Set<string>();
  for (const it of scanItems.value) {
    if (it.audioPath && it.reviewStatus === "none") {
      next.add(it.pdfPath);
    }
  }
  selectedPdfPaths.value = next;
}

function clearSelection() {
  selectedPdfPaths.value = new Set();
}

function toggleSelect(pdfPath: string) {
  const next = new Set(selectedPdfPaths.value);
  if (next.has(pdfPath)) next.delete(pdfPath);
  else next.add(pdfPath);
  selectedPdfPaths.value = next;
}

async function loadScan() {
  scanning.value = true;
  try {
    const res = await api.scanImport();
    scanRoots.value = res.roots;
    scanItems.value = res.items;
    selectAllUnimported();
  } catch (e: any) {
    errorMsg.value = e.message;
  } finally {
    scanning.value = false;
  }
}

function stopBatchPolling() {
  if (batchPollTimer !== null) {
    clearInterval(batchPollTimer);
    batchPollTimer = null;
  }
}

function startBatchPolling(jobId: string) {
  stopBatchPolling();
  batchPollTimer = window.setInterval(async () => {
    try {
      const res = await api.getBatchJob(jobId);
      batchJob.value = res.job;
      if (res.job.status !== "running") {
        stopBatchPolling();
        await loadScan();
      }
    } catch {
      stopBatchPolling();
    }
  }, 1200);
}

async function startBatchImport() {
  const chosen = scanItems.value.filter((i) => selectedPdfPaths.value.has(i.pdfPath) && i.audioPath);
  if (chosen.length === 0) {
    errorMsg.value = "请先勾选至少 1 本已匹配音频的绘本";
    return;
  }
  errorMsg.value = "";
  try {
    const res = await api.startBatchImport({
      items: chosen.map((i) => ({ pdfPath: i.pdfPath, audioPath: i.audioPath, title: i.title, level: i.level })),
      useCloudOcr: useCloudOcr.value,
      hasIntroAudio: hasIntroAudio.value,
      autoConfirmClean: autoConfirmClean.value,
    });
    batchJob.value = res.job;
    startBatchPolling(res.job.jobId);
  } catch (e: any) {
    errorMsg.value = e.message;
  }
}

async function cancelBatch() {
  if (!batchJob.value) return;
  const res = await api.cancelBatchJob(batchJob.value.jobId);
  batchJob.value = res.job;
}

async function confirmAllCleanDrafts() {
  errorMsg.value = "";
  statusMsg.value = "正在批量确认所有无异常草稿并导出音频...";
  try {
    const res = await api.batchConfirmClean();
    statusMsg.value = `已一键上架 ${res.confirmedIds.length} 本绘本` + (res.skippedIds.length ? `，另有 ${res.skippedIds.length} 本含低置信度页需人工校对` : "");
    await loadScan();
  } catch (e: any) {
    errorMsg.value = e.message;
  }
}

async function loadBook(bookId: string) {
  errorMsg.value = "";
  const res = await api.getBook(bookId);
  book.value = res.book;
  const firstContent = res.book.pages.find((p) => p.pageType === "content");
  activePageNum.value = firstContent ? firstContent.pageNumber : res.book.pages[0]?.pageNumber || 1;
  await nextTick();
  initWaveSurfer();
}

async function importFromLocal(item: { title: string; level: string; pdfPath: string; audioPath: string }) {
  if (!item.audioPath) {
    errorMsg.value = `未找到与 ${item.title}.pdf 同名的 MP3 音频文件`;
    return;
  }
  importing.value = true;
  errorMsg.value = "";
  statusMsg.value = "正在拆页、本地 OCR 识字并自动对齐长音频，请稍候...";
  try {
    const res = await api.importLocal({
      pdfPath: item.pdfPath,
      audioPath: item.audioPath,
      title: item.title,
      level: item.level,
      useCloudOcr: useCloudOcr.value,
      hasIntroAudio: hasIntroAudio.value,
    });
    book.value = res.book;
    router.replace(`/import/${res.book.id}`);
    const firstContent = res.book.pages.find((p) => p.pageType === "content");
    activePageNum.value = firstContent ? firstContent.pageNumber : 1;
    await nextTick();
    initWaveSurfer();
    statusMsg.value = "解析完成！请核对标黄页面与文本，确认无误后点击「确认校对并入库」。";
  } catch (e: any) {
    errorMsg.value = e.message;
    statusMsg.value = "";
  } finally {
    importing.value = false;
  }
}

async function importFromUpload() {
  if (!uploadPdf.value || !uploadAudio.value) {
    errorMsg.value = "请同时选择 PDF 和整本 MP3 文件";
    return;
  }
  importing.value = true;
  errorMsg.value = "";
  statusMsg.value = "正在上传并解析 PDF 与长音频...";
  try {
    const fd = new FormData();
    fd.append("pdf", uploadPdf.value);
    fd.append("audio", uploadAudio.value);
    fd.append("title", uploadTitle.value);
    fd.append("level", uploadLevel.value);
    fd.append("useCloudOcr", String(useCloudOcr.value));
    fd.append("hasIntroAudio", String(hasIntroAudio.value));
    const res = await api.importUpload(fd);
    book.value = res.book;
    router.replace(`/import/${res.book.id}`);
    const firstContent = res.book.pages.find((p) => p.pageType === "content");
    activePageNum.value = firstContent ? firstContent.pageNumber : 1;
    await nextTick();
    initWaveSurfer();
    statusMsg.value = "解析完成！请核对文本与音频区间。";
  } catch (e: any) {
    errorMsg.value = e.message;
  } finally {
    importing.value = false;
  }
}

function initWaveSurfer() {
  if (ws) {
    ws.destroy();
    ws = null;
  }
  if (!book.value || !waveContainer.value) return;
  wsReady.value = false;
  wsLoadingMsg.value = "正在加载并解码完整原始音频...";
  const audioUrl = fullAudioUrl.value;

  regionsPlugin = RegionsPlugin.create();
  ws = WaveSurfer.create({
    container: waveContainer.value,
    backend: "WebAudio",
    fetchParams: { credentials: "include" },
    waveColor: "#cbd5e1",
    progressColor: "#f59e0b",
    cursorColor: "#d97706",
    height: 96,
    minPxPerSec: zoomPxPerSec.value,
    autoScroll: true,
    autoCenter: true,
    normalize: true,
    plugins: [regionsPlugin],
  });

  ws.load(audioUrl);
  ws.on("ready", (dur: number) => {
    wsReady.value = true;
    wsLoadingMsg.value = "";
    totalDuration.value = Number(dur.toFixed(2));
    syncRegionsFromBook();
  });
  ws.on("error", (err: any) => {
    wsLoadingMsg.value = `音频波形加载失败: ${err?.message || err}`;
  });
  ws.on("play", () => (wsPlaying.value = true));
  ws.on("pause", () => {
    wsPlaying.value = false;
    stopAtSec.value = null;
  });
  ws.on("timeupdate", (t: number) => {
    currentTime.value = Number(t.toFixed(2));
    if (stopAtSec.value !== null && t >= stopAtSec.value) {
      stopAtSec.value = null;
      ws?.pause();
    }
  });

  regionsPlugin.on("region-updated", (region: any) => {
    const pageNum = Number(region.id.replace("p-", ""));
    const pg = book.value?.pages.find((p) => p.pageNumber === pageNum);
    if (pg) {
      pg.audioStartSec = Number(region.start.toFixed(2));
      pg.audioEndSec = Number(region.end.toFixed(2));
    }
  });

  regionsPlugin.on("region-clicked", (region: any, e: MouseEvent) => {
    e.stopPropagation();
    const pageNum = Number(region.id.replace("p-", ""));
    activePageNum.value = pageNum;
    stopAtSec.value = region.end;
    ws?.setTime(region.start);
    ws?.play();
  });
}

function updateZoom() {
  if (ws && wsReady.value) {
    ws.zoom(zoomPxPerSec.value);
  }
}

function syncRegionsFromBook() {
  if (!regionsPlugin || !book.value) return;
  regionsPlugin.clearRegions();
  for (const p of book.value.pages) {
    if (p.pageType !== "content" && !(p.pageType === "cover" && p.audioEndSec > p.audioStartSec)) continue;
    const isActive = p.pageNumber === activePageNum.value;
    const isLow = p.alignConfidence < 0.72;
    regionsPlugin.addRegion({
      id: `p-${p.pageNumber}`,
      start: p.audioStartSec,
      end: Math.max(p.audioStartSec + 0.3, p.audioEndSec),
      content: p.pageType === "cover" ? `封面P${p.pageNumber}` : `P${p.pageNumber}`,
      color: isActive
        ? "rgba(245, 158, 11, 0.35)"
        : p.pageType === "cover"
        ? "rgba(16, 185, 129, 0.22)"
        : isLow
        ? "rgba(234, 179, 8, 0.25)"
        : "rgba(99, 102, 241, 0.16)",
      drag: true,
      resize: true,
    });
  }
}

function selectPage(pageNum: number) {
  activePageNum.value = pageNum;
  syncRegionsFromBook();
  const pg = book.value?.pages.find((p) => p.pageNumber === pageNum);
  if (pg && (pg.pageType === "content" || (pg.pageType === "cover" && pg.audioEndSec > pg.audioStartSec)) && ws && wsReady.value) {
    ws.setTime(pg.audioStartSec);
  }
}

function playPageInterval(pg: { audioStartSec: number; audioEndSec: number }) {
  if (!ws || !wsReady.value) return;
  stopAtSec.value = pg.audioEndSec;
  ws.setTime(pg.audioStartSec);
  ws.play();
}

function toggleUnknownWordScored(word: string) {
  if (!book.value) return;
  const low = word.toLowerCase();
  const ov = (book.value.wordOverrides ||= {});
  const cur = ov[low]?.scored ?? true;
  ov[low] = { ...(ov[low] || {}), scored: !cur };
}

function setUnknownWordPron(word: string, pron: string) {
  if (!book.value) return;
  const low = word.toLowerCase();
  const ov = (book.value.wordOverrides ||= {});
  ov[low] = { ...(ov[low] || {}), pron };
}

function setPolyphoneOverride(word: string, key: string) {
  if (!book.value) return;
  const ov = (book.value.wordAudioOverrides ||= {});
  ov[word] = key;
}

async function saveDraft(realign = false) {
  if (!book.value) return;
  saving.value = true;
  errorMsg.value = "";
  try {
    const res = await api.updateDraft(book.value.id, {
      title: book.value.title,
      level: book.value.level,
      coverPageNumber: book.value.coverPageNumber,
      pages: book.value.pages.map((p) => ({
        pageNumber: p.pageNumber,
        pageType: p.pageType,
        text: p.textSource.extracted,
        audioStartSec: p.audioStartSec,
        audioEndSec: p.audioEndSec,
      })),
      wordOverrides: book.value.wordOverrides || {},
      wordAudioOverrides: book.value.wordAudioOverrides || {},
      realignSilenceDp: realign,
      hasIntroAudio: hasIntroAudio.value,
    });
    book.value = res.book;
    syncRegionsFromBook();
    statusMsg.value = realign ? "已重新执行静音分段对齐" : "草稿已保存（尚待确认校对门禁）";
  } catch (e: any) {
    errorMsg.value = e.message;
  } finally {
    saving.value = false;
  }
}

async function confirmAndPublish() {
  if (!book.value) return;
  confirming.value = true;
  errorMsg.value = "";
  statusMsg.value = "正在切分分页 AAC 音频片段并预生成词典资源...";
  try {
    // Save latest edits first
    await saveDraft(false);
    const res = await api.confirmBook(book.value.id);
    book.value = res.book;
    statusMsg.value = `校对通过！已导出全部独立分页音频（预生成发音 ${res.pregen.tts_generated} 词、语境释义 ${res.pregen.gloss_generated} 条）。`;
  } catch (e: any) {
    errorMsg.value = e.message;
  } finally {
    confirming.value = false;
  }
}

async function pushToRemote() {
  if (!book.value) return;
  pushingRemote.value = true;
  errorMsg.value = "";
  try {
    const res = await api.pushBookToRemote(book.value.id);
    statusMsg.value = `已同步到极空间/远端服务器：《${res.title}》（词典释义 ${res.glossSynced} 条，单词语音 ${res.wordAudioSynced} 个）。`;
  } catch (e: any) {
    errorMsg.value = e.message || "同步失败";
  } finally {
    pushingRemote.value = false;
  }
}

function onKeyDown(e: KeyboardEvent) {
  const tag = (e.target as HTMLElement)?.tagName;
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return;
  if (!ws || !wsReady.value || !activePage.value) return;
  if (e.code === "Space") {
    e.preventDefault();
    ws.playPause();
  } else if (e.key === "[") {
    e.preventDefault();
    activePage.value.audioStartSec = Number(ws.getCurrentTime().toFixed(2));
    syncRegionsFromBook();
  } else if (e.key === "]") {
    e.preventDefault();
    activePage.value.audioEndSec = Number(ws.getCurrentTime().toFixed(2));
    const idx = contentPages.value.findIndex((p) => p.pageNumber === activePage.value?.pageNumber);
    if (idx >= 0 && idx + 1 < contentPages.value.length) {
      activePageNum.value = contentPages.value[idx + 1].pageNumber;
    }
    syncRegionsFromBook();
  }
}

onMounted(async () => {
  window.addEventListener("keydown", onKeyDown);
  const idParam = route.params.bookId as string | undefined;
  if (idParam) {
    await loadBook(idParam);
  } else {
    await loadScan();
    try {
      const latest = await api.getLatestBatchJob();
      if (latest.job) {
        batchJob.value = latest.job;
        if (latest.job.status === "running") {
          startBatchPolling(latest.job.jobId);
        }
      }
    } catch {
      // ignore
    }
  }
});

onBeforeUnmount(() => {
  window.removeEventListener("keydown", onKeyDown);
  stopBatchPolling();
  ws?.destroy();
});
</script>

<template>
  <div class="min-h-screen bg-slate-50 pb-16">
    <header class="sticky top-0 z-20 bg-white border-b border-slate-200 px-4 py-3">
      <div class="max-w-7xl mx-auto flex flex-wrap items-center justify-between gap-3">
        <div class="flex items-center gap-3">
          <button @click="router.push('/')" class="flex items-center gap-1 text-sm font-medium text-slate-600 hover:text-slate-900 cursor-pointer">
            <ArrowLeft class="w-4 h-4" />
            <span>书架</span>
          </button>
          <h1 class="font-bold text-slate-800">{{ book ? `校对工作台：${book.title}` : "导入 RAZ 绘本（PDF + 整本 MP3）" }}</h1>
        </div>

        <div v-if="book" class="flex flex-wrap items-center gap-2">
          <button
            @click="saveDraft(true)"
            :disabled="saving || confirming"
            class="flex items-center gap-1.5 text-xs px-3 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 font-medium cursor-pointer"
          >
            <RefreshCw class="w-3.5 h-3.5" />
            <span>{{ saving ? "正在重新对齐..." : "重新 AI 词级对齐" }}</span>
          </button>
          <button
            @click="saveDraft(false)"
            :disabled="saving || confirming"
            class="flex items-center gap-1.5 text-xs px-3 py-2 rounded-xl border border-amber-300 bg-amber-50 hover:bg-amber-100 text-amber-800 font-semibold cursor-pointer"
          >
            <Save class="w-3.5 h-3.5" />
            <span>保存草稿</span>
          </button>
          <button
            @click="confirmAndPublish"
            :disabled="confirming"
            class="flex items-center gap-1.5 text-xs px-4 py-2 rounded-xl bg-emerald-600 hover:bg-emerald-700 text-white font-semibold shadow-sm cursor-pointer disabled:opacity-60"
          >
            <CheckCircle2 class="w-4 h-4" />
            <span>{{ confirming ? "正在导出与预生成..." : "确认校对并开启评测" }}</span>
          </button>
          <button
            v-if="book.review.status === 'confirmed'"
            @click="router.push(`/read/${book.id}`)"
            class="text-xs px-3.5 py-2 rounded-xl bg-amber-500 hover:bg-amber-600 text-white font-semibold cursor-pointer"
          >
            进入点读
          </button>
          <button
            v-if="store.hasRemoteSync && book.review.status === 'confirmed'"
            @click="pushToRemote"
            :disabled="pushingRemote"
            class="flex items-center gap-1.5 text-xs px-3.5 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white font-semibold cursor-pointer disabled:opacity-60"
          >
            <Upload class="w-3.5 h-3.5" />
            <span>{{ pushingRemote ? "同步中..." : "同步到极空间/云端" }}</span>
          </button>
        </div>
      </div>
    </header>

    <main class="max-w-7xl mx-auto px-4 pt-6 space-y-5">
      <p v-if="errorMsg" class="p-3.5 rounded-xl bg-rose-50 text-rose-700 text-sm border border-rose-200">{{ errorMsg }}</p>
      <p v-if="statusMsg" class="p-3.5 rounded-xl bg-emerald-50 text-emerald-800 text-sm border border-emerald-200">{{ statusMsg }}</p>

      <!-- Step 1: Select PDF + MP3 & Batch Queue -->
      <div v-if="!book" class="space-y-6">
        <!-- Live Batch Progress Queue Panel -->
        <div v-if="batchJob" class="bg-white rounded-2xl border-2 border-amber-300 p-5 shadow-sm space-y-4">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h2 class="font-bold text-slate-800 flex items-center gap-2">
                <span>批量制书队列</span>
                <span
                  class="text-xs px-2.5 py-0.5 rounded-full font-semibold"
                  :class="
                    batchJob.status === 'running'
                      ? 'bg-amber-100 text-amber-800'
                      : batchJob.status === 'completed'
                      ? 'bg-emerald-100 text-emerald-700'
                      : 'bg-slate-100 text-slate-600'
                  "
                >
                  {{
                    batchJob.status === "running"
                      ? `进行中 (${batchJob.completedCount}/${batchJob.total})`
                      : batchJob.status === "completed"
                      ? `已完成 (成功 ${batchJob.successCount} / 失败 ${batchJob.failedCount})`
                      : batchJob.status === "cancelled"
                      ? "已取消"
                      : "异常中断"
                  }}
                </span>
              </h2>
              <p class="text-xs text-slate-500 mt-1">{{ batchJob.currentStep }}</p>
            </div>
            <div class="flex items-center gap-2">
              <button
                v-if="batchJob.status === 'running'"
                @click="cancelBatch"
                :disabled="batchJob.cancelRequested"
                class="px-3 py-1.5 rounded-xl bg-rose-50 text-rose-700 border border-rose-200 text-xs font-semibold cursor-pointer disabled:opacity-50"
              >
                {{ batchJob.cancelRequested ? "正在停止..." : "停止剩余队列" }}
              </button>
              <button
                v-else
                @click="batchJob = null"
                class="px-3 py-1.5 rounded-xl bg-slate-100 text-slate-600 text-xs font-medium cursor-pointer"
              >
                收起队列记录
              </button>
            </div>
          </div>

          <div class="w-full h-3 bg-slate-100 rounded-full overflow-hidden">
            <div
              class="h-full bg-amber-500 transition-all duration-300"
              :style="{ width: `${Math.round((batchJob.completedCount / Math.max(1, batchJob.total)) * 100)}%` }"
            />
          </div>

          <div class="grid sm:grid-cols-2 lg:grid-cols-3 gap-2.5 max-h-64 overflow-y-auto">
            <div
              v-for="ji in batchJob.items"
              :key="ji.bookId + ji.title"
              class="p-2.5 rounded-xl border text-xs flex items-center justify-between gap-2"
              :class="
                ji.status === 'running'
                  ? 'border-amber-400 bg-amber-50/70'
                  : ji.status === 'done'
                  ? 'border-emerald-200 bg-emerald-50/40'
                  : ji.status === 'error'
                  ? 'border-rose-200 bg-rose-50/50'
                  : 'border-slate-100 bg-slate-50/50'
              "
            >
              <div class="min-w-0">
                <div class="font-semibold text-slate-800 truncate">[{{ ji.level }}] {{ ji.title }}</div>
                <div class="text-[11px] text-slate-500 mt-0.5 truncate">
                  <template v-if="ji.status === 'pending'">排队等待中</template>
                  <template v-else-if="ji.status === 'running'">正在解析与导出...</template>
                  <template v-else-if="ji.status === 'done'">
                    {{ ji.reviewStatus === "confirmed" ? "✅ 已自动上架" : `⚠ 待校对（${ji.lowConfidencePages.length} 页标黄）` }}
                  </template>
                  <template v-else-if="ji.status === 'error'">❌ {{ ji.error }}</template>
                  <template v-else>已取消</template>
                </div>
              </div>
              <div v-if="ji.status === 'done'" class="shrink-0 flex gap-1">
                <button
                  v-if="ji.reviewStatus === 'confirmed'"
                  @click="router.push(`/read/${ji.bookId}`)"
                  class="px-2 py-1 rounded bg-amber-500 text-white font-semibold cursor-pointer"
                >
                  点读
                </button>
                <button
                  @click="loadBook(ji.bookId)"
                  class="px-2 py-1 rounded bg-white border border-slate-200 text-slate-700 font-medium cursor-pointer"
                >
                  校对
                </button>
              </div>
            </div>
          </div>
        </div>

        <div class="grid lg:grid-cols-3 gap-6">
          <div class="lg:col-span-2 bg-white rounded-2xl border border-slate-200 p-5 shadow-sm">
            <div class="flex flex-wrap items-center justify-between gap-2 mb-3">
              <h2 class="font-bold text-slate-800 flex items-center gap-2">
                <FolderSearch class="w-5 h-5 text-amber-500" />
                <span>本地白名单目录直读与批量导入</span>
              </h2>
              <div class="flex items-center gap-3 text-xs">
                <button @click="selectAllUnimported" class="text-amber-700 hover:underline cursor-pointer">全选未导入</button>
                <button @click="clearSelection" class="text-slate-500 hover:underline cursor-pointer">清空勾选</button>
                <button @click="loadScan" :disabled="scanning" class="text-amber-700 font-semibold hover:underline cursor-pointer">
                  {{ scanning ? "扫描中..." : "刷新扫描" }}
                </button>
              </div>
            </div>
            <p class="text-xs text-slate-400 mb-3">白名单目录：{{ scanRoots.join(" ; ") || "未配置" }} · 共发现 {{ scanItems.length }} 本</p>

            <div class="flex flex-wrap items-center gap-4 text-xs text-slate-600 mb-3 pb-3 border-b border-slate-100">
              <label class="flex items-center gap-1.5 cursor-pointer">
                <input type="checkbox" v-model="hasIntroAudio" class="rounded text-amber-500" />
                <span>音频开头含书名/作者朗读</span>
              </label>
              <label class="flex items-center gap-1.5 cursor-pointer">
                <input type="checkbox" v-model="useCloudOcr" class="rounded text-amber-500" />
                <span>扫描件优先用百炼 Qwen-VL 识字</span>
              </label>
              <label class="flex items-center gap-1.5 cursor-pointer font-semibold text-emerald-700">
                <input type="checkbox" v-model="autoConfirmClean" class="rounded text-emerald-600" />
                <span>无异常页自动通过校对并上架</span>
              </label>
            </div>

            <!-- Batch Action Bar -->
            <div class="flex flex-wrap items-center justify-between gap-2 mb-3 bg-amber-50/70 border border-amber-200 rounded-xl px-3.5 py-2.5">
              <span class="text-xs text-amber-900 font-medium">
                已勾选 <b>{{ selectedCount }}</b> / {{ selectableItems.length }} 本可导入绘本
              </span>
              <div class="flex flex-wrap gap-2">
                <button
                  v-if="pendingCleanCount > 0"
                  @click="confirmAllCleanDrafts"
                  class="px-3 py-1.5 rounded-lg bg-emerald-600 hover:bg-emerald-700 text-white text-xs font-semibold cursor-pointer"
                >
                  一键确认全部无异常草稿
                </button>
                <button
                  @click="startBatchImport"
                  :disabled="selectedCount === 0 || batchJob?.status === 'running'"
                  class="px-4 py-1.5 rounded-lg bg-amber-500 hover:bg-amber-600 text-white text-xs font-bold shadow-sm cursor-pointer disabled:opacity-40"
                >
                  {{ batchJob?.status === "running" ? "队列执行中..." : `一键批量导入 (${selectedCount} 本)` }}
                </button>
              </div>
            </div>

            <div v-if="scanItems.length === 0" class="py-8 text-center text-sm text-slate-400">未在白名单目录扫描到 PDF 文件</div>
            <div v-else class="space-y-2 max-h-[28rem] overflow-y-auto">
              <div
                v-for="item in scanItems"
                :key="item.pdfPath"
                class="p-3 rounded-xl border border-slate-100 hover:border-amber-300 bg-slate-50/50 flex items-center justify-between gap-3"
              >
                <div class="flex items-center gap-3 min-w-0">
                  <input
                    type="checkbox"
                    :checked="selectedPdfPaths.has(item.pdfPath)"
                    :disabled="!item.audioPath"
                    @change="toggleSelect(item.pdfPath)"
                    class="rounded text-amber-500 w-4 h-4 shrink-0 cursor-pointer"
                  />
                  <div class="min-w-0">
                    <div class="font-semibold text-sm text-slate-800 truncate flex items-center gap-1.5">
                      <span class="inline-block px-1.5 py-0.5 text-[10px] rounded bg-amber-100 text-amber-800">{{ item.level }}</span>
                      <span class="truncate">{{ item.title }}</span>
                      <span
                        v-if="item.reviewStatus === 'confirmed'"
                        class="text-[10px] px-1.5 py-0.5 rounded bg-emerald-100 text-emerald-700 shrink-0"
                      >
                        已上架
                      </span>
                      <span
                        v-else-if="item.reviewStatus === 'pending'"
                        class="text-[10px] px-1.5 py-0.5 rounded bg-amber-100 text-amber-800 shrink-0"
                      >
                        待校对
                      </span>
                    </div>
                    <div class="text-[11px] text-slate-400 truncate mt-0.5">
                      {{ item.audioPath ? `已匹配音频: ${item.audioPath}` : "⚠ 未找到同名 MP3" }}
                    </div>
                  </div>
                </div>
                <div class="flex items-center gap-1.5 shrink-0">
                  <button
                    v-if="item.reviewStatus !== 'none'"
                    @click="loadBook(item.bookId)"
                    class="px-2.5 py-1.5 rounded-lg bg-white border border-slate-200 hover:bg-slate-100 text-slate-700 text-xs font-medium cursor-pointer"
                  >
                    打开校对
                  </button>
                  <button
                    @click="importFromLocal(item)"
                    :disabled="importing || !item.audioPath || batchJob?.status === 'running'"
                    class="px-3 py-1.5 rounded-lg bg-amber-500 hover:bg-amber-600 text-white text-xs font-semibold cursor-pointer disabled:opacity-40"
                  >
                    {{ item.reviewStatus === "none" ? "单本导入" : "重新导入" }}
                  </button>
                </div>
              </div>
            </div>
          </div>

          <div class="bg-white rounded-2xl border border-slate-200 p-5 shadow-sm space-y-4 h-fit">
            <h2 class="font-bold text-slate-800 flex items-center gap-2">
              <Upload class="w-5 h-5 text-indigo-500" />
              <span>浏览器手动上传（备用）</span>
            </h2>
            <div class="grid grid-cols-2 gap-3">
              <div>
                <label class="text-xs text-slate-500 block mb-1">绘本标题（可选）</label>
                <input v-model="uploadTitle" placeholder="留空则取 PDF 文件名" class="w-full px-3 py-2 text-sm rounded-xl border border-slate-200" />
              </div>
              <div>
                <label class="text-xs text-slate-500 block mb-1">RAZ 级别</label>
                <input v-model="uploadLevel" placeholder="AA / A / J..." class="w-full px-3 py-2 text-sm rounded-xl border border-slate-200 uppercase" />
              </div>
            </div>
            <div>
              <label class="text-xs text-slate-500 block mb-1">选择 PDF 文件</label>
              <input type="file" accept=".pdf" @change="uploadPdf = ($event.target as HTMLInputElement).files?.[0] || null" class="text-xs" />
            </div>
            <div>
              <label class="text-xs text-slate-500 block mb-1">选择整本 MP3/M4A 音频</label>
              <input type="file" accept=".mp3,.m4a,.wav" @change="uploadAudio = ($event.target as HTMLInputElement).files?.[0] || null" class="text-xs" />
            </div>
            <button
              @click="importFromUpload"
              :disabled="importing"
              class="w-full py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-semibold cursor-pointer disabled:opacity-50"
            >
              {{ importing ? "正在解析 PDF 与对齐音频..." : "上传并开始解析" }}
            </button>
          </div>
        </div>
      </div>

      <!-- Step 2: Waveform & Text Review Workbench -->
      <template v-else>
        <!-- Book Metadata + Waveform -->
        <div class="bg-white rounded-2xl border border-slate-200 p-4 shadow-sm space-y-3">
          <div class="flex flex-wrap items-center justify-between gap-3">
            <div class="flex flex-wrap items-center gap-3">
              <input v-model="book.title" class="font-bold text-slate-800 px-2.5 py-1 rounded-lg border border-slate-200 text-sm" />
              <input v-model="book.level" class="w-16 text-center font-bold px-2 py-1 rounded-lg border border-slate-200 text-sm uppercase" />
              <span
                class="text-xs px-2.5 py-1 rounded-full font-semibold"
                :class="book.review.status === 'confirmed' ? 'bg-emerald-100 text-emerald-700' : 'bg-amber-100 text-amber-800'"
              >
                {{ book.review.status === "confirmed" ? "已通过校对" : "待确认校对" }}
              </span>
            </div>
            <div class="flex flex-wrap items-center gap-3 text-xs text-slate-500">
              <span>快捷键：Space 播放/暂停，[ 设起点，] 设终点并跳下一页</span>
              <label class="flex items-center gap-1.5">
                <span>缩放</span>
                <input type="range" min="10" max="80" v-model.number="zoomPxPerSec" @input="updateZoom" class="w-20 accent-amber-500" />
              </label>
              <button
                @click="stopAtSec = null; ws?.playPause()"
                :disabled="!wsReady"
                class="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-amber-500 text-white font-semibold cursor-pointer disabled:opacity-50"
              >
                <Pause v-if="wsPlaying" class="w-3.5 h-3.5" />
                <Play v-else class="w-3.5 h-3.5" />
                <span>{{ fmtTime(currentTime) }} / {{ fmtTime(totalDuration) }}</span>
              </button>
            </div>
          </div>

          <p v-if="wsLoadingMsg" class="text-xs text-amber-700">{{ wsLoadingMsg }}</p>
          <div ref="waveContainer" class="w-full overflow-x-auto rounded-xl bg-slate-50 border border-slate-200 p-2" />
          <div class="flex items-center gap-3 pt-1">
            <span class="text-xs font-medium text-slate-500 shrink-0">完整原始音频试听：</span>
            <audio :src="fullAudioUrl" controls preload="metadata" class="w-full h-9" />
          </div>
        </div>

        <!-- Unknown words & Polyphones Check -->
        <div
          v-if="(book.unknownWords && book.unknownWords.length > 0) || (book.polyphones && book.polyphones.length > 0)"
          class="bg-amber-50/70 rounded-2xl border border-amber-200 p-4 space-y-3"
        >
          <div class="text-sm font-bold text-amber-900 flex items-center gap-1.5">
            <Sparkles class="w-4 h-4 text-amber-600" />
            <span>词典未收录词（如人名）与多音词确认</span>
          </div>

          <div v-if="book.unknownWords && book.unknownWords.length > 0" class="flex flex-wrap gap-2">
            <div
              v-for="uw in book.unknownWords"
              :key="uw"
              class="bg-white px-3 py-1.5 rounded-xl border border-amber-200 text-xs flex items-center gap-2"
            >
              <span class="font-bold text-slate-800">{{ uw }}</span>
              <button
                @click="toggleUnknownWordScored(uw)"
                class="px-2 py-0.5 rounded bg-slate-100 hover:bg-slate-200 cursor-pointer"
              >
                {{ (book.wordOverrides?.[uw.toLowerCase()]?.scored ?? true) ? "计分中(点此免计分)" : "已设为不计分" }}
              </button>
              <input
                :value="book.wordOverrides?.[uw.toLowerCase()]?.pron || ''"
                @input="setUnknownWordPron(uw, ($event.target as HTMLInputElement).value)"
                placeholder="可选音素如 s ae m"
                class="w-28 px-2 py-0.5 border border-slate-200 rounded text-[11px]"
              />
            </div>
          </div>

          <div v-if="book.polyphones && book.polyphones.length > 0" class="space-y-2">
            <div
              v-for="pf in book.polyphones"
              :key="pf.word"
              class="bg-white px-3 py-2 rounded-xl border border-amber-200 text-xs flex flex-wrap items-center justify-between gap-2"
            >
              <div>
                <span class="font-bold text-amber-800 mr-2">多音词「{{ pf.word }}」</span>
                <span class="text-slate-500">例句: {{ pf.sentence }}</span>
              </div>
              <div class="flex gap-2">
                <button
                  v-for="opt in pf.options"
                  :key="opt.key"
                  @click="setPolyphoneOverride(pf.word, opt.key)"
                  class="px-2.5 py-1 rounded-lg border cursor-pointer"
                  :class="book.wordAudioOverrides?.[pf.word] === opt.key ? 'bg-amber-500 text-white border-amber-500' : 'bg-slate-50 text-slate-700 border-slate-200'"
                >
                  {{ opt.label }}
                </button>
              </div>
            </div>
          </div>
        </div>

        <!-- Pages Grid -->
        <div class="grid md:grid-cols-2 gap-4">
          <div
            v-for="p in book.pages"
            :key="p.pageNumber"
            @click="selectPage(p.pageNumber)"
            class="bg-white rounded-2xl border p-4 shadow-sm transition flex gap-4 cursor-pointer"
            :class="[
              activePageNum === p.pageNumber ? 'border-amber-500 ring-2 ring-amber-200' : 'border-slate-200',
              p.pageType === 'content' && p.alignConfidence < 0.72 ? 'bg-amber-50/40' : '',
            ]"
          >
            <img
              :src="mediaUrl(`/api/books/${book.id}/assets/${p.image.thumb}`)"
              class="w-24 h-32 object-cover rounded-xl border border-slate-100 shrink-0 bg-slate-50"
            />
            <div class="flex-1 min-w-0 space-y-2">
              <div class="flex items-center justify-between gap-2">
                <span class="text-xs font-bold text-slate-700">第 {{ p.pageNumber }} 页</span>
                <div class="flex items-center gap-1.5">
                  <span
                    v-if="p.pageType === 'content' && p.alignConfidence < 0.72"
                    class="inline-flex items-center gap-1 text-[11px] px-2 py-0.5 rounded-full bg-amber-100 text-amber-800 font-semibold"
                  >
                    <AlertTriangle class="w-3 h-3" />
                    需核对 ({{ Math.round(p.alignConfidence * 100) }}%)
                  </span>
                  <select
                    v-model="p.pageType"
                    @click.stop
                    class="text-xs px-2 py-1 rounded-lg border border-slate-200 bg-white"
                  >
                    <option value="cover">封面 (cover)</option>
                    <option value="content">正文朗读页</option>
                    <option value="ignored">忽略 (版权/词汇表)</option>
                  </select>
                </div>
              </div>

              <template v-if="p.pageType === 'content' || p.pageType === 'cover'">
                <textarea
                  v-if="p.pageType === 'content'"
                  v-model="p.textSource.extracted"
                  @click.stop
                  rows="3"
                  class="w-full text-sm px-2.5 py-2 rounded-xl border border-slate-200 focus:border-amber-500 outline-none"
                  placeholder="输入或校对该页英文正文..."
                />
                <p v-else class="text-xs text-emerald-700 font-medium pt-1">封面页（书名朗读区间）</p>
                <div class="flex items-center justify-between gap-2 text-xs">
                  <div class="flex items-center gap-1.5">
                    <input
                      type="number"
                      step="0.1"
                      v-model.number="p.audioStartSec"
                      @change="syncRegionsFromBook"
                      @click.stop
                      class="w-16 px-2 py-1 rounded border border-slate-200 text-center"
                    />
                    <span class="text-slate-400">~</span>
                    <input
                      type="number"
                      step="0.1"
                      v-model.number="p.audioEndSec"
                      @change="syncRegionsFromBook"
                      @click.stop
                      class="w-16 px-2 py-1 rounded border border-slate-200 text-center"
                    />
                    <span class="text-slate-400">秒</span>
                  </div>
                  <button
                    @click.stop="playPageInterval(p)"
                    class="px-2.5 py-1 rounded-lg bg-indigo-50 hover:bg-indigo-100 text-indigo-700 font-semibold cursor-pointer"
                  >
                    试听区间
                  </button>
                </div>
                <p v-for="(w, wi) in p.warnings" :key="wi" class="text-[11px] text-amber-700">{{ w }}</p>
              </template>
              <p v-else class="text-xs text-slate-400 pt-2">已忽略，不参与点读与评测</p>
            </div>
          </div>
        </div>
      </template>
    </main>
  </div>
</template>
