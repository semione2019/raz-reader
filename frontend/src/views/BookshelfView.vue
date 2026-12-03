<script setup lang="ts">
import { computed, onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { BarChart3, BookPlus, CheckCircle2, Clock, LogOut, Search, Star, Trash2, Upload, UserCheck, X } from "lucide-vue-next";
import { api, mediaUrl, type BookIndexItem } from "../api/client";
import { useAppStore } from "../stores/app";

const router = useRouter();
const store = useAppStore();
const books = ref<BookIndexItem[]>([]);
const loading = ref(true);
const selectedLevel = ref("ALL");
const searchQuery = ref("");
const errorMsg = ref("");
const syncMsg = ref("");
const syncingBookId = ref<string | null>(null);

function decodeTitle(raw: string): string {
  return raw.replace(/&#39;/g, "'").replace(/&amp;/g, "&").replace(/&quot;/g, '"');
}

function fuzzyMatch(title: string, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  const target = decodeTitle(title).toLowerCase();
  const terms = q.split(/\s+/).filter(Boolean);
  return terms.every((term) => {
    if (target.includes(term)) return true;
    // Ordered character subsequence fuzzy match
    let ti = 0;
    for (let qi = 0; qi < term.length; qi++) {
      ti = target.indexOf(term[qi], ti);
      if (ti === -1) return false;
      ti++;
    }
    return true;
  });
}

const levels = computed(() => {
  const set = new Set(books.value.map((b) => b.level));
  return ["ALL", ...Array.from(set).sort()];
});

const filteredBooks = computed(() => {
  return books.value.filter((b) => {
    if (selectedLevel.value !== "ALL" && b.level !== selectedLevel.value) return false;
    return fuzzyMatch(b.title, searchQuery.value);
  });
});

async function load() {
  loading.value = true;
  errorMsg.value = "";
  try {
    const res = await api.listBooks();
    books.value = res.books;
  } catch (e: any) {
    errorMsg.value = e.message;
  } finally {
    loading.value = false;
  }
}

async function removeBook(book: BookIndexItem) {
  if (!confirm(`确定删除绘本《${decodeTitle(book.title)}》吗？`)) return;
  await api.deleteBook(book.id);
  await load();
}

async function syncBook(book: BookIndexItem) {
  syncingBookId.value = book.id;
  syncMsg.value = "";
  errorMsg.value = "";
  try {
    const res = await api.pushBookToRemote(book.id);
    syncMsg.value = `《${decodeTitle(res.title)}》已同步到极空间/远端服务器（词典释义 ${res.glossSynced} 条，单词语音 ${res.wordAudioSynced} 个）`;
  } catch (e: any) {
    errorMsg.value = e.message || "同步失败";
  } finally {
    syncingBookId.value = null;
  }
}

async function doLogout() {
  await api.logout();
  store.authenticated = false;
  router.replace("/login");
}

onMounted(load);
</script>

<template>
  <div class="min-h-screen bg-amber-50/40 pb-12 safe-bottom">
    <header class="sticky top-0 z-20 bg-white/90 backdrop-blur border-b border-amber-100 safe-top">
      <div class="max-w-6xl mx-auto px-4 py-3 flex flex-wrap items-center justify-between gap-3">
        <div class="flex items-center gap-3">
          <div class="w-10 h-10 rounded-xl bg-amber-500 text-white font-bold flex items-center justify-center shadow-sm">
            RAZ
          </div>
          <div>
            <h1 class="text-lg font-bold text-slate-800 leading-tight">RAZ 绘本听读乐园</h1>
            <p class="text-xs text-slate-500">点图听原音 · 点词查释义 · 跟读 AI 纠错</p>
          </div>
        </div>

        <div class="flex flex-wrap items-center gap-2">
          <select
            :value="store.ageGroup"
            @change="store.setAgeGroup(($event.target as HTMLSelectElement).value as any)"
            class="text-xs px-2.5 py-2 rounded-xl border border-slate-200 bg-white text-slate-700 font-medium"
            title="孩子年龄档位（决定评分宽容度）"
          >
            <option value="3-5">3~5 岁（宽松鼓励）</option>
            <option value="6-8">6~8 岁（标准少儿）</option>
            <option value="9+">9 岁+（进阶标准）</option>
          </select>

          <button
            @click="store.setViewMode(store.viewMode === 'kid' ? 'parent' : 'kid')"
            class="flex items-center gap-1.5 text-xs px-3 py-2 rounded-xl border font-medium cursor-pointer transition"
            :class="store.viewMode === 'parent' ? 'bg-indigo-50 border-indigo-200 text-indigo-700' : 'bg-amber-50 border-amber-200 text-amber-800'"
          >
            <UserCheck class="w-3.5 h-3.5" />
            <span>{{ store.viewMode === "parent" ? "家长视图" : "孩子视图" }}</span>
          </button>

          <button
            @click="router.push('/parent')"
            class="flex items-center gap-1.5 text-xs px-3 py-2 rounded-xl border border-slate-200 bg-white hover:bg-slate-50 text-slate-700 font-medium cursor-pointer"
          >
            <BarChart3 class="w-3.5 h-3.5" />
            <span>成长与额度</span>
          </button>

          <button
            v-if="store.serverMode === 'full'"
            @click="router.push('/import')"
            class="flex items-center gap-1.5 text-xs px-3.5 py-2 rounded-xl bg-amber-500 hover:bg-amber-600 text-white font-semibold shadow-sm cursor-pointer"
          >
            <BookPlus class="w-4 h-4" />
            <span>导入 PDF+MP3</span>
          </button>

          <button
            @click="doLogout"
            class="p-2 rounded-xl text-slate-400 hover:text-slate-700 hover:bg-slate-100 cursor-pointer"
            title="退出登录"
          >
            <LogOut class="w-4 h-4" />
          </button>
        </div>
      </div>
    </header>

    <main class="max-w-6xl mx-auto px-4 pt-6">
      <!-- Level Filter + Fuzzy Search -->
      <div class="flex flex-wrap items-center justify-between gap-3 mb-5">
        <div class="flex items-center gap-2 overflow-x-auto pb-1">
          <button
            v-for="lv in levels"
            :key="lv"
            @click="selectedLevel = lv"
            class="px-4 py-1.5 rounded-full text-sm font-semibold whitespace-nowrap transition cursor-pointer"
            :class="selectedLevel === lv ? 'bg-amber-500 text-white shadow-sm' : 'bg-white text-slate-600 border border-slate-200 hover:border-amber-300'"
          >
            {{ lv === "ALL" ? "全部级别" : `Level ${lv}` }}
          </button>
        </div>

        <div class="relative w-full sm:w-64">
          <Search class="w-4 h-4 text-slate-400 absolute left-3 top-1/2 -translate-y-1/2" />
          <input
            v-model="searchQuery"
            type="text"
            placeholder="搜索绘本名称（模糊匹配）..."
            class="w-full pl-9 pr-8 py-2 rounded-full border border-slate-200 bg-white text-sm focus:border-amber-500 focus:ring-2 focus:ring-amber-200 outline-none"
          />
          <button
            v-if="searchQuery"
            @click="searchQuery = ''"
            class="absolute right-2.5 top-1/2 -translate-y-1/2 text-slate-400 hover:text-slate-600 cursor-pointer"
          >
            <X class="w-4 h-4" />
          </button>
        </div>
      </div>

      <div v-if="loading" class="py-20 text-center text-slate-400">正在整理书架...</div>
      <div v-else-if="errorMsg" class="p-4 bg-rose-50 text-rose-700 rounded-2xl mb-4">{{ errorMsg }}</div>
      <div v-if="syncMsg" class="p-3.5 bg-emerald-50 text-emerald-800 border border-emerald-200 rounded-2xl mb-4 text-sm">{{ syncMsg }}</div>

      <div v-if="!loading && books.length === 0" class="bg-white rounded-3xl border border-dashed border-amber-300 p-10 sm:p-12 text-center">
        <p class="text-lg font-semibold text-slate-700">书架还是空的</p>
        <p class="text-sm text-slate-500 mt-1 mb-5">
          {{ store.serverMode === "full" ? "直接扫描你本地文件夹里的 RAZ PDF + 整本 MP3，几秒钟就能做好一本点读绘本。" : "请在电脑端解析校对绘本后，点击同步到极空间 / 云端服务器即可显示。" }}
        </p>
        <button
          v-if="store.serverMode === 'full'"
          @click="router.push('/import')"
          class="inline-flex items-center gap-2 px-5 py-3 rounded-2xl bg-amber-500 hover:bg-amber-600 text-white font-semibold shadow cursor-pointer"
        >
          <BookPlus class="w-5 h-5" />
          <span>立即导入第一本 RAZ 绘本</span>
        </button>
      </div>

      <div v-else-if="!loading && filteredBooks.length === 0" class="bg-white rounded-3xl border border-amber-200 p-10 text-center">
        <p class="text-base font-semibold text-slate-700">没有找到符合条件的绘本</p>
        <button
          @click="searchQuery = ''; selectedLevel = 'ALL'"
          class="mt-3 px-4 py-2 rounded-xl bg-amber-500 text-white text-xs font-semibold cursor-pointer"
        >
          重置筛选与搜索
        </button>
      </div>

      <div v-else-if="!loading" class="grid grid-cols-2 sm:grid-cols-4 md:grid-cols-5 lg:grid-cols-7 gap-3">
        <div
          v-for="b in filteredBooks"
          :key="b.id"
          class="group bg-white rounded-xl border border-amber-100 shadow-sm hover:shadow-md transition overflow-hidden flex flex-col"
        >
          <div
            @click="router.push(`/read/${b.id}`)"
            class="relative aspect-[3/4] bg-amber-50 cursor-pointer overflow-hidden"
          >
            <img
              v-if="b.coverThumbUrl"
              :src="mediaUrl(b.coverThumbUrl)"
              :alt="decodeTitle(b.title)"
              class="w-full h-full object-cover group-hover:scale-[1.03] transition duration-300"
            />
            <span class="absolute top-1.5 left-1.5 px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-slate-900/75 text-white">
              {{ b.level }}
            </span>
            <span
              class="absolute top-1.5 right-1.5 px-1.5 py-0.5 rounded-full text-[10px] font-semibold flex items-center gap-0.5"
              :class="b.review_status === 'confirmed' ? 'bg-emerald-500/90 text-white' : 'bg-amber-400/95 text-slate-900'"
            >
              <CheckCircle2 v-if="b.review_status === 'confirmed'" class="w-2.5 h-2.5" />
              <Clock v-else class="w-2.5 h-2.5" />
              {{ b.review_status === "confirmed" ? "可评" : "待校" }}
            </span>
          </div>

          <div class="p-2 flex-1 flex flex-col justify-between">
            <div>
              <h2
                @click="router.push(`/read/${b.id}`)"
                :title="decodeTitle(b.title)"
                class="font-bold text-xs text-slate-800 line-clamp-1 cursor-pointer hover:text-amber-600"
              >
                {{ decodeTitle(b.title) }}
              </h2>
              <div class="flex items-center justify-between mt-1 text-[11px] text-slate-500">
                <span>{{ b.content_page_count }}页</span>
                <span class="flex items-center gap-0.5 text-amber-600 font-semibold" title="所有跟读测评平均分">
                  <Star class="w-3 h-3 fill-amber-400 text-amber-400" />
                  {{ b.avg_score !== null && b.avg_score !== undefined ? `${b.avg_score}分` : "-" }}
                </span>
              </div>
            </div>

            <div class="mt-2 pt-1.5 border-t border-slate-100 flex items-center justify-between gap-1">
              <button
                @click="router.push(`/read/${b.id}`)"
                class="flex-1 py-1 rounded-md bg-amber-500 hover:bg-amber-600 text-white text-[11px] font-semibold cursor-pointer"
              >
                听读
              </button>
              <button
                v-if="store.serverMode === 'full'"
                @click="router.push(`/import/${b.id}`)"
                class="px-1.5 py-1 rounded-md bg-slate-100 hover:bg-slate-200 text-slate-700 text-[11px] font-medium cursor-pointer"
              >
                校对
              </button>
              <button
                v-if="store.serverMode === 'full' && store.hasRemoteSync && b.review_status === 'confirmed'"
                @click="syncBook(b)"
                :disabled="syncingBookId === b.id"
                class="p-1 rounded-md text-indigo-600 hover:bg-indigo-50 cursor-pointer disabled:opacity-40"
                title="同步到极空间/云端"
              >
                <Upload class="w-3 h-3" />
              </button>
              <button
                v-if="store.serverMode === 'full'"
                @click="removeBook(b)"
                class="p-1 rounded-md text-slate-400 hover:text-rose-600 hover:bg-rose-50 cursor-pointer"
                title="删除绘本"
              >
                <Trash2 class="w-3 h-3" />
              </button>
            </div>
          </div>
        </div>
      </div>
    </main>
  </div>
</template>
