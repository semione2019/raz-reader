import { ref } from "vue";
import workletUrl from "../worklets/pcm-capture.worklet.ts?worker&url";

function encodeWav16Bit(samples: Float32Array, sampleRate: number): Blob {
  const buffer = new ArrayBuffer(44 + samples.length * 2);
  const view = new DataView(buffer);

  const writeStr = (offset: number, str: string) => {
    for (let i = 0; i < str.length; i++) {
      view.setUint8(offset + i, str.charCodeAt(i));
    }
  };

  writeStr(0, "RIFF");
  view.setUint32(4, 36 + samples.length * 2, true);
  writeStr(8, "WAVE");
  writeStr(12, "fmt ");
  view.setUint32(16, 16, true); // PCM
  view.setUint16(20, 1, true); // Linear PCM
  view.setUint16(22, 1, true); // Mono
  view.setUint32(24, sampleRate, true);
  view.setUint32(28, sampleRate * 2, true);
  view.setUint16(32, 2, true);
  view.setUint16(34, 16, true);
  writeStr(36, "data");
  view.setUint32(40, samples.length * 2, true);

  let offset = 44;
  for (let i = 0; i < samples.length; i++) {
    const s = Math.max(-1, Math.min(1, samples[i]));
    view.setInt16(offset, s < 0 ? s * 0x8000 : s * 0x7fff, true);
    offset += 2;
  }
  return new Blob([buffer], { type: "audio/wav" });
}

export function useWavRecorder() {
  const isRecording = ref(false);
  const level = ref(0);
  const durationSec = ref(0);
  const errorMsg = ref("");

  let audioCtx: AudioContext | null = null;
  let stream: MediaStream | null = null;
  let sourceNode: MediaStreamAudioSourceNode | null = null;
  let workletNode: AudioWorkletNode | null = null;
  let scriptNode: ScriptProcessorNode | null = null;
  let silentGain: GainNode | null = null;
  let chunks: Float32Array[] = [];
  let startTime = 0;
  let timerId: number | null = null;

  function pushSamples(arr: Float32Array) {
    chunks.push(new Float32Array(arr));
    let sum = 0;
    for (let i = 0; i < arr.length; i++) {
      sum += arr[i] * arr[i];
    }
    const rms = Math.sqrt(sum / Math.max(1, arr.length));
    level.value = Math.min(1, rms * 5.0);
  }

  async function start(): Promise<boolean> {
    errorMsg.value = "";
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      errorMsg.value = "当前环境无法开启麦克风，请确保使用安卓 App 或 HTTPS 链接访问（局域网 iPad 请先信任根证书）";
      return false;
    }
    try {
      // Request mic BEFORE AudioContext to avoid WebKit PlayAndRecord routing lock
      stream = await navigator.mediaDevices.getUserMedia({
        audio: {
          echoCancellation: true,
          noiseSuppression: true,
          autoGainControl: true,
          channelCount: 1,
        },
      });
      audioCtx = new AudioContext();
      if (audioCtx.state === "suspended") {
        await audioCtx.resume();
      }

      chunks = [];
      sourceNode = audioCtx.createMediaStreamSource(stream);

      if (audioCtx.audioWorklet) {
        try {
          await audioCtx.audioWorklet.addModule(workletUrl);
          workletNode = new AudioWorkletNode(audioCtx, "pcm-capture-processor");
          workletNode.port.onmessage = (ev: MessageEvent<Float32Array>) => {
            pushSamples(ev.data);
          };
          sourceNode.connect(workletNode);
        } catch {
          workletNode = null;
        }
      }

      // Fallback for older Android WebViews without AudioWorklet support
      if (!workletNode) {
        scriptNode = audioCtx.createScriptProcessor(4096, 1, 1);
        silentGain = audioCtx.createGain();
        silentGain.gain.value = 0;
        scriptNode.onaudioprocess = (ev: AudioProcessingEvent) => {
          const ch = ev.inputBuffer.getChannelData(0);
          pushSamples(ch);
        };
        sourceNode.connect(scriptNode);
        scriptNode.connect(silentGain);
        silentGain.connect(audioCtx.destination);
      }

      // Do NOT connect workletNode to destination to prevent mic feedback
      isRecording.value = true;
      startTime = performance.now();
      durationSec.value = 0;
      timerId = window.setInterval(() => {
        durationSec.value = Number(((performance.now() - startTime) / 1000).toFixed(1));
      }, 100);
      return true;
    } catch (err: any) {
      const name = err?.name || "";
      if (name === "NotAllowedError" || name === "PermissionDeniedError") {
        errorMsg.value = "麦克风权限被拒绝，请在系统设置中允许本应用使用麦克风权限后重试";
      } else {
        errorMsg.value = err?.message || "无法访问麦克风，请检查应用或浏览器权限";
      }
      await cleanupTracks();
      return false;
    }
  }

  async function cleanupTracks() {
    if (timerId !== null) {
      clearInterval(timerId);
      timerId = null;
    }
    try {
      workletNode?.disconnect();
      scriptNode?.disconnect();
      silentGain?.disconnect();
      sourceNode?.disconnect();
    } catch {
      // ignore
    }
    // Critical for iOS Safari: stop all MediaStream tracks immediately so AVAudioSession reverts to loudspeaker
    if (stream) {
      stream.getTracks().forEach((t) => t.stop());
      stream = null;
    }
    if (audioCtx) {
      try {
        await audioCtx.close();
      } catch {
        // ignore
      }
      audioCtx = null;
    }
    workletNode = null;
    scriptNode = null;
    silentGain = null;
    sourceNode = null;
  }

  async function stop(): Promise<Blob | null> {
    if (!isRecording.value) return null;
    isRecording.value = false;
    level.value = 0;
    const rate = audioCtx?.sampleRate || 48000;
    await cleanupTracks();

    let totalLen = 0;
    for (const c of chunks) totalLen += c.length;
    if (totalLen === 0) return null;

    const merged = new Float32Array(totalLen);
    let offset = 0;
    for (const c of chunks) {
      merged.set(c, offset);
      offset += c.length;
    }
    chunks = [];
    return encodeWav16Bit(merged, rate);
  }

  return {
    isRecording,
    level,
    durationSec,
    errorMsg,
    start,
    stop,
  };
}
