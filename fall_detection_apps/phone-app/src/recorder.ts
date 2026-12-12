// Records the elder's answer on the phone (Android, iOS) as a WAV file, for the conversation agent.
// Uses expo-audio's audio stream: 16-bit PCM from the microphone. The browser version is recorder.web.ts.
// It waits for a voice and stops when the elder has finished (speech-gate.ts).

import { AudioModule, requestRecordingPermissionsAsync, setAudioModeAsync, type AudioStream } from "expo-audio";
import { SpeechGate } from "./speech-gate";
import { downsample, encodeWav, joinChunks, toBase64, type RecordOptions, type RecordingHandle } from "./wav";

// AudioModule is a native module object; reach its AudioStream class through a typed reference.
const AudioStreamClass = (AudioModule as unknown as { AudioStream: typeof AudioStream }).AudioStream;

type Buffer = { data: ArrayBuffer; sampleRate: number; channels: number };

export function recordWav(options: RecordOptions): RecordingHandle {
  let cancelled = false;
  let finish: (() => void) | null = null;
  const result = (async () => {
    const permission = await requestRecordingPermissionsAsync().catch(() => null);
    if (!permission?.granted) return { wavBase64: "", seconds: 0, problem: "microphone-refused" as const };
    await setAudioModeAsync({ allowsRecording: true, playsInSilentMode: true }).catch(() => undefined);
    let stream: AudioStream;
    try {
      stream = new AudioStreamClass({ sampleRate: 16000, channels: 1, encoding: "int16" });
    } catch {
      return { wavBase64: "", seconds: 0, problem: "unavailable" as const };
    }
    const chunks: Int16Array[] = [];
    let rate = 16000;
    let channels = 1;
    let gate = null as SpeechGate | null; // made with the first buffer, once the sample rate is known
    const subscription = stream.addListener("audioStreamBuffer", (buffer: Buffer) => {
      rate = buffer.sampleRate;
      channels = buffer.channels;
      if (gate?.state === "done") return;
      const pcm = new Int16Array(buffer.data.slice(0));
      chunks.push(pcm);
      gate ??= new SpeechGate(rate * channels, options); // interleaved channels: roughly the same signal
      const before = gate.state;
      const now = gate.push(pcm);
      if (before === "waiting" && now === "talking") options.onVoice?.();
      if (now === "done") finish?.();
    });
    try {
      await stream.start();
      await new Promise<void>((resolve) => {
        finish = resolve;
        // A safety stop, in case the audio stops arriving.
        setTimeout(resolve, (options.waitS + options.talkS + options.endSilenceS + 2) * 1000);
        if (cancelled) resolve();
      });
    } catch {
      return { wavBase64: "", seconds: 0, problem: "unavailable" as const };
    } finally {
      try {
        stream.stop();
      } catch {
        // Already stopped.
      }
      subscription.remove();
      stream.release();
      await setAudioModeAsync({ allowsRecording: false, playsInSilentMode: true }).catch(() => undefined);
    }
    const keepFrom = gate ? gate.keepFrom - (gate.keepFrom % channels) : 0;
    let samples = joinChunks(chunks).subarray(keepFrom);
    if (channels > 1) {
      const mono = new Int16Array(Math.floor(samples.length / channels));
      for (let i = 0; i < mono.length; i++) mono[i] = samples[i * channels];
      samples = mono;
    }
    const small = downsample(samples, rate);
    return {
      wavBase64: toBase64(encodeWav(small.samples, small.rate)),
      seconds: samples.length / rate,
      speech: gate?.heardVoice ?? false,
      waitedS: gate?.waitedS ?? 0,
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
