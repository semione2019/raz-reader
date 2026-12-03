<script setup lang="ts">
import { onMounted, ref } from "vue";
import { useRouter } from "vue-router";
import { ArrowLeft, ShieldAlert } from "lucide-vue-next";
import { api } from "../api/client";
import { useAppStore } from "../stores/app";

const router = useRouter();
const store = useAppStore();
const loading = ref(true);
const stats = ref<{ usage: any; recentAttempts: any[]; weakWords: Array<{ word: string; count: number }> } | null>(null);

onMounted(async () => {
  try {
    stats.value = await api.parentStats();
  } finally {
    loading.value = false;
  }
});
</script>

<template>
  <div class="min-h-screen bg-slate-50 pb-12">
    <header class="bg-white border-b border-slate-200 px-4 py-3">
      <div class="max-w-5xl mx-auto flex items-center justify-between">
        <button @click="router.push('/')" class="flex items-center gap-1.5 text-sm font-medium text-slate-600 hover:text-slate-900 cursor-pointer">
          <ArrowLeft class="w-4 h-4" />
          <span>返回书架</span>
        </button>
        <h1 class="font-bold text-slate-800">家长统计与配额监控</h1>
        <span class="text-xs px-2.5 py-1 rounded-full bg-indigo-50 text-indigo-700 font-semibold">引擎: {{ store.provider }}</span>
      </div>
    </header>

    <main class="max-w-5xl mx-auto px-4 pt-6 space-y-6">
      <div v-if="loading" class="text-center py-16 text-slate-400">正在加载统计数据...</div>
      <template v-else-if="stats">
        <!-- Usage & LAN URLs -->
        <div class="grid md:grid-cols-2 gap-4">
          <div class="bg-white rounded-2xl p-5 border border-slate-200 shadow-sm">
            <h2 class="text-sm font-bold text-slate-700 mb-3">今日调用配额（{{ stats.usage.date }}）</h2>
            <div class="space-y-2 text-sm">
              <div class="flex justify-between">
                <span class="text-slate-500">口语评测已用额度</span>
                <span class="font-bold text-slate-800">{{ stats.usage.eval_billed_units }} / {{ stats.usage.daily_eval_quota }} 次</span>
              </div>
              <div class="w-full h-2.5 rounded-full bg-slate-100 overflow-hidden">
                <div
                  class="h-full bg-amber-500 rounded-full transition-all"
                  :style="{ width: `${Math.min(100, (stats.usage.eval_billed_units / Math.max(1, stats.usage.daily_eval_quota)) * 100)}%` }"
                />
              </div>
              <div class="flex justify-between text-xs text-slate-500 pt-1">
                <span>大模型调用: {{ stats.usage.llm_calls }} 次</span>
                <span>TTS 合成字符: {{ stats.usage.tts_chars }} 字</span>
              </div>
            </div>
          </div>

          <div class="bg-white rounded-2xl p-5 border border-slate-200 shadow-sm">
            <h2 class="text-sm font-bold text-slate-700 mb-2 flex items-center gap-1.5">
              <ShieldAlert class="w-4 h-4 text-amber-500" />
              <span>iPad / 手机局域网 HTTPS 访问地址</span>
            </h2>
            <ul class="space-y-1 text-xs font-mono text-slate-600">
              <li v-for="u in store.lanUrls" :key="u" class="bg-slate-50 px-2.5 py-1.5 rounded-lg">{{ u }}</li>
            </ul>
            <p class="text-xs text-slate-400 mt-2">提示：建议在路由器中为当前主机固定内网 IP，防止重启后证书与 IP 不匹配。</p>
          </div>
        </div>

        <!-- Weak Words -->
        <div class="bg-white rounded-2xl p-5 border border-slate-200 shadow-sm">
          <h2 class="text-sm font-bold text-slate-700 mb-3">高频易错 / 漏读单词（最近 50 次跟读）</h2>
          <div v-if="stats.weakWords.length === 0" class="text-sm text-slate-400">暂无错词记录，孩子表现很棒！</div>
          <div v-else class="flex flex-wrap gap-2">
            <span
              v-for="item in stats.weakWords"
              :key="item.word"
              class="px-3 py-1 rounded-full bg-rose-50 text-rose-700 border border-rose-200 text-xs font-semibold"
            >
              {{ item.word }} × {{ item.count }}
            </span>
          </div>
        </div>

        <!-- Recent Attempts -->
        <div class="bg-white rounded-2xl p-5 border border-slate-200 shadow-sm overflow-x-auto">
          <h2 class="text-sm font-bold text-slate-700 mb-3">最近跟读记录</h2>
          <table class="w-full text-left text-xs">
            <thead class="text-slate-400 border-b border-slate-100">
              <tr>
                <th class="py-2 pr-3">时间</th>
                <th class="py-2 pr-3">句子 ID</th>
                <th class="py-2 pr-3">模式</th>
                <th class="py-2 pr-3">总分 / 星级</th>
                <th class="py-2">AI 建议</th>
              </tr>
            </thead>
            <tbody class="divide-y divide-slate-100">
              <tr v-for="a in stats.recentAttempts" :key="a.id" :class="{ 'opacity-45 line-through': a.stale }">
                <td class="py-2.5 pr-3 whitespace-nowrap text-slate-500">{{ a.createdAt.slice(0, 16).replace("T", " ") }}</td>
                <td class="py-2.5 pr-3 font-mono text-slate-700">{{ a.sentenceId }}</td>
                <td class="py-2.5 pr-3">{{ a.evalMode === "word" ? "单词" : "句子" }}</td>
                <td class="py-2.5 pr-3 font-bold text-amber-600">{{ a.overall.score }} 分（{{ a.overall.stars }}★）</td>
                <td class="py-2.5 text-slate-600 max-w-md">{{ a.aiTip || "-" }}</td>
              </tr>
            </tbody>
          </table>
        </div>
      </template>
    </main>
  </div>
</template>
