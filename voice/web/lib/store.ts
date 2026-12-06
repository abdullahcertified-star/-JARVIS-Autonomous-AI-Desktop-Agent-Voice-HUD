import { create } from "zustand";

export type JarvisState =
  | "booting"
  | "idle"
  | "listening"
  | "thinking"
  | "speaking"
  | "error";

export type Speaker = "you" | "jarvis";
export type Tone = "positive" | "negative";

export interface ChatMessage {
  id: number;
  who: Speaker;
  text: string;
  tone: Tone;
  timestamp: string;
}

export type View = "dashboard" | "home" | "chat" | "argame" | "airdraw";

export interface TelemetryData {
  cpu_percent: number;
  memory_percent: number;
  memory_used_gb?: number;
  memory_total_gb?: number;
  disk_percent?: number;
  disk_free_gb?: number;
  disk_total_gb?: number;
  battery_percent: number | null;
  uptime_seconds: number;
  volume: number;
  system_muted?: boolean;
  mic_muted?: boolean;
  process_count?: number;
  ip_address?: string;
  active_window?: string;
  agent_model: string;
  tts_voice: string;
  tts_pitch: string;
  whisper_model?: string;
}

export interface ConfirmationRequest {
  id: string;
  command: string;
  shell: string;
  riskLevel: "HIGH" | "CRITICAL";
  reason: string;
  timeoutSeconds: number;
}

export interface VisionStatus {
  camera_active: boolean;
  gesture: string;
  movement: string;
  gaze: string;
  expression: string;
}

interface JarvisStore {
  state: JarvisState;
  level: number;
  muted: boolean;
  messages: ChatMessage[];
  view: View;
  isFullscreen: boolean;
  telemetry: TelemetryData | null;
  cpuHistory: number[];
  toast: string | null;
  pendingConfirmation: ConfirmationRequest | null;
  vision: VisionStatus;

  setState: (state: JarvisState) => void;
  setLevel: (level: number) => void;
  setMuted: (muted: boolean) => void;
  addMessage: (who: Speaker, text: string, tone?: Tone) => void;
  clearLog: () => void;
  setView: (view: View) => void;
  setIsFullscreen: (isFullscreen: boolean) => void;
  setTelemetry: (telemetry: TelemetryData) => void;
  pushCpuHistory: (val: number) => void;
  setToast: (toast: string | null) => void;
  setPendingConfirmation: (req: ConfirmationRequest | null) => void;
  setVision: (vision: VisionStatus) => void;
}


let nextMessageId = 1;

function getNowTimeStr(): string {
  const d = new Date();
  return d.toTimeString().split(" ")[0];
}

export const useJarvisStore = create<JarvisStore>((set) => ({
  state: "booting",
  level: 0,
  muted: false,
  messages: [],
  view: "home",
  isFullscreen: false,
  telemetry: null,
  cpuHistory: [12, 18, 15, 22, 19, 28, 24, 20, 25, 30],
  toast: null,
  pendingConfirmation: null,
  vision: { camera_active: false, gesture: "NONE", movement: "STILL", gaze: "CENTER", expression: "NEUTRAL" },

  setState: (state) => set({ state }),
  setLevel: (level) => set({ level }),
  setMuted: (muted) => set({ muted }),
  addMessage: (who, text, tone = "positive") =>
    set((s) => ({
      messages: [
        ...s.messages,
        { id: nextMessageId++, who, text, tone, timestamp: getNowTimeStr() },
      ],
    })),
  clearLog: () => set({ messages: [] }),
  setView: (view) => set({ view }),
  setIsFullscreen: (isFullscreen) => set({ isFullscreen }),
  setTelemetry: (telemetry) => set({ telemetry }),
  pushCpuHistory: (val) =>
    set((s) => ({
      cpuHistory: [...s.cpuHistory.slice(-14), Math.max(0, Math.min(100, Math.round(val)))],
    })),
  setToast: (toast) => set({ toast }),
  setPendingConfirmation: (pendingConfirmation) => set({ pendingConfirmation }),
  setVision: (vision) => set({ vision }),
}));

