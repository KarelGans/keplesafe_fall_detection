// The phone's requests to the server (docs/API.md §3).

export type AnswerClass = "ok" | "fell_ok" | "help" | "yes" | "no" | "unclear";

export type AnswerBody = {
  prompt_id: string;
  text: string;
  confidence: number;
  alternatives: string[];
  source: "app" | "web";
};

export type AnswerResult = { class: AnswerClass; next_state: string };

export class ApiError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

const TIMEOUT_MS = 8000;

async function request(url: string, token: string, init: RequestInit = {}, timeoutMs = TIMEOUT_MS): Promise<Response> {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetch(url, {
      ...init,
      signal: controller.signal,
      headers: { Authorization: `Bearer ${token}`, "Content-Type": "application/json", ...(init.headers ?? {}) },
    });
    if (!res.ok) {
      let message = `HTTP ${res.status}`;
      try {
        const body = (await res.json()) as { error?: { message?: string } };
        message = body.error?.message ?? message;
      } catch {
        // No JSON body.
      }
      throw new ApiError(res.status, message);
    }
    return res;
  } catch (err) {
    if (err instanceof ApiError) throw err;
    throw new ApiError(0, "The server can't be reached.");
  } finally {
    clearTimeout(timer);
  }
}

/** POST /api/v1/incidents/{id}/answer */
export async function postAnswer(serverUrl: string, token: string, incidentId: string, body: AnswerBody): Promise<AnswerResult> {
  const res = await request(`${serverUrl}/api/v1/incidents/${encodeURIComponent(incidentId)}/answer`, token, {
    method: "POST",
    body: JSON.stringify(body),
  });
  return (await res.json()) as AnswerResult;
}

export type AudioBody = {
  prompt_id: string;
  wav_base64: string;
  seconds: number;
  source: "app" | "web";
  /** A voice was heard (false: nobody spoke while the phone waited). */
  speech?: boolean;
  waited_s?: number;
};

/** POST /api/v1/incidents/{id}/audio: the recorded answer, for the conversation agent (API.md §3.2b). */
export async function postAudio(serverUrl: string, token: string, incidentId: string, body: AudioBody): Promise<void> {
  await request(`${serverUrl}/api/v1/incidents/${encodeURIComponent(incidentId)}/audio`, token, {
    method: "POST",
    body: JSON.stringify(body),
  }, 30_000);
}

/** POST /api/v1/phone/heartbeat, every 30 s (APP-2). */
export async function sendHeartbeat(serverUrl: string, token: string): Promise<void> {
  await request(`${serverUrl}/api/v1/phone/heartbeat`, token, { method: "POST", body: "{}" });
}

/** Checks the address and the token before saving them. */
export async function checkPairing(serverUrl: string, token: string): Promise<"ok" | "unauthorized" | "unreachable"> {
  try {
    await sendHeartbeat(serverUrl, token);
    return "ok";
  } catch (err) {
    return err instanceof ApiError && err.status === 401 ? "unauthorized" : "unreachable";
  }
}
