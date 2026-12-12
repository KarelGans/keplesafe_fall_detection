import { useState } from "react";
import { ActivityIndicator, Platform, Pressable, ScrollView, StyleSheet, Switch, Text, TextInput, View } from "react-native";
import { checkPairing } from "../api";
import { normalizeServerUrl, saveSettings, type Settings } from "../settings";
import { color } from "../theme";
import { recognitionAvailable } from "../voice";

type Props = {
  initial: Settings | null;
  onSaved: (settings: Settings) => void;
  onCancel?: () => void;
};

/** Pairs the phone with the server once (APP-1). */
export function SetupScreen({ initial, onSaved, onCancel }: Props) {
  const [serverUrl, setServerUrl] = useState(initial?.serverUrl ?? "");
  const [token, setToken] = useState(initial?.token ?? "");
  const [typedAnswers, setTypedAnswers] = useState(initial?.typedAnswers ?? !recognitionAvailable());
  const [checking, setChecking] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);

  async function connect() {
    const url = normalizeServerUrl(serverUrl);
    if (!url || !token.trim()) {
      setProblem("Enter the server URL and the phone token.");
      return;
    }
    setChecking(true);
    setProblem(null);
    const result = await checkPairing(url, token.trim());
    setChecking(false);
    if (result === "unauthorized") return setProblem("The server rejected this token. Check it on the test server page.");
    if (result === "unreachable") {
      return setProblem(`Can't reach ${url}. Is the server running, and is this phone on the same network as the laptop?`);
    }
    const settings: Settings = { serverUrl: url, token: token.trim(), typedAnswers };
    await saveSettings(settings);
    onSaved(settings);
  }

  return (
    <ScrollView contentContainerStyle={styles.page} keyboardShouldPersistTaps="handled">
      <Text style={styles.brand}>Keplesafe</Text>
      <Text style={styles.title}>Connect to the server</Text>
      <Text style={styles.help}>Use the server URL and phone token shown on the test server page (http://localhost:8000 on the laptop).</Text>

      <Text style={styles.label}>Server URL</Text>
      <TextInput
        style={styles.input}
        value={serverUrl}
        onChangeText={setServerUrl}
        placeholder="http://192.168.1.100:8000"
        autoCapitalize="none"
        autoCorrect={false}
        keyboardType={Platform.OS === "web" ? "default" : "url"}
      />

      <Text style={styles.label}>Phone token</Text>
      <TextInput
        style={styles.input}
        value={token}
        onChangeText={setToken}
        placeholder="keplesafe-test"
        autoCapitalize="none"
        autoCorrect={false}
      />

      <View style={styles.switchRow}>
        <View style={{ flex: 1 }}>
          <Text style={styles.switchLabel}>Typed answers (testing)</Text>
          <Text style={styles.switchHelp}>
            {recognitionAvailable()
              ? "Type the answer instead of speaking it. Leave off for the real phone."
              : "Speech recognition isn't available here (for example in Expo Go), so answers are typed."}
          </Text>
        </View>
        <Switch value={typedAnswers} onValueChange={setTypedAnswers} trackColor={{ true: color.brand }} />
      </View>

      {problem ? <Text style={styles.problem}>{problem}</Text> : null}

      <Pressable style={({ pressed }) => [styles.primary, pressed && { opacity: 0.85 }]} onPress={connect} disabled={checking}>
        {checking ? <ActivityIndicator color="#fff" /> : <Text style={styles.primaryText}>Connect</Text>}
      </Pressable>
      {onCancel ? (
        <Pressable style={styles.secondary} onPress={onCancel}>
          <Text style={styles.secondaryText}>Cancel</Text>
        </Pressable>
      ) : null}
    </ScrollView>
  );
}

const styles = StyleSheet.create({
  page: { padding: 24, paddingTop: 56, gap: 8, maxWidth: 560, width: "100%", alignSelf: "center" },
  brand: { color: color.brand, fontWeight: "700", fontSize: 18 },
  title: { color: color.ink, fontSize: 28, fontWeight: "700", marginTop: 4 },
  help: { color: color.muted, fontSize: 16, lineHeight: 22, marginBottom: 12 },
  label: { color: color.ink, fontSize: 16, fontWeight: "600", marginTop: 8 },
  input: {
    borderWidth: 1,
    borderColor: color.line,
    borderRadius: 10,
    backgroundColor: color.card,
    paddingHorizontal: 14,
    paddingVertical: 12,
    fontSize: 18,
    color: color.ink,
  },
  switchRow: { flexDirection: "row", alignItems: "center", gap: 12, marginTop: 16, paddingVertical: 8 },
  switchLabel: { fontSize: 16, fontWeight: "600", color: color.ink },
  switchHelp: { fontSize: 14, color: color.muted, lineHeight: 19 },
  problem: { color: color.critInk, backgroundColor: color.critSoft, padding: 12, borderRadius: 10, fontSize: 15, marginTop: 8 },
  primary: { backgroundColor: color.brand, borderRadius: 12, paddingVertical: 16, alignItems: "center", marginTop: 16 },
  primaryText: { color: "#fff", fontSize: 18, fontWeight: "700" },
  secondary: { paddingVertical: 14, alignItems: "center" },
  secondaryText: { color: color.muted, fontSize: 16 },
});
