import { useKeepAwake } from "expo-keep-awake";
import { useEffect, useState } from "react";
import { Animated, Platform, Pressable, ScrollView, StatusBar, StyleSheet, Text, TextInput, View } from "react-native";
import type { PhoneState } from "../controller";
import type { Settings } from "../settings";
import { color } from "../theme";
import { usePhone } from "../usePhone";

type Props = { settings: Settings; onOpenSettings: () => void };

/** One large, simple screen (APP-4): what the phone said, whether it is listening, and the state. */
export function MainScreen({ settings, onOpenSettings }: Props) {
  useKeepAwake(); // the screen stays on while the app is open (CNF-1)
  const { state, controller } = usePhone(settings);
  const alarm = state.phase === "alarm";

  return (
    <View style={[styles.screen, alarm && { backgroundColor: color.critSoft }]}>
      <TopBar state={state} onOpenSettings={onOpenSettings} />

      <ScrollView contentContainerStyle={styles.body} keyboardShouldPersistTaps="handled">
        {state.phase === "idle" ? <Idle state={state} /> : <Incident state={state} />}
        {showTyping(state) ? <TypedAnswer state={state} onSend={(text) => controller.submitTyped(text)} /> : null}
      </ScrollView>

      <Footer state={state} settings={settings} />

      {state.needsTap ? (
        <Pressable style={styles.tapOverlay} onPress={() => controller.unlock()}>
          <Text style={styles.tapTitle}>Tap to start</Text>
          <Text style={styles.tapHelp}>Browsers need one tap before the app may speak and use the microphone.</Text>
        </Pressable>
      ) : null}
    </View>
  );
}

function showTyping(state: PhoneState) {
  return !state.voiceAnswers || state.microphone === "refused";
}

// ------------------------------------------------------------------ parts

function TopBar({ state, onOpenSettings }: { state: PhoneState; onOpenSettings: () => void }) {
  const conn = {
    connected: { text: "Connected", tone: "good" as const },
    connecting: { text: "Connecting…", tone: "warn" as const },
    reconnecting: { text: "Reconnecting…", tone: "warn" as const },
    unauthorized: { text: "Token rejected", tone: "crit" as const },
  }[state.connection];
  return (
    <View style={styles.topBar}>
      <Text style={styles.brand}>Keplesafe</Text>
      <Badge text={conn.text} tone={conn.tone} />
      <View style={{ flex: 1 }} />
      <Pressable onPress={onOpenSettings} hitSlop={12}>
        <Text style={styles.settingsLink}>Settings</Text>
      </Pressable>
    </View>
  );
}

function Idle({ state }: { state: PhoneState }) {
  return (
    <View style={styles.center}>
      <View style={styles.idleMark} />
      <Text style={styles.idleTitle}>Keplesafe is watching</Text>
      <Text style={styles.idleText}>If you fall, I will ask if you are OK. Just answer out loud.</Text>
      {state.connection === "unauthorized" ? (
        <Text style={styles.problem}>{"The server rejected this phone's token. Open Settings and check it."}</Text>
      ) : null}
    </View>
  );
}

function Incident({ state }: { state: PhoneState }) {
  const tone = state.phase === "alarm" || state.incidentState === "escalated" ? "crit" : state.incidentState === "closed" || state.incidentState === "resolved" ? "good" : "warn";
  return (
    <View style={styles.center}>
      {state.phase === "alarm" ? <Text style={styles.alarmTitle}>Calling for help</Text> : null}
      {state.phase === "alarm" ? (
        <Badge text="Nobody answered the calls" tone="crit" large />
      ) : state.stateLabel ? (
        <Badge text={state.stateLabel} tone={tone} large />
      ) : null}
      {state.said ? <Text style={styles.said}>{state.said}</Text> : null}
      {state.talkingWith ? <OnTheLine state={state} /> : null}
      <Activity state={state} />
      {state.problem ? <Text style={styles.problem}>{state.problem}</Text> : null}
    </View>
  );
}

function Activity({ state }: { state: PhoneState }) {
  if (state.phase === "speaking") return <Text style={styles.activity}>Speaking…</Text>;
  if (state.phase === "listening") {
    return (
      <View style={styles.listening}>
        <Pulse />
        <View style={{ flexShrink: 1 }}>
          <Text style={styles.listeningText}>{state.hearing ? "I hear you…" : "Listening…"}</Text>
          <Text style={styles.heard}>
            {state.heard
              ? `"${state.heard}"`
              : state.hearing
                ? "Take your time. I will answer when you finish."
                : "Say your answer out loud. Take your time."}
          </Text>
        </View>
      </View>
    );
  }
  if (state.phase === "typing") return <Text style={styles.activity}>Waiting for a typed answer (test mode).</Text>;
  if (state.phase === "sending") return <Text style={styles.activity}>{`Heard "${state.heard || "nothing"}". Sending…`}</Text>;
  if (state.phase === "waiting" && state.understood) {
    return (
      <Text style={styles.activity}>
        {state.heard ? `Heard "${state.heard}". ` : "Heard nothing. "}
        Understood as: {UNDERSTOOD[state.understood]}
      </Text>
    );
  }
  return null;
}

/** The family has been put through: shown for the whole call, also while the phone announces it. */
function OnTheLine({ state }: { state: PhoneState }) {
  return (
    <View style={styles.talking}>
      <Text style={styles.talkingTitle}>{`On the line: ${state.talkingWith}`}</Text>
      <Text style={styles.talkingText}>
        {state.talkSimulated
          ? "Simulated call: in this test nobody is really on the line."
          : "Talk out loud. They can hear you through this phone."}
      </Text>
    </View>
  );
}

const UNDERSTOOD = { ok: "I'm OK", fell_ok: "I fell but I'm OK", help: "Help", yes: "Yes", no: "No", unclear: "not clear" } as const;

function TypedAnswer({ state, onSend }: { state: PhoneState; onSend: (text: string) => void }) {
  const [text, setText] = useState("");
  const enabled = state.questionOpen && state.phase !== "sending";
  const send = (value: string) => {
    if (!enabled) return;
    onSend(value);
    setText("");
  };
  return (
    <View style={styles.typed}>
      <Text style={styles.typedTitle}>Test mode: typed answers</Text>
      <Text style={styles.typedHelp}>
        {enabled ? "Type what the elder would say, or tap a phrase." : "The answer box opens when the server asks a question."}
      </Text>
      <View style={styles.typedRow}>
        <TextInput
          style={[styles.input, !enabled && { opacity: 0.5 }]}
          value={text}
          onChangeText={setText}
          onSubmitEditing={() => send(text)}
          editable={enabled}
          placeholder="e.g. I'm OK"
          autoCapitalize="none"
          returnKeyType="send"
        />
        <Pressable style={[styles.sendButton, !enabled && { opacity: 0.5 }]} onPress={() => send(text)} disabled={!enabled}>
          <Text style={styles.sendText}>Send</Text>
        </Pressable>
      </View>
      <View style={styles.chips}>
        {["I'm OK", "Help", "I fell but I'm OK", "Yes", "No"].map((phrase) => (
          <Pressable key={phrase} style={[styles.chip, !enabled && { opacity: 0.5 }]} onPress={() => send(phrase)} disabled={!enabled}>
            <Text style={styles.chipText}>{phrase}</Text>
          </Pressable>
        ))}
      </View>
    </View>
  );
}

function Footer({ state, settings }: { state: PhoneState; settings: Settings }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 5000);
    return () => clearInterval(timer);
  }, []);
  const beat = state.lastHeartbeatOk ? `${Math.max(0, Math.round((now - state.lastHeartbeatOk) / 1000))} s ago` : "not yet";
  const voice = !state.voiceAnswers
    ? "typed (test mode)"
    : state.microphone === "refused"
      ? "microphone refused"
      : state.microphone === "allowed"
        ? "spoken"
        : "spoken (microphone not checked yet)";
  return (
    <View style={styles.footer}>
      <Text style={styles.footerText} numberOfLines={1}>
        Server {settings.serverUrl} · heartbeat {beat}
      </Text>
      <Text style={styles.footerText}>Answers: {voice}</Text>
    </View>
  );
}

function Badge({ text, tone, large }: { text: string; tone: "good" | "warn" | "crit"; large?: boolean }) {
  const palette = {
    good: { bg: color.goodSoft, fg: color.goodInk, dot: color.good },
    warn: { bg: color.warnSoft, fg: color.warnInk, dot: color.warn },
    crit: { bg: color.critSoft, fg: color.critInk, dot: color.crit },
  }[tone];
  return (
    <View style={[styles.badge, { backgroundColor: palette.bg }, large && styles.badgeLarge]}>
      <View style={[styles.badgeDot, { backgroundColor: palette.dot }]} />
      <Text style={[styles.badgeText, { color: palette.fg }, large && { fontSize: 18 }]}>{text}</Text>
    </View>
  );
}

function Pulse() {
  const [scale] = useState(() => new Animated.Value(1));
  useEffect(() => {
    const loop = Animated.loop(
      Animated.sequence([
        Animated.timing(scale, { toValue: 1.35, duration: 600, useNativeDriver: Platform.OS !== "web" }),
        Animated.timing(scale, { toValue: 1, duration: 600, useNativeDriver: Platform.OS !== "web" }),
      ]),
    );
    loop.start();
    return () => loop.stop();
  }, [scale]);
  return <Animated.View style={[styles.pulse, { transform: [{ scale }] }]} />;
}

// ------------------------------------------------------------------ styles

const topInset = Platform.OS === "android" ? (StatusBar.currentHeight ?? 24) : Platform.OS === "ios" ? 48 : 0;

const styles = StyleSheet.create({
  screen: { flex: 1, backgroundColor: color.bg },
  topBar: {
    flexDirection: "row",
    alignItems: "center",
    gap: 10,
    paddingTop: topInset + 12,
    paddingBottom: 12,
    paddingHorizontal: 20,
    backgroundColor: color.card,
    borderBottomWidth: 1,
    borderBottomColor: color.line,
  },
  brand: { color: color.brand, fontWeight: "700", fontSize: 18 },
  settingsLink: { color: color.muted, fontSize: 15 },
  body: { flexGrow: 1, padding: 24, gap: 24, maxWidth: 680, width: "100%", alignSelf: "center" },
  center: { flexGrow: 1, justifyContent: "center", alignItems: "center", gap: 20, paddingVertical: 24 },
  idleMark: { width: 72, height: 72, borderRadius: 36, backgroundColor: color.brandSoft, borderWidth: 6, borderColor: color.brand },
  idleTitle: { fontSize: 32, fontWeight: "700", color: color.ink, textAlign: "center" },
  idleText: { fontSize: 20, color: color.muted, textAlign: "center", lineHeight: 28 },
  alarmTitle: { fontSize: 34, fontWeight: "800", color: color.critInk, textAlign: "center" },
  said: { fontSize: 32, lineHeight: 42, fontWeight: "600", color: color.ink, textAlign: "center" },
  activity: { fontSize: 18, color: color.muted, textAlign: "center", lineHeight: 26 },
  listening: {
    flexDirection: "row",
    alignItems: "center",
    gap: 16,
    backgroundColor: color.brandSoft,
    borderRadius: 16,
    paddingVertical: 16,
    paddingHorizontal: 20,
    alignSelf: "stretch",
  },
  listeningText: { fontSize: 22, fontWeight: "700", color: color.brandInk },
  heard: { fontSize: 18, color: color.ink, marginTop: 2 },
  talking: { backgroundColor: color.goodSoft, borderRadius: 16, paddingVertical: 16, paddingHorizontal: 20, alignSelf: "stretch", gap: 4 },
  talkingTitle: { fontSize: 22, fontWeight: "700", color: color.goodInk, textAlign: "center" },
  talkingText: { fontSize: 16, color: color.ink, textAlign: "center" },
  pulse: { width: 22, height: 22, borderRadius: 11, backgroundColor: color.brand },
  problem: { color: color.critInk, backgroundColor: color.critSoft, padding: 12, borderRadius: 10, fontSize: 16, textAlign: "center" },
  typed: { backgroundColor: color.card, borderWidth: 1, borderColor: color.line, borderRadius: 14, padding: 16, gap: 10 },
  typedTitle: { fontSize: 16, fontWeight: "700", color: color.ink },
  typedHelp: { fontSize: 14, color: color.muted },
  typedRow: { flexDirection: "row", gap: 8 },
  input: {
    flex: 1,
    borderWidth: 1,
    borderColor: color.line,
    borderRadius: 10,
    paddingHorizontal: 12,
    paddingVertical: 10,
    fontSize: 17,
    color: color.ink,
    backgroundColor: color.card,
  },
  sendButton: { backgroundColor: color.brand, borderRadius: 10, paddingHorizontal: 18, justifyContent: "center" },
  sendText: { color: "#fff", fontWeight: "700", fontSize: 16 },
  chips: { flexDirection: "row", flexWrap: "wrap", gap: 8 },
  chip: { borderWidth: 1, borderColor: color.line, borderRadius: 999, paddingHorizontal: 12, paddingVertical: 6, backgroundColor: color.bg },
  chipText: { fontSize: 14, color: color.ink },
  footer: { paddingHorizontal: 20, paddingVertical: 10, borderTopWidth: 1, borderTopColor: color.line, backgroundColor: color.card, gap: 2 },
  footerText: { fontSize: 12, color: color.muted },
  badge: { flexDirection: "row", alignItems: "center", gap: 6, borderRadius: 999, paddingHorizontal: 10, paddingVertical: 4 },
  badgeLarge: { paddingHorizontal: 16, paddingVertical: 8 },
  badgeDot: { width: 8, height: 8, borderRadius: 4 },
  badgeText: { fontSize: 13, fontWeight: "600" },
  tapOverlay: {
    position: "absolute",
    top: 0,
    right: 0,
    bottom: 0,
    left: 0,
    backgroundColor: "rgba(16, 32, 26, 0.86)",
    alignItems: "center",
    justifyContent: "center",
    padding: 32,
    gap: 12,
  },
  tapTitle: { color: "#fff", fontSize: 34, fontWeight: "800" },
  tapHelp: { color: "#E7F5EE", fontSize: 18, textAlign: "center", maxWidth: 420, lineHeight: 26 },
});
