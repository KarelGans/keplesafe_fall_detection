import { StatusBar } from "expo-status-bar";
import { useEffect, useState } from "react";
import { ActivityIndicator, StyleSheet, View } from "react-native";
import { MainScreen } from "./src/screens/MainScreen";
import { SetupScreen } from "./src/screens/SetupScreen";
import { loadSettings, type Settings } from "./src/settings";
import { color } from "./src/theme";

export default function App() {
  const [loaded, setLoaded] = useState(false);
  const [settings, setSettings] = useState<Settings | null>(null);
  const [editing, setEditing] = useState(false);

  useEffect(() => {
    loadSettings()
      .then(setSettings)
      .finally(() => setLoaded(true));
  }, []);

  let content;
  if (!loaded) {
    content = (
      <View style={styles.loading}>
        <ActivityIndicator color={color.brand} size="large" />
      </View>
    );
  } else if (!settings || editing) {
    content = (
      <SetupScreen
        initial={settings}
        onSaved={(next) => {
          setSettings(next);
          setEditing(false);
        }}
        onCancel={settings ? () => setEditing(false) : undefined}
      />
    );
  } else {
    content = <MainScreen settings={settings} onOpenSettings={() => setEditing(true)} />;
  }

  return (
    <View style={styles.root}>
      <StatusBar style="dark" />
      {content}
    </View>
  );
}

const styles = StyleSheet.create({
  root: { flex: 1, backgroundColor: color.bg },
  loading: { flex: 1, alignItems: "center", justifyContent: "center" },
});
