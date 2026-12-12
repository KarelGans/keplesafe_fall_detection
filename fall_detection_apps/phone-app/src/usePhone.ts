import { useEffect, useMemo, useSyncExternalStore } from "react";
import { PhoneController } from "./controller";
import type { Settings } from "./settings";

/** Runs the phone controller while the screen is shown, and re-renders on every change. */
export function usePhone(settings: Settings) {
  const controller = useMemo(() => new PhoneController(settings), [settings]);
  useEffect(() => {
    controller.start();
    return () => controller.stop();
  }, [controller]);
  const state = useSyncExternalStore(controller.subscribe, controller.getState, controller.getState);
  return { state, controller };
}
