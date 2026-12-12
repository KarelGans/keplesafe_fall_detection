// GET /api/v1/phone/stream: the server's questions and announcements (docs/API.md §3.1).
// Keeps the stream open and reconnects on its own (APP-2).

import EventSource from "react-native-sse";

export type Prompt = {
  incident_id: string;
  prompt_id: string;
  state: string;
  say: string;
  listen_s: number;
  deadline_at: string | null;
  /** "audio": record the answer and send the recording (the conversation agent hears it). */
  answer_with?: "audio";
  /** With "audio": listen_s is how long to wait for a voice; then record until end_silence_s of quiet, at most talk_s. */
  talk_s?: number;
  end_silence_s?: number;
};
export type SayEvent = { incident_id: string; say: string };
export type StateEvent = { incident_id: string; state: string; label: string };
export type AlarmEvent = { incident_id: string; reason: string };
export type ClearEvent = { incident_id: string | null };
/** The family was put through to this phone (they talk), or hung up. */
export type TalkEvent = { incident_id: string; state: "talking" | "ended"; with?: string; say?: string; simulated?: boolean };

export type PhoneEvent =
  | { type: "prompt"; data: Prompt }
  | { type: "say"; data: SayEvent }
  | { type: "state"; data: StateEvent }
  | { type: "alarm"; data: AlarmEvent }
  | { type: "clear"; data: ClearEvent }
  | { type: "talk"; data: TalkEvent };

export type ConnectionStatus = "connecting" | "connected" | "reconnecting" | "unauthorized";

const EVENT_TYPES = ["prompt", "say", "state", "alarm", "clear", "talk", "ping"] as const;
type StreamEventType = (typeof EVENT_TYPES)[number];

/** No event (pings included) for this long means the stream is dead: reconnect. */
const SILENCE_LIMIT_MS = 45_000;

export class PhoneStream {
  private source: EventSource<StreamEventType> | null = null;
  private failures = 0;
  private retryTimer: ReturnType<typeof setTimeout> | null = null;
  private watchdog: ReturnType<typeof setInterval> | null = null;
  private lastActivity = 0;
  private stopped = true;

  constructor(
    private readonly serverUrl: string,
    private readonly token: string,
    private readonly onEvent: (event: PhoneEvent) => void,
    private readonly onStatus: (status: ConnectionStatus) => void,
  ) {}

  start(): void {
    this.stopped = false;
    this.open();
    this.watchdog = setInterval(() => {
      if (!this.stopped && this.source && Date.now() - this.lastActivity > SILENCE_LIMIT_MS) this.reconnect();
    }, 5000);
  }

  stop(): void {
    this.stopped = true;
    if (this.retryTimer) clearTimeout(this.retryTimer);
    if (this.watchdog) clearInterval(this.watchdog);
    this.closeSource();
  }

  private open(): void {
    this.closeSource();
    this.onStatus(this.failures === 0 ? "connecting" : "reconnecting");
    this.lastActivity = Date.now();
    // pollingInterval: after the server ends the stream cleanly (a restart), the library reopens it.
    // Network errors don't reopen on their own; reconnect() handles those with a backoff.
    const source = new EventSource<StreamEventType>(`${this.serverUrl}/api/v1/phone/stream`, {
      headers: { Authorization: `Bearer ${this.token}` },
      pollingInterval: 1500,
      timeoutBeforeConnection: 0,
    });
    this.source = source;

    source.addEventListener("open", () => {
      this.failures = 0;
      this.lastActivity = Date.now();
      this.onStatus("connected");
    });

    for (const type of EVENT_TYPES) {
      source.addEventListener(type, (event) => {
        this.lastActivity = Date.now();
        if (type === "ping" || !event.data) return;
        try {
          this.onEvent({ type, data: JSON.parse(event.data) } as PhoneEvent);
        } catch {
          // Ignore a malformed event; the next one will carry the state again.
        }
      });
    }

    source.addEventListener("error", (event) => {
      if (this.stopped) return;
      const status = "xhrStatus" in event ? event.xhrStatus : 0;
      // The library schedules its own retry right after this event; closing on the next
      // tick (instead of inside the event) cancels that retry, so no hidden connection is left.
      setTimeout(() => {
        if (this.stopped || this.source !== source) return;
        if (status === 401) {
          this.closeSource();
          this.onStatus("unauthorized");
          return;
        }
        this.reconnect();
      }, 0);
    });
  }

  private reconnect(): void {
    if (this.stopped) return;
    this.closeSource();
    this.failures += 1;
    this.onStatus("reconnecting");
    const delay = Math.min(10_000, 1000 * 2 ** Math.min(this.failures - 1, 4));
    if (this.retryTimer) clearTimeout(this.retryTimer);
    this.retryTimer = setTimeout(() => this.open(), delay);
  }

  private closeSource(): void {
    const source = this.source;
    this.source = null;
    if (source) {
      source.removeAllEventListeners(); // before close(), which would fire "close" otherwise
      source.close();
    }
  }
}
