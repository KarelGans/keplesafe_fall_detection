// The phone's behavior during an incident (APP-3, CNF-1 to CNF-6):
//   prompt → speak it → listen → post what was heard → wait for the next event
//            (a prompt with answer_with "audio": record instead, and send the recording)
//   say    → speak it, without listening
//   state  → show the label
//   talk   → the family was put through to this phone: say so, then show who is on the line
//   alarm  → loud alarm + "nobody reached" sentence, until cleared
//   clear  → back to the idle screen
// A new event cancels listening or recording for the previous question. Sentences are said one
// after another and never cut each other off; only clear and alarm stop the phone mid-sentence.

import { Platform } from "react-native";
import { startAlarm, pauseAlarmSound, resumeAlarmSound, stopAlarm } from "./alarm";
import { ApiError, postAnswer, postAudio, sendHeartbeat, type AnswerClass } from "./api";
import { recordWav } from "./recorder";
import type { RecordingHandle } from "./wav";
import type { Settings } from "./settings";
import { PhoneStream, type ConnectionStatus, type PhoneEvent, type Prompt, type TalkEvent } from "./stream";
import { listen, recognitionAvailable, requestMicrophone, speak, stopSpeaking, setServerVoice, type Listening } from "./voice";

// docs/REQUIREMENTS.md §5.3
export const NOBODY_REACHED_SENTENCE = "I could not reach anyone. Please call out loudly, or bang on the floor or a wall.";

export type Phase =
  | "idle" // no incident
  | "speaking" // saying something
  | "listening" // waiting for a spoken answer
  | "typing" // waiting for a typed answer (test mode)
  | "sending" // posting the answer
  | "waiting" // the server decides what comes next
  | "talking" // the family is on the line, through this phone
  | "alarm"; // nobody was reached

export type PhoneState = {
  connection: ConnectionStatus;
  phase: Phase;
  incidentId: string | null;
  incidentState: string | null;
  stateLabel: string | null;
  /** What the phone said last, shown in large type. */
  said: string | null;
  /** What it heard, live while listening. */
  heard: string | null;
  /** How the server understood the last answer. */
  understood: AnswerClass | null;
  /** True when a question is waiting for an answer. */
  questionOpen: boolean;
  problem: string | null;
  lastHeartbeatOk: number | null;
  microphone: "unknown" | "allowed" | "refused";
  voiceAnswers: boolean;
  /** Browsers only play sound after a tap: the screen asks for one first. */
  needsTap: boolean;
  /** Recording an answer: a voice has been heard, so the phone waits for the elder to finish. */
  hearing: boolean;
  /** Who is on the line, while the family talks with the elder through this phone. */
  talkingWith: string | null;
  /** The call is the simulator's pretend call: nobody is really there. */
  talkSimulated: boolean;
};

const HEARTBEAT_MS = 30_000;
const ALARM_REPEAT_MS = 20_000;

export class PhoneController {
  private state: PhoneState;
  private readonly listeners = new Set<() => void>();
  private readonly stream: PhoneStream;
  private generation = 0;
  private currentPrompt: Prompt | null = null;
  private listening: Listening | null = null;
  private recording: RecordingHandle | null = null;
  private heartbeatTimer: ReturnType<typeof setInterval> | null = null;
  /** The sentence being said; the next one waits for it. */
  private speech: Promise<void> = Promise.resolve();
  /** Raised by interrupt(): sentences still waiting are dropped. */
  private speechEpoch = 0;

  constructor(private readonly settings: Settings) {
    this.state = {
      connection: "connecting",
      phase: "idle",
      incidentId: null,
      incidentState: null,
      stateLabel: null,
      said: null,
      heard: null,
      understood: null,
      questionOpen: false,
      problem: null,
      lastHeartbeatOk: null,
      microphone: "unknown",
      voiceAnswers: !settings.typedAnswers && recognitionAvailable(),
      needsTap: Platform.OS === "web",
      hearing: false,
      talkingWith: null,
      talkSimulated: false,
    };
    this.stream = new PhoneStream(
      settings.serverUrl,
      settings.token,
      (event) => this.onEvent(event),
      (connection) => this.set({ connection }),
    );
  }

  // ---------------------------------------------------------------- lifecycle

  start(): void {
    setServerVoice(this.settings.serverUrl, this.settings.token);
    this.stream.start();
    void this.heartbeat();
    this.heartbeatTimer = setInterval(() => void this.heartbeat(), HEARTBEAT_MS);
    if (Platform.OS !== "web" && this.state.voiceAnswers) void this.askForMicrophone();
  }

  stop(): void {
    this.interrupt();
    stopAlarm();
    this.stream.stop();
    if (this.heartbeatTimer) clearInterval(this.heartbeatTimer);
  }

  /** Web only: the first tap unlocks sound and asks for the microphone. */
  async unlock(): Promise<void> {
    this.set({ needsTap: false });
    void speak("Keplesafe is ready.");
    if (this.state.voiceAnswers) await this.askForMicrophone();
  }

  // ---------------------------------------------------------------- state for the screen

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getState = (): PhoneState => this.state;

  private set(patch: Partial<PhoneState>): void {
    this.state = { ...this.state, ...patch };
    this.listeners.forEach((listener) => listener());
  }

  // ---------------------------------------------------------------- events from the server

  private onEvent(event: PhoneEvent): void {
    switch (event.type) {
      case "prompt":
        void this.handlePrompt(event.data);
        break;
      case "say":
        void this.handleSay(event.data.incident_id, event.data.say);
        break;
      case "state":
        this.set({ incidentId: event.data.incident_id, incidentState: event.data.state, stateLabel: event.data.label });
        break;
      case "alarm":
        void this.handleAlarm(event.data.incident_id);
        break;
      case "clear":
        this.handleClear();
        break;
      case "talk":
        void this.handleTalk(event.data);
        break;
    }
  }

  private async handlePrompt(prompt: Prompt): Promise<void> {
    // After a reconnect the server resends the open question; don't start it over.
    const busy = ["speaking", "listening", "typing", "sending"].includes(this.state.phase);
    if (this.currentPrompt?.prompt_id === prompt.prompt_id && busy) return;

    const generation = this.cancelAnswer();
    this.currentPrompt = prompt;
    this.set({
      phase: "speaking",
      incidentId: prompt.incident_id,
      said: prompt.say,
      heard: null,
      understood: null,
      questionOpen: true,
      problem: null,
    });
    await this.speakInTurn(prompt.say, generation);
    if (generation !== this.generation) return;

    if (prompt.answer_with === "audio" && !this.settings.typedAnswers && this.state.microphone !== "refused") {
      await this.recordAnswer(prompt, generation);
      return;
    }
    if (!this.state.voiceAnswers || this.state.microphone === "refused") {
      this.set({ phase: "typing" });
      return;
    }
    this.set({ phase: "listening", heard: "" });
    const listening = listen(prompt.listen_s * 1000, (partial) => {
      if (generation === this.generation) this.set({ heard: partial });
    });
    this.listening = listening;
    const heard = await listening.result;
    if (generation !== this.generation) return;
    this.listening = null;
    if (heard.problem === "microphone-refused") {
      this.set({ microphone: "refused", phase: "typing", problem: "Microphone access was refused. Allow it in the phone's settings." });
      return;
    }
    await this.sendAnswer(prompt, heard.text, heard.confidence, heard.alternatives, generation);
  }

  /** The conversation agent hears the answer itself: record it and send the recording. */
  private async recordAnswer(prompt: Prompt, generation: number): Promise<void> {
    this.set({ phase: "listening", heard: null, hearing: false });
    // Wait for the elder's voice, then until they have finished (decided 11 Dec: 15 s and 15 s).
    const clamp = (value: number | undefined, fallback: number) => Math.max(2, Math.min(60, value ?? fallback));
    const recording = recordWav({
      waitS: clamp(prompt.listen_s, 15),
      talkS: clamp(prompt.talk_s, 15),
      endSilenceS: Math.max(0.5, Math.min(5, prompt.end_silence_s ?? 2)),
      onVoice: () => {
        if (generation === this.generation) this.set({ hearing: true });
      },
    });
    this.recording = recording;
    const audio = await recording.result;
    const body = {
      prompt_id: prompt.prompt_id,
      wav_base64: audio.wavBase64,
      seconds: audio.seconds,
      source: Platform.OS === "web" ? ("web" as const) : ("app" as const),
      speech: audio.speech,
      waited_s: audio.waitedS,
    };
    if (generation !== this.generation) {
      // Something newer (help called, the family on the line…) cut the answer short. Every recording is
      // kept (decided 11 Dec): send it anyway; the server keeps it for the monitor without judging it.
      if (audio.wavBase64 && audio.seconds >= 1) {
        postAudio(this.settings.serverUrl, this.settings.token, prompt.incident_id, body).catch(() => undefined);
      }
      return;
    }
    this.recording = null;
    if (audio.problem === "microphone-refused") {
      this.set({ microphone: "refused", phase: "typing", problem: "Microphone access was refused. Allow it in the phone's settings." });
      return;
    }
    if (!audio.wavBase64) {
      this.set({ phase: "typing", problem: "The microphone could not record. Type the answer instead." });
      return;
    }
    this.set({ phase: "sending", hearing: false });
    try {
      await postAudio(this.settings.serverUrl, this.settings.token, prompt.incident_id, body);
      if (generation !== this.generation) return;
      this.set({ phase: "waiting", questionOpen: false });
    } catch (err) {
      if (generation !== this.generation) return;
      const stale = err instanceof ApiError && err.status === 409;
      this.set({ phase: "waiting", questionOpen: false, problem: stale ? null : "The recording could not be sent. The server will ask again." });
    }
  }

  /** Test mode: an answer typed on the screen instead of spoken. */
  async submitTyped(text: string): Promise<void> {
    const prompt = this.currentPrompt;
    if (!prompt || !this.state.questionOpen) return;
    this.listening?.cancel();
    this.listening = null;
    this.recording?.cancel();
    this.recording = null;
    stopSpeaking();
    const generation = ++this.generation;
    await this.sendAnswer(prompt, text.trim(), 1, [], generation);
  }

  private async sendAnswer(prompt: Prompt, text: string, confidence: number, alternatives: string[], generation: number): Promise<void> {
    this.set({ phase: "sending", heard: text || null });
    try {
      const result = await postAnswer(this.settings.serverUrl, this.settings.token, prompt.incident_id, {
        prompt_id: prompt.prompt_id,
        text,
        confidence,
        alternatives,
        source: Platform.OS === "web" ? "web" : "app",
      });
      if (generation !== this.generation) return;
      // "unclear": the server asks again in other words. Nothing heard: its timer asks again or calls for help.
      this.set({ phase: "waiting", understood: result.class, questionOpen: false });
    } catch (err) {
      if (generation !== this.generation) return;
      if (err instanceof ApiError && err.status === 409) {
        this.set({ phase: "waiting", questionOpen: false }); // the question already moved on
        return;
      }
      this.set({ phase: "waiting", questionOpen: false, problem: "The answer could not be sent. The server will ask again." });
    }
  }

  private async handleSay(incidentId: string, sentence: string): Promise<void> {
    const generation = this.cancelAnswer();
    this.currentPrompt = null;
    this.set({ phase: "speaking", incidentId, said: sentence, heard: null, questionOpen: false });
    await this.speakInTurn(sentence);
    if (generation === this.generation) this.set({ phase: this.state.talkingWith ? "talking" : "waiting" });
  }

  /** The family was put through to this phone so they can talk with the elder; or they hung up. */
  private async handleTalk(talk: TalkEvent): Promise<void> {
    if (talk.state === "ended") {
      if (this.state.talkingWith) this.set({ talkingWith: null, phase: this.state.phase === "talking" ? "waiting" : this.state.phase });
      return;
    }
    const generation = this.cancelAnswer(); // an open question is dropped: the family is on the line
    this.currentPrompt = null;
    this.set({
      phase: "speaking",
      incidentId: talk.incident_id,
      talkingWith: talk.with ?? "your family",
      talkSimulated: Boolean(talk.simulated),
      said: talk.say ?? this.state.said,
      heard: null,
      questionOpen: false,
    });
    if (talk.say) await this.speakInTurn(talk.say);
    if (generation === this.generation && this.state.talkingWith) this.set({ phase: "talking" });
  }

  private async handleAlarm(incidentId: string): Promise<void> {
    const generation = this.interrupt();
    this.currentPrompt = null;
    this.set({ phase: "alarm", incidentId, said: NOBODY_REACHED_SENTENCE, heard: null, questionOpen: false });
    await startAlarm();
    // Repeat the sentence over the alarm until the incident is cleared.
    while (generation === this.generation) {
      pauseAlarmSound();
      await speak(NOBODY_REACHED_SENTENCE);
      if (generation !== this.generation) break;
      resumeAlarmSound();
      await new Promise((resolve) => setTimeout(resolve, ALARM_REPEAT_MS));
    }
  }

  private handleClear(): void {
    this.interrupt();
    stopAlarm();
    this.currentPrompt = null;
    this.set({
      phase: "idle",
      incidentId: null,
      incidentState: null,
      stateLabel: null,
      said: null,
      heard: null,
      understood: null,
      questionOpen: false,
      problem: null,
      talkingWith: null,
    });
  }

  /** Says the sentence once the one before it has been said. A question (generation given) is
   *  skipped if a newer event replaced it while it waited. */
  private speakInTurn(text: string, generation?: number): Promise<void> {
    const epoch = this.speechEpoch;
    const turn = this.speech.then(() =>
      epoch === this.speechEpoch && (generation === undefined || generation === this.generation) ? speak(text) : undefined,
    );
    this.speech = turn.catch(() => undefined);
    return turn;
  }

  /** A new event replaces the open question: stops listening and recording (speech goes on).
   *  Returns the new generation number. */
  private cancelAnswer(): number {
    this.generation += 1;
    this.listening?.cancel();
    this.listening = null;
    this.recording?.cancel();
    this.recording = null;
    if (this.state.phase === "alarm") {
      // Something new replaces the alarm: silence it, and its sentence, at once.
      this.speechEpoch += 1;
      stopSpeaking();
      stopAlarm();
    }
    return this.generation;
  }

  /** Stops everything at once, speech included; returns the new generation number. */
  private interrupt(): number {
    const generation = this.cancelAnswer();
    this.speechEpoch += 1;
    stopSpeaking();
    if (this.state.phase === "alarm") stopAlarm();
    return generation;
  }

  // ---------------------------------------------------------------- housekeeping

  private async heartbeat(): Promise<void> {
    try {
      await sendHeartbeat(this.settings.serverUrl, this.settings.token);
      this.set({ lastHeartbeatOk: Date.now() });
    } catch (err) {
      if (err instanceof ApiError && err.status === 401) this.set({ connection: "unauthorized" });
    }
  }

  private async askForMicrophone(): Promise<void> {
    const allowed = await requestMicrophone();
    this.set({ microphone: allowed ? "allowed" : "refused" });
  }
}
