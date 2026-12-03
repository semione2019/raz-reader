<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from "vue";
import { useRoute, useRouter } from "vue-router";
import {
  ArrowLeft,
  ChevronLeft,
  ChevronRight,
  Lock,
  Mic,
  Play,
  RotateCcw,
  Square,
  Star,
  UserCheck,
  Volume2,
  X,
} from "lucide-vue-next";
import { api, mediaUrl, type AssessmentResponse, type BookData, type SentenceItem, type WordEvalResult } from "../api/client";
import { useWavRecorder } from "../composables/useWavRecorder";
import { useAppStore } from "../stores/app";

const route = useRoute();
const router = useRouter();
const store = useAppStore();
const recorder = useWavRecorder();

const book = ref<BookData | null>(null);
const loading = ref(true);
const errorMsg = ref("");

const readablePages = computed(() =>
  (book.value?.pages || []).filter((p) => p.pageType === "cover" || p.pageType === "content")
);
const pageIdx = ref(0);
const currentPage = computed(() => readablePages.value[pageIdx.value] || null);

// Page & Sentence audio clip player
const pageAudioEl = ref<HTMLAudioElement | null>(null);
const isPlayingPage = ref(false);
const playingSentenceId = ref<string | null>(null);
const playbackRate = ref<0.75 | 1.0>(1.0);
const autoPlayOnTurn = ref(false);

// Dictionary popover
const wordCard = ref<{
  word: string;
  phonetic: string;
  pos: string;
  zhBasic: string;
  zhContext: string;
  audioUrl: string;
} | null>(null);
const wordAudioEl = ref<HTMLAudioElement | null>(null);

// Inline per-sentence Shadowing & Assessment state
const recordingSentenceId = ref<string | null>(null);
const evaluatingSentenceId = ref<string | null>(null);
const evalErrors = ref<Record<string, string>>({});
const localRecordingUrls = ref<Record<string, string>>({});
const reportsBySentence = ref<Record<string, AssessmentResponse>>({});
const aiTipsBySentence = ref<Record<string, { loading: boolean; text: string; audioLoading: boolean; audioUrl: string }>>({});
const selectedWeakWords = ref<Record<string, WordEvalResult | null>>({});
const playingTipSentenceId = ref<string | null>(null);
let tipAudioEl: HTMLAudioElement | null = null;
const tipSources: Record<string, EventSource> = {};

function stopTipAudio() {
  if (tipAudioEl) {
    tipAudioEl.pause();
    tipAudioEl.currentTime = 0;
  }
  if ("speechSynthesis" in window) {
    window.speechSynthesis.cancel();
  }
  playingTipSentenceId.value = null;
}

function unlockTipAudioElement() {
  if (!tipAudioEl) {
    tipAudioEl = new Audio();
    tipAudioEl.addEventListener("ended", () => {
      playingTipSentenceId.value = null;
    });
    tipAudioEl.addEventListener("pause", () => {
      playingTipSentenceId.value = null;
    });
  }
  // Tiny 1-sample silent WAV inside user tap gesture to unlock autoplay on iOS/mobile Safari
  tipAudioEl.src = "data:audio/wav;base64,UklGRigAAABXQVZFZm10IBIAAAABAAEARKwAAIhYAQACABAAAABkYXRhAgAAAAEA";
  tipAudioEl.play().catch(() => {});
}

function playTipVoice(sentenceId: string) {
  const tipState = aiTipsBySentence.value[sentenceId];
  if (!tipState) return;
  if (playingTipSentenceId.value === sentenceId) {
    stopTipAudio();
    return;
  }
  stopPageAudio();
  stopTipAudio();

  if (tipState.audioUrl) {
    if (!tipAudioEl) {
      tipAudioEl = new Audio();
      tipAudioEl.addEventListener("ended", () => (playingTipSentenceId.value = null));
      tipAudioEl.addEventListener("pause", () => (playingTipSentenceId.value = null));
    }
    tipAudioEl.src = mediaUrl(tipState.audioUrl);
    playingTipSentenceId.value = sentenceId;
    tipAudioEl.play().catch(() => {
      playingTipSentenceId.value = null;
      speakChineseFallback(sentenceId, tipState.text);
    });
  } else if (tipState.text) {
    speakChineseFallback(sentenceId, tipState.text);
  }
}

function speakChineseFallback(sentenceId: string, text: string) {
  if (!text || !("speechSynthesis" in window)) return;
  window.speechSynthesis.cancel();
  const utter = new SpeechSynthesisUtterance(text);
  utter.lang = "zh-CN";
  utter.rate = 0.95;
  utter.onend = () => {
    if (playingTipSentenceId.value === sentenceId) playingTipSentenceId.value = null;
  };
  playingTipSentenceId.value = sentenceId;
  window.speechSynthesis.speak(utter);
}

function stopPageAudio() {
  if (pageAudioEl.value) {
    pageAudioEl.value.pause();
    pageAudioEl.value.currentTime = 0;
  }
  isPlayingPage.value = false;
  playingSentenceId.value = null;
}

function playClipUrl(clipRel: string, sentenceId: string | null = null) {
  if (!book.value || !clipRel) return;
  const ver = encodeURIComponent(book.value.review.confirmedAt || "");
  const clipUrl = mediaUrl(`/api/books/${book.value.id}/assets/${clipRel}?v=${ver}`);
  if (!pageAudioEl.value) {
    pageAudioEl.value = new Audio();
    pageAudioEl.value.addEventListener("ended", () => {
      isPlayingPage.value = false;
      playingSentenceId.value = null;
    });
    pageAudioEl.value.addEventListener("pause", () => {
      isPlayingPage.value = false;
      playingSentenceId.value = null;
    });
  }
  pageAudioEl.value.src = clipUrl;
  pageAudioEl.value.playbackRate = playbackRate.value;
  pageAudioEl.value.play().then(() => {
    isPlayingPage.value = sentenceId === null;
    playingSentenceId.value = sentenceId;
  }).catch(() => {
    isPlayingPage.value = false;
    playingSentenceId.value = null;
  });
}

function playCurrentPageAudio() {
  if (!currentPage.value?.clip) return;
  playClipUrl(currentPage.value.clip, null);
}

function playSentenceAudio(s: SentenceItem) {
  const clip = s.clip || currentPage.value?.clip;
  if (!clip) return;
  playClipUrl(clip, s.id);
}

function toggleSpeed() {
  playbackRate.value = playbackRate.value === 1.0 ? 0.75 : 1.0;
  if (pageAudioEl.value) {
    pageAudioEl.value.playbackRate = playbackRate.value;
  }
}

function preloadNextPage() {
  if (!book.value) return;
  const nextP = readablePages.value[pageIdx.value + 1];
  if (!nextP) return;
  const img = new Image();
  img.src = mediaUrl(`/api/books/${book.value.id}/assets/${nextP.image.full}`);
  if (nextP.clip) {
    const ver = encodeURIComponent(book.value.review.confirmedAt || "");
    fetch(mediaUrl(`/api/books/${book.value.id}/assets/${nextP.clip}?v=${ver}`), { credentials: "include" }).catch(() => {});
  }
}

let touchStartX = 0;
let touchStartY = 0;
function onTouchStart(e: TouchEvent) {
  if (e.touches.length !== 1) return;
  touchStartX = e.touches[0].clientX;
  touchStartY = e.touches[0].clientY;
}
function onTouchEnd(e: TouchEvent) {
  if (e.changedTouches.length !== 1) return;
  const dx = e.changedTouches[0].clientX - touchStartX;
  const dy = e.changedTouches[0].clientY - touchStartY;
  if (Math.abs(dx) > 65 && Math.abs(dx) > Math.abs(dy) * 1.5) {
    if (dx < 0) {
      goPage(1);
    } else {
      goPage(-1);
    }
  }
}

function goPage(delta: number) {
  const next = pageIdx.value + delta;
  if (next < 0 || next >= readablePages.value.length) return;
  stopPageAudio();
  stopTipAudio();
  wordCard.value = null;
  pageIdx.value = next;
  preloadNextPage();
  if (autoPlayOnTurn.value) {
    playCurrentPageAudio();
  }
}

function speakFallback(text: string) {
  if ("speechSynthesis" in window) {
    window.speechSynthesis.cancel();
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = "en-US";
    utter.rate = 0.9;
    window.speechSynthesis.speak(utter);
  }
}

function playWordAudio(url: string, fallbackText: string) {
  if (url) {
    if (!wordAudioEl.value) wordAudioEl.value = new Audio();
    wordAudioEl.value.src = mediaUrl(url);
    wordAudioEl.value.play().catch(() => speakFallback(fallbackText));
  } else {
    speakFallback(fallbackText);
  }
}

async function onTapWord(word: string, sentenceId: string) {
  const overrideKey = book.value?.wordAudioOverrides?.[word.toLowerCase()] || "";
  try {
    const card = await api.lookupWord(word, sentenceId, overrideKey);
    wordCard.value = card;
    playWordAudio(card.audioUrl, word);
  } catch {
    speakFallback(word);
  }
}

async function toggleRecording(s: SentenceItem) {
  if (book.value?.review.status !== "confirmed") return;

  // If another sentence is currently recording, ignore until stopped
  if (recorder.isRecording.value && recordingSentenceId.value !== s.id) {
    return;
  }

  if (!recorder.isRecording.value) {
    stopPageAudio();
    stopTipAudio();
    recordingSentenceId.value = s.id;
    evalErrors.value[s.id] = "";
    selectedWeakWords.value[s.id] = null;
    const ok = await recorder.start();
    if (!ok) {
      recordingSentenceId.value = null;
    }
    return;
  }

  // Stop recording & unlock tip audio element inside tap gesture
  unlockTipAudioElement();
  recordingSentenceId.value = null;
  const wavBlob = await recorder.stop();
  if (!wavBlob) return;

  if (localRecordingUrls.value[s.id]) {
    URL.revokeObjectURL(localRecordingUrls.value[s.id]);
  }
  localRecordingUrls.value[s.id] = URL.createObjectURL(wavBlob);

  await submitRecording(s, wavBlob);
}

async function submitRecording(s: SentenceItem, wavBlob: Blob) {
  if (!book.value) return;
  evaluatingSentenceId.value = s.id;
  evalErrors.value[s.id] = "";
  try {
    const fd = new FormData();
    fd.append("audio", wavBlob, "recording.wav");
    fd.append("bookId", book.value.id);
    fd.append("sentenceId", s.id);
    fd.append("ageGroup", store.ageGroup);

    const res = await api.submitAssessment(fd);
    reportsBySentence.value[s.id] = res;
    aiTipsBySentence.value[s.id] = { loading: true, text: "", audioLoading: false, audioUrl: "" };
    subscribeTipStream(s.id, res.attemptId);
  } catch (e: any) {
    evalErrors.value[s.id] = e.message || "评测失败，请重试";
  } finally {
    evaluatingSentenceId.value = null;
  }
}

function subscribeTipStream(sentenceId: string, attemptId: string) {
  tipSources[sentenceId]?.close();
  const es = new EventSource(mediaUrl(`/api/assessments/${attemptId}/tip-stream`), { withCredentials: true });
  tipSources[sentenceId] = es;

  es.addEventListener("tip", (ev: MessageEvent) => {
    try {
      const data = JSON.parse(ev.data);
      const cur = aiTipsBySentence.value[sentenceId] || { loading: false, text: "", audioLoading: false, audioUrl: "" };
      cur.loading = false;
      cur.text = data.tip || "";
      cur.audioLoading = Boolean(data.hasTts);
      aiTipsBySentence.value[sentenceId] = { ...cur };
      // If Bailian TTS is not configured, speak immediately via browser speechSynthesis
      if (!data.hasTts && cur.text) {
        speakChineseFallback(sentenceId, cur.text);
      }
    } catch {
      // ignore
    }
  });

  es.addEventListener("tip_audio", (ev: MessageEvent) => {
    try {
      const data = JSON.parse(ev.data);
      const cur = aiTipsBySentence.value[sentenceId];
      if (cur) {
        cur.audioLoading = false;
        cur.audioUrl = data.tipAudioUrl || "";
        aiTipsBySentence.value[sentenceId] = { ...cur };
        if (cur.audioUrl || cur.text) {
          playTipVoice(sentenceId);
        }
      }
    } catch {
      // ignore
    } finally {
      es.close();
      delete tipSources[sentenceId];
    }
  });

  es.onerror = () => {
    const cur = aiTipsBySentence.value[sentenceId];
    if (cur) {
      cur.loading = false;
      cur.audioLoading = false;
      aiTipsBySentence.value[sentenceId] = { ...cur };
    }
    es.close();
    delete tipSources[sentenceId];
  };
}

function playMyRecording(sentenceId: string) {
  const rawUrl = reportsBySentence.value[sentenceId]?.recordingUrl || localRecordingUrls.value[sentenceId];
  if (!rawUrl) return;
  const url = rawUrl.startsWith("blob:") || rawUrl.startsWith("data:") ? rawUrl : mediaUrl(rawUrl);
  stopPageAudio();
  stopTipAudio();
  const a = new Audio(url);
  a.play().catch(() => {});
}

function tierClass(tier: WordEvalResult["tier"]) {
  switch (tier) {
    case "green":
      return "bg-emerald-100 text-emerald-800 border-emerald-300";
    case "orange":
      return "bg-amber-100 text-amber-800 border-amber-300";
    case "red":
      return "bg-rose-100 text-rose-800 border-rose-300";
    case "missing":
      return "bg-slate-100 text-slate-400 line-through border-slate-200";
    case "inserted":
      return "bg-sky-50 text-sky-700 underline decoration-sky-500 border-sky-200";
    default:
      return "bg-slate-50 text-slate-400 border-slate-200";
  }
}

onMounted(async () => {
  const id = route.params.bookId as string;
  try {
    const res = await api.getBook(id);
    book.value = res.book;
    // Always start on page 0 (cover page if present)
    pageIdx.value = 0;
    preloadNextPage();
  } catch (e: any) {
    errorMsg.value = e.message;
  } finally {
    loading.value = false;
  }
});

onBeforeUnmount(() => {
  stopPageAudio();
  stopTipAudio();
  Object.values(tipSources).forEach((es) => es.close());
  Object.values(localRecordingUrls.value).forEach((u) => URL.revokeObjectURL(u));
});
</script>

<template>
  <div class="min-h-screen bg-amber-50/40 pb-28 safe-bottom">
    <!-- Top Nav -->
    <header class="sticky top-0 z-20 bg-white/90 backdrop-blur border-b border-amber-100 px-3 sm:px-4 py-2.5 safe-top">
      <div class="max-w-6xl mx-auto flex items-center justify-between gap-2">
        <button @click="router.push('/')" class="flex items-center gap-1 text-sm font-semibold text-slate-600 hover:text-slate-900 cursor-pointer">
          <ArrowLeft class="w-4 h-4" />
          <span>书架</span>
        </button>

        <div v-if="book" class="text-center truncate">
          <span class="font-bold text-slate-800 text-sm sm:text-base">{{ book.title }}</span>
          <span class="ml-2 text-xs px-2 py-0.5 rounded-full bg-amber-100 text-amber-800 font-bold">
            {{ pageIdx + 1 }} / {{ readablePages.length }}
          </span>
        </div>

        <div class="flex items-center gap-2">
          <button
            @click="toggleSpeed"
            class="text-xs px-2.5 py-1.5 rounded-xl border border-slate-200 bg-white font-bold text-slate-700 cursor-pointer"
          >
            {{ playbackRate }}x
          </button>
          <button
            @click="store.setViewMode(store.viewMode === 'kid' ? 'parent' : 'kid')"
            class="text-xs px-2.5 py-1.5 rounded-xl border font-semibold flex items-center gap-1 cursor-pointer"
            :class="store.viewMode === 'parent' ? 'bg-indigo-50 border-indigo-200 text-indigo-700' : 'bg-amber-50 border-amber-200 text-amber-800'"
          >
            <UserCheck class="w-3.5 h-3.5" />
            <span>{{ store.viewMode === "parent" ? "家长" : "孩子" }}</span>
          </button>
        </div>
      </div>
    </header>

    <main class="max-w-6xl mx-auto px-3 sm:px-4 pt-4 sm:pt-5 space-y-5">
      <div v-if="loading" class="py-20 text-center text-slate-400">正在打开绘本...</div>
      <div v-else-if="errorMsg" class="p-4 rounded-2xl bg-rose-50 text-rose-700">{{ errorMsg }}</div>

      <template v-else-if="book && currentPage">
        <!-- Review Gate Banner -->
        <div
          v-if="book.review.status !== 'confirmed'"
          class="bg-amber-100/80 border border-amber-300 rounded-2xl px-4 py-3 flex items-center justify-between gap-3 text-xs text-amber-900"
        >
          <div class="flex items-center gap-2">
            <Lock class="w-4 h-4 shrink-0" />
            <span>该绘本尚未通过家长校对门禁，目前仅可看图，暂不可语音跟读评测。</span>
          </div>
          <button
            v-if="store.serverMode === 'full'"
            @click="router.push(`/import/${book.id}`)"
            class="px-3 py-1.5 rounded-lg bg-amber-600 text-white font-semibold shrink-0 cursor-pointer"
          >
            去校对确认
          </button>
        </div>

        <!-- Adaptive Layout: Portrait Stacked (Phone) / Landscape 2-Column (Tablet & Desktop) -->
        <div class="lg:grid lg:grid-cols-12 lg:gap-6 lg:items-start space-y-4 lg:space-y-0">
          <!-- Left Pane: Illustration Card + Turn Controls -->
          <div class="lg:col-span-6 lg:sticky lg:top-16 space-y-3">
            <div class="relative flex items-center justify-center gap-2 sm:gap-3">
              <button
                @click="goPage(-1)"
                :disabled="pageIdx === 0"
                class="hidden sm:flex shrink-0 w-10 h-10 rounded-full bg-white shadow border border-amber-100 items-center justify-center text-slate-600 hover:text-amber-600 disabled:opacity-30 cursor-pointer"
              >
                <ChevronLeft class="w-5 h-5" />
              </button>

              <div
                @click="playCurrentPageAudio"
                @touchstart.passive="onTouchStart"
                @touchend.passive="onTouchEnd"
                class="relative bg-white rounded-3xl p-2 sm:p-2.5 shadow-md border border-amber-100 cursor-pointer select-none transition w-full"
                :class="{ 'playing-glow ring-2 ring-amber-400': isPlayingPage }"
              >
                <img
                  :src="mediaUrl(`/api/books/${book.id}/assets/${currentPage.image.full}`)"
                  :alt="book.title"
                  class="w-full max-h-[60vh] lg:max-h-[75vh] object-contain rounded-2xl mx-auto"
                />
                <div
                  v-if="currentPage.clip"
                  class="absolute bottom-4 right-4 px-4 sm:px-5 py-2 sm:py-2.5 rounded-full text-sm sm:text-base font-bold flex items-center gap-2 shadow-lg transition"
                  :class="isPlayingPage ? 'bg-amber-500 text-white' : 'bg-white/95 text-amber-700 border border-amber-200'"
                >
                  <Volume2 class="w-5 h-5 sm:w-6 sm:h-6" />
                  <span>{{ isPlayingPage ? "正在朗读..." : currentPage.pageType === "cover" ? "点封面听原音" : "点图听整页" }}</span>
                </div>
              </div>

              <button
                @click="goPage(1)"
                :disabled="pageIdx >= readablePages.length - 1"
                class="hidden sm:flex shrink-0 w-10 h-10 rounded-full bg-white shadow border border-amber-100 items-center justify-center text-slate-600 hover:text-amber-600 disabled:opacity-30 cursor-pointer"
              >
                <ChevronRight class="w-5 h-5" />
              </button>
            </div>

            <!-- Mobile Page Turn + Auto Play -->
            <div class="flex items-center justify-between text-xs text-slate-500 px-1">
              <button @click="goPage(-1)" :disabled="pageIdx === 0" class="sm:hidden px-3 py-1.5 rounded-xl bg-white border border-slate-200 disabled:opacity-40">
                上一页
              </button>
              <label class="flex items-center gap-1.5 cursor-pointer mx-auto sm:mx-0">
                <input type="checkbox" v-model="autoPlayOnTurn" class="rounded text-amber-500" />
                <span>翻页自动朗读</span>
              </label>
              <button @click="goPage(1)" :disabled="pageIdx >= readablePages.length - 1" class="sm:hidden px-3 py-1.5 rounded-xl bg-white border border-slate-200 disabled:opacity-40">
                下一页
              </button>
            </div>
          </div>

          <!-- Right Pane: Word Dictionary + Cover / Sentences + Shadowing -->
          <div class="lg:col-span-6 space-y-4">
            <!-- Word Dictionary Popover -->
            <div
              v-if="wordCard"
              class="bg-white rounded-2xl border-2 border-amber-300 shadow-lg p-4 flex items-start justify-between gap-4"
            >
              <div class="space-y-1">
                <div class="flex items-center gap-2.5 flex-wrap">
                  <span class="text-xl font-extrabold text-slate-900">{{ wordCard.word }}</span>
                  <span
                    v-if="wordCard.phonetic"
                    class="text-base px-2.5 py-0.5 rounded-lg bg-amber-50 border border-amber-200 text-amber-800 font-mono"
                  >
                    /{{ wordCard.phonetic.replace(/^\/|\/$/g, "") }}/
                  </span>
                  <span v-if="wordCard.pos" class="text-xs px-2 py-0.5 rounded bg-amber-100 text-amber-800 font-semibold">{{ wordCard.pos }}</span>
                  <button
                    @click="playWordAudio(wordCard.audioUrl, wordCard.word)"
                    class="p-1.5 rounded-full bg-amber-500 text-white hover:bg-amber-600 cursor-pointer"
                  >
                    <Volume2 class="w-4 h-4" />
                  </button>
                </div>
                <p v-if="wordCard.zhContext" class="text-sm font-semibold text-emerald-700">本句意思：{{ wordCard.zhContext }}</p>
                <p class="text-sm text-slate-600">{{ wordCard.zhBasic }}</p>
              </div>
              <button @click="wordCard = null" class="p-1 text-slate-400 hover:text-slate-700 cursor-pointer">
                <X class="w-5 h-5" />
              </button>
            </div>

            <!-- Cover Page Card -->
            <div
              v-if="currentPage.pageType === 'cover'"
              class="bg-white rounded-2xl border border-amber-100 p-5 shadow-sm flex flex-wrap items-center justify-between gap-4"
            >
              <div>
                <span class="text-xs font-bold px-2.5 py-0.5 rounded-full bg-amber-100 text-amber-800">Level {{ book.level }} · 封面</span>
                <h2 class="text-xl font-extrabold text-slate-800 mt-1.5">{{ book.title }}</h2>
                <p class="text-xs text-slate-500 mt-1">点击封面图片可播放书名原音，点击按钮开始正文听读</p>
              </div>
              <div class="flex items-center gap-2">
                <button
                  v-if="currentPage.clip"
                  @click="playCurrentPageAudio"
                  class="px-4 py-2.5 rounded-xl bg-amber-100 hover:bg-amber-200 text-amber-900 text-sm font-bold flex items-center gap-1.5 cursor-pointer"
                >
                  <Volume2 class="w-4 h-4" />
                  <span>听封面原音</span>
                </button>
                <button
                  v-if="readablePages.length > 1"
                  @click="goPage(1)"
                  class="px-5 py-2.5 rounded-xl bg-amber-500 hover:bg-amber-600 text-white text-sm font-bold shadow cursor-pointer"
                >
                  开始读正文 →
                </button>
              </div>
            </div>

            <!-- Sentences, Inline Shadowing & Evaluation Report -->
            <div v-if="currentPage.sentences.length > 0" class="space-y-4">
          <div
            v-for="s in currentPage.sentences"
            :key="s.id"
            class="bg-white rounded-2xl border p-4 shadow-sm transition space-y-3"
            :class="recordingSentenceId === s.id || reportsBySentence[s.id] ? 'border-amber-400 ring-2 ring-amber-100' : 'border-amber-100'"
          >
            <div class="flex flex-wrap items-baseline gap-x-1.5 gap-y-2 leading-relaxed">
              <template v-for="(tok, ti) in s.tokens" :key="ti">
                <span class="inline-flex items-baseline">
                  <span v-if="tok.leadPunctuation" class="text-xl text-slate-500">{{ tok.leadPunctuation }}</span>
                  <button
                    @click="onTapWord(tok.word, s.id)"
                    class="text-xl sm:text-2xl font-semibold px-1.5 py-0.5 rounded-lg hover:bg-amber-100 active:bg-amber-200 text-slate-800 transition cursor-pointer"
                  >
                    {{ tok.word }}
                  </button>
                  <span v-if="tok.punctuation" class="text-xl text-slate-600">{{ tok.punctuation }}</span>
                </span>
              </template>
            </div>

            <!-- Inline Action Bar right at the sentence -->
            <div class="pt-3 border-t border-slate-100 flex flex-wrap items-center justify-between gap-3">
              <span class="text-xs text-slate-400">点击任意单词可发音并看中文释义</span>
              <div class="flex flex-wrap items-center gap-3">
                <button
                  @click="playSentenceAudio(s)"
                  class="flex items-center gap-2 px-4.5 py-2.5 rounded-2xl text-base font-bold transition cursor-pointer"
                  :class="playingSentenceId === s.id ? 'bg-indigo-600 text-white' : 'bg-indigo-50 text-indigo-700 hover:bg-indigo-100'"
                >
                  <Volume2 class="w-5 h-5" />
                  <span>{{ playingSentenceId === s.id ? "播放中..." : "听这句原音" }}</span>
                </button>

                <button
                  @click="toggleRecording(s)"
                  :disabled="book.review.status !== 'confirmed' || evaluatingSentenceId === s.id || (recorder.isRecording.value && recordingSentenceId !== s.id)"
                  class="flex items-center gap-2 px-5 py-2.5 rounded-2xl text-base font-bold text-white shadow-sm transition cursor-pointer disabled:opacity-40"
                  :class="recordingSentenceId === s.id ? 'bg-rose-500 hover:bg-rose-600 animate-pulse' : 'bg-amber-500 hover:bg-amber-600'"
                >
                  <Square v-if="recordingSentenceId === s.id" class="w-5 h-5 fill-white" />
                  <Mic v-else class="w-5 h-5" />
                  <span>
                    {{
                      recordingSentenceId === s.id
                        ? `结束评测 (${recorder.durationSec.value}s)`
                        : evaluatingSentenceId === s.id
                        ? "评测中..."
                        : "开始跟读"
                    }}
                  </span>
                </button>

                <button
                  v-if="localRecordingUrls[s.id] || reportsBySentence[s.id]?.recordingUrl"
                  @click="playMyRecording(s.id)"
                  class="flex items-center gap-2 px-4.5 py-2.5 rounded-2xl bg-slate-100 hover:bg-slate-200 text-slate-700 text-base font-semibold cursor-pointer"
                >
                  <Play class="w-5 h-5" />
                  <span>回放录音</span>
                </button>
              </div>
            </div>

            <!-- Live Mic Waveform inline -->
            <div v-if="recordingSentenceId === s.id" class="h-10 rounded-xl bg-rose-50 border border-rose-200 px-4 flex items-center gap-3">
              <span class="text-xs font-bold text-rose-600">正在听你读这一句...</span>
              <div class="flex-1 h-3 bg-rose-100 rounded-full overflow-hidden">
                <div class="h-full bg-rose-500 transition-all duration-75" :style="{ width: `${Math.max(8, recorder.level.value * 100)}%` }" />
              </div>
            </div>

            <p v-if="recorder.errorMsg.value && recordingSentenceId === null && evaluatingSentenceId === null" class="text-xs text-rose-600 bg-rose-50 p-3 rounded-xl">
              {{ recorder.errorMsg.value }}
            </p>
            <p v-if="evalErrors[s.id]" class="text-xs text-rose-600 bg-rose-50 p-3 rounded-xl">{{ evalErrors[s.id] }}</p>

            <!-- Inline Evaluation Report for this sentence -->
            <div v-if="reportsBySentence[s.id]" class="space-y-3.5 pt-3 border-t border-amber-100">
              <div class="flex flex-wrap items-center justify-between gap-3">
                <div class="flex items-center gap-1.5">
                  <Star
                    v-for="n in 5"
                    :key="n"
                    class="w-6 h-6"
                    :class="n <= Math.round(reportsBySentence[s.id].overall.stars) ? 'fill-amber-400 text-amber-400' : 'text-slate-200'"
                  />
                  <span class="ml-1.5 text-base font-extrabold text-amber-600">{{ reportsBySentence[s.id].overall.stars.toFixed(1) }} 星</span>
                </div>

                <div v-if="store.viewMode === 'parent'" class="flex items-center gap-3 text-xs font-semibold text-slate-600">
                  <span>总分: <b class="text-slate-900">{{ reportsBySentence[s.id].overall.score }}</b></span>
                  <span>准确度: {{ reportsBySentence[s.id].overall.accuracy }}</span>
                  <span v-if="reportsBySentence[s.id].overall.fluency !== null">流利度: {{ reportsBySentence[s.id].overall.fluency }}</span>
                  <span>完整度: {{ reportsBySentence[s.id].overall.integrity }}</span>
                  <span class="px-2 py-0.5 rounded bg-slate-100 text-[10px]">{{ reportsBySentence[s.id].provider }}</span>
                </div>
              </div>

              <!-- 5-state colored words -->
              <div>
                <div class="flex flex-wrap gap-2">
                  <button
                    v-for="(w, wi) in reportsBySentence[s.id].words"
                    :key="wi"
                    @click="selectedWeakWords[s.id] = w"
                    class="px-3 py-1.5 rounded-xl border text-base font-bold transition cursor-pointer"
                    :class="tierClass(w.tier)"
                  >
                    {{ w.word }}
                    <span v-if="store.viewMode === 'parent' && w.status !== 'unscored'" class="text-[10px] opacity-75 ml-1">{{ w.score }}</span>
                  </button>
                </div>
                <div class="flex flex-wrap gap-3 mt-2 text-[11px] text-slate-400">
                  <span>🟢 读得棒</span>
                  <span>🟠 小瑕疵</span>
                  <span>🔴 需纠正</span>
                  <span>⚪ 漏读</span>
                  <span>🔵 多读</span>
                </div>
              </div>

              <!-- Weak Word Phoneme Detail & Contrast -->
              <div v-if="selectedWeakWords[s.id]" class="p-3.5 rounded-2xl bg-slate-50 border border-slate-200 space-y-2 text-xs">
                <div class="flex items-center justify-between flex-wrap gap-2">
                  <span class="font-bold text-sm text-slate-800">单词精练：「{{ selectedWeakWords[s.id]!.word }}」</span>
                  <div class="flex gap-2">
                    <button
                      @click="onTapWord(selectedWeakWords[s.id]!.word, s.id)"
                      class="px-2.5 py-1 rounded-lg bg-amber-500 text-white font-semibold cursor-pointer"
                    >
                      听标准发音
                    </button>
                    <button
                      @click="playMyRecording(s.id)"
                      class="px-2.5 py-1 rounded-lg bg-indigo-600 text-white font-semibold cursor-pointer"
                    >
                      听我的录音
                    </button>
                  </div>
                </div>
                <div v-if="selectedWeakWords[s.id]!.phones.length > 0" class="flex flex-wrap gap-1.5">
                  <span
                    v-for="(ph, pi) in selectedWeakWords[s.id]!.phones"
                    :key="pi"
                    class="px-2 py-0.5 rounded bg-white border border-slate-200 font-mono"
                    :class="ph.score < 65 ? 'text-rose-600 border-rose-300 font-bold' : 'text-slate-600'"
                  >
                    /{{ ph.phone }}/ {{ ph.score }}
                  </span>
                </div>
              </div>

              <!-- Async AI Coach Voice & Text Tip -->
              <div class="p-3.5 rounded-2xl bg-amber-50 border border-amber-200 text-sm text-amber-950 flex flex-wrap items-center justify-between gap-3">
                <div class="flex-1 min-w-[200px]">
                  <span class="font-bold text-amber-800">AI 发音指导：</span>
                  <span v-if="aiTipsBySentence[s.id]?.loading" class="text-slate-500">正在分析发音问题...</span>
                  <span v-else>{{ aiTipsBySentence[s.id]?.text || "暂无点评，请对照上方单词标色听原音跟读。" }}</span>
                  <span v-if="aiTipsBySentence[s.id]?.audioLoading" class="ml-2 text-xs text-amber-700">（正在生成语音指导...）</span>
                </div>
                <div class="flex items-center gap-2 shrink-0">
                  <button
                    v-if="!aiTipsBySentence[s.id]?.loading && aiTipsBySentence[s.id]?.text"
                    @click="playTipVoice(s.id)"
                    class="px-3 py-1.5 rounded-xl text-xs font-bold flex items-center gap-1 cursor-pointer transition"
                    :class="playingTipSentenceId === s.id ? 'bg-amber-600 text-white' : 'bg-white border border-amber-300 text-amber-800 hover:bg-amber-100'"
                  >
                    <Square v-if="playingTipSentenceId === s.id" class="w-3 h-3 fill-white" />
                    <Volume2 v-else class="w-3.5 h-3.5" />
                    <span>{{ playingTipSentenceId === s.id ? "停止播报" : "播报点评" }}</span>
                  </button>
                  <button
                    @click="toggleRecording(s)"
                    class="px-3 py-1.5 rounded-xl bg-white border border-amber-300 text-amber-800 text-xs font-bold flex items-center gap-1 hover:bg-amber-100 cursor-pointer"
                  >
                    <RotateCcw class="w-3.5 h-3.5" />
                    <span>再读一次</span>
                  </button>
                </div>
              </div>
            </div>
          </div>
        </div>
          </div>
        </div>
      </template>
    </main>
  </div>
</template>
