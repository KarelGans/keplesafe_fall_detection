// Records the elder's answer in the browser as a WAV file, for the conversation agent.
// expo-audio's stream isn't available on the web, so this uses the Web Audio API directly.
// It waits for a voice and stops when the elder has finished (speech-gate.ts).

import { SpeechGate } from "./speech-gate";
import { downsample, encodeWav, joinChunks, toBase64, type RecordOptions, type RecordingHandle } from "./wav";

export function recordWav(options: RecordOptions): RecordingHandle {
  let finish: (() => void) | null = null;
  let cancelled = false;
  const result = (async () => {
    let media: MediaStream;
    try {
      media = await navigator.mediaDevices.getUserMedia({ audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
    } catch {
      return { wavBase64: "", seconds: 0, problem: "microphone-refused" as const };
    }
    const context = new AudioContext();
    const source = context.createMediaStreamSource(media);
    // ScriptProcessorNode is old but works everywhere without a separate worklet file.
    const processor = context.createScriptProcessor(4096, 1, 1);
    const chunks: Int16Array[] = [];
    const gate = new SpeechGate(context.sampleRate, options);
    processor.onaudioprocess = (event) => {
      if (gate.state === "done") return;
      const input = event.inputBuffer.getChannelData(0);
      const pcm = new Int16Array(input.length);
      for (let i = 0; i < input.length; i++) {
        const s = Math.max(-1, Math.min(1, input[i]));
        pcm[i] = s < 0 ? s * 0x8000 : s * 0x7fff;
      }
      chunks.push(pcm);
      const before = gate.state;
      const now = gate.push(pcm);
      if (before === "waiting" && now === "talking") options.onVoice?.();
      if (now === "done") finish?.();
    };
    source.connect(processor);
    processor.connect(context.destination); // needed for the processor to run; it outputs silence
    await new Promise<void>((resolve) => {
      finish = resolve;
      // A safety stop, in case the audio stops arriving.
      setTimeout(resolve, (options.waitS + options.talkS + options.endSilenceS + 2) * 1000);
      if (cancelled) resolve();
    });
    processor.disconnect();
    source.disconnect();
    media.getTracks().forEach((track) => track.stop());
    const rate = context.sampleRate;
    await context.close().catch(() => undefined);
    const kept = joinChunks(chunks).subarray(gate.keepFrom);
    const small = downsample(kept, rate);
    return {
      wavBase64: toBase64(encodeWav(small.samples, small.rate)),
      seconds: kept.length / rate,
      speech: gate.heardVoice,
      waitedS: gate.waitedS,
    };
  })();
  return {
    result,
    cancel: () => {
      cancelled = true;
      finish?.();
    },
  };
}
