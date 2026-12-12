// Decides, from the microphone's samples, when the elder starts and stops talking (decided 11 Dec):
// wait up to waitS for a human voice, then keep recording until they have been quiet for endSilenceS,
// or have talked for talkS. An elder may need time to answer, and may pause while talking.
//
// A "voice" is sound clearly louder than the room's own noise, with the zero-crossing rate of speech,
// lasting at least 0.2 s within 0.3 s: a door bang, a click or a steady fan doesn't count. A TV does:
// the agent hears the recording and the monitor can play it.

export type GateOptions = { waitS: number; talkS: number; endSilenceS: number };
export type GateState = "waiting" | "talking" | "done";
export type GateEnd = "finished" | "too_long" | "no_voice";

const FRAME_S = 0.03;
const START_WINDOW = 10; // frames (0.3 s)
const START_NEEDED = 7; // voiced frames within the window (0.21 s)
const PRE_ROLL_S = 1; // kept before the voice started, so its first word isn't cut
const MIN_LEVEL = 0.008; // about -42 dBFS: quieter than this is never a voice
const SPEECH_CROSSINGS = [150, 4500]; // zero crossings per second: speech, not hum or hiss

export class SpeechGate {
  state: GateState = "waiting";
  end: GateEnd | null = null;
  private readonly frameLength: number;
  private readonly pending: number[] = [];
  private frames = 0;
  private noise = 0.004;
  private readonly recent: boolean[] = [];
  private startFrame = -1;
  private quietFrames = 0;

  constructor(
    private readonly rate: number,
    private readonly options: GateOptions,
  ) {
    this.frameLength = Math.max(1, Math.round(rate * FRAME_S));
  }

  /** Feeds 16-bit microphone samples; returns the state afterwards. */
  push(samples: Int16Array): GateState {
    for (let i = 0; i < samples.length && this.state !== "done"; i++) {
      this.pending.push(samples[i] / 32768);
      if (this.pending.length >= this.frameLength) {
        this.frame(this.pending);
        this.pending.length = 0;
      }
    }
    return this.state;
  }

  /** A voice was heard. */
  get heardVoice(): boolean {
    return this.startFrame >= 0;
  }

  /** Seconds waited for the voice to start (all of them, if it never did). */
  get waitedS(): number {
    return (this.heardVoice ? this.startFrame : this.frames) * FRAME_S;
  }

  /** The first sample worth keeping: a moment before the voice started, or the start if there was none. */
  get keepFrom(): number {
    if (!this.heardVoice) return 0;
    return Math.max(0, this.startFrame * this.frameLength - Math.round(PRE_ROLL_S * this.rate));
  }

  private frame(x: number[]): void {
    let sum = 0;
    let crossings = 0;
    for (let i = 0; i < x.length; i++) {
      sum += x[i] * x[i];
      if (i > 0 && x[i] >= 0 !== x[i - 1] >= 0) crossings++;
    }
    const level = Math.sqrt(sum / x.length);
    const perSecond = (crossings / x.length) * this.rate;
    this.frames++;

    if (this.state === "waiting") {
      const voiced =
        level > Math.max(this.noise * 3, MIN_LEVEL) && perSecond > SPEECH_CROSSINGS[0] && perSecond < SPEECH_CROSSINGS[1];
      // The room's noise: follows quiet frames quickly, loud ones only very slowly (a steady fan becomes "quiet").
      this.noise = voiced ? this.noise * 0.999 + level * 0.001 : this.noise * 0.95 + level * 0.05;
      this.recent.push(voiced);
      if (this.recent.length > START_WINDOW) this.recent.shift();
      if (this.recent.filter(Boolean).length >= START_NEEDED) {
        this.state = "talking";
        this.startFrame = Math.max(0, this.frames - START_WINDOW);
        return;
      }
      if (this.frames * FRAME_S >= this.options.waitS) this.finish("no_voice");
      return;
    }

    // Talking: quieter speech still counts (a pause for breath, a soft word), so a lower bar.
    const voice = level > Math.max(this.noise * 2, MIN_LEVEL * 0.75);
    this.quietFrames = voice ? 0 : this.quietFrames + 1;
    if (this.quietFrames * FRAME_S >= this.options.endSilenceS) this.finish("finished");
    else if ((this.frames - this.startFrame) * FRAME_S >= this.options.talkS) this.finish("too_long");
  }

  private finish(end: GateEnd): void {
    this.state = "done";
    this.end = end;
  }
}
