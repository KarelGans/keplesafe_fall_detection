import AsyncStorage from "@react-native-async-storage/async-storage";
import { Platform } from "react-native";

/** How this phone reaches the server (APP-1). Saved on the phone. */
export type Settings = {
  serverUrl: string;
  token: string;
  /** Testing aid: type answers instead of speaking them. */
  typedAnswers: boolean;
};

const KEY = "keplesafe.settings.v1";

export async function loadSettings(): Promise<Settings | null> {
  // In a browser, ?server=...&token=... pairs the app; the test pages link to it. The server's own
  // phone page (/phone/?token=..., API.md §3.5) passes only the token: the server is the page's origin.
  if (Platform.OS === "web" && typeof window !== "undefined") {
    const query = new URLSearchParams(window.location.search);
    const token = query.get("token");
    const server = query.get("server") ?? (token ? window.location.origin : null);
    if (server && token) {
      const fromLink: Settings = { serverUrl: normalizeServerUrl(server), token, typedAnswers: query.get("typed") === "1" };
      await saveSettings(fromLink);
      window.history.replaceState(null, "", window.location.pathname); // keep the token out of the address bar
      return fromLink;
    }
  }
  const raw = await AsyncStorage.getItem(KEY);
  if (!raw) return null;
  try {
    const saved = JSON.parse(raw) as Partial<Settings>;
    if (typeof saved.serverUrl === "string" && typeof saved.token === "string") {
      return { serverUrl: saved.serverUrl, token: saved.token, typedAnswers: saved.typedAnswers === true };
    }
  } catch {
    // Unreadable settings: pair again.
  }
  return null;
}

export async function saveSettings(settings: Settings): Promise<void> {
  await AsyncStorage.setItem(KEY, JSON.stringify(settings));
}

/** "192.168.1.100:8000" → "http://192.168.1.100:8000", without a trailing slash. */
export function normalizeServerUrl(input: string): string {
  let url = input.trim();
  if (!url) return url;
  if (!/^https?:\/\//i.test(url)) url = `http://${url}`;
  return url.replace(/\/+$/, "");
}
