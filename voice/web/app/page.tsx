"use client";

import { useState, useEffect } from "react";
import dynamic from "next/dynamic";
import { useBridge, callPywebview } from "@/lib/bridge";
import { useJarvisStore } from "@/lib/store";
import BootScreen from "@/components/BootScreen";
import NavBar from "@/components/NavBar";
import ChatPanel from "@/components/ChatPanel";
import Dashboard from "@/components/Dashboard";
import ConfirmationModal from "@/components/ConfirmationModal";
import ARGame from "@/components/ARGame";
import AirDraw from "@/components/AirDraw";
import BrowserStatusBadge from "@/components/BrowserStatusBadge";
import styles from "./page.module.css";

// Three.js/WebGL needs the real browser environment -- never render it
// during the static export's build-time prerender.
const ParticleSphere = dynamic(() => import("@/components/ParticleSphere"), { ssr: false });

const STATUS_TEXT: Record<string, string> = {
  idle: 'Say "Hey Jarvis"',
  listening: "Listening...",
  thinking: "Thinking...",
  speaking: "Speaking...",
  error: "Something went wrong",
};

export default function Page() {
  useBridge();
  const state = useJarvisStore((s) => s.state);
  const muted = useJarvisStore((s) => s.muted);
  const view = useJarvisStore((s) => s.view);
  const setView = useJarvisStore((s) => s.setView);
  const vision = useJarvisStore((s) => s.vision);
  const [isCompact, setIsCompact] = useState(false);
  const [camExpanded, setCamExpanded] = useState(false);
  const [sidePanelOpen, setSidePanelOpen] = useState(true);
  const [visionOpts, setVisionOpts] = useState({
    camera_enabled: false,
    hand_tracking_enabled: true,
    face_tracking_enabled: true,
    gesture_actions_enabled: true,
    show_tracing: true,
    camera_mirror: false,
  });

  useEffect(() => {
    let active = true;
    const poll = async () => {
      const res = await callPywebview<{ success: boolean; options: any }>("get_vision_frame");
      if (!active || !res) return;
      if (res.options && Object.keys(res.options).length > 0) {
        setVisionOpts((prev) => ({ ...prev, ...res.options }));
      }
    };
    poll();
    const id = setInterval(poll, 400);
    return () => {
      active = false;
      clearInterval(id);
    };
  }, []);

  const toggleVisionOpt = async (key: keyof typeof visionOpts) => {
    const nextVal = !visionOpts[key];
    setVisionOpts((prev) => ({ ...prev, [key]: nextVal }));
    const res = await callPywebview<{ success: boolean; options: any }>("set_vision_options", {
      [key]: nextVal,
    });
    if (res?.options) {
      setVisionOpts((prev) => ({ ...prev, ...res.options }));
    }
  };

  useEffect(() => {
    const handleResize = () => {
      setIsCompact(window.innerWidth < 760);
    };
    handleResize();
    window.addEventListener("resize", handleResize);
    return () => window.removeEventListener("resize", handleResize);
  }, []);

  const handleExpand = async () => {
    await callPywebview("restore_window");
    await callPywebview("resize_window", 1240, 820);
    setIsCompact(false);
  };

  if (state === "booting") {
    return <BootScreen />;
  }

  return (
    <div className={styles.app}>
      <NavBar />
      <div className={styles.body}>
        {view === "home" && (
          <div className={styles.home}>
            <div className={styles.sphereStage}>
              <ParticleSphere />
            </div>
            <div className={styles.status}>{muted ? "Muted" : STATUS_TEXT[state] ?? state}</div>
            <BrowserStatusBadge />
            {vision.camera_active && (
              <div
                style={{
                  marginTop: "8px",
                  padding: "6px 14px",
                  borderRadius: "999px",
                  background: "rgba(10, 22, 38, 0.72)",
                  border: "1px solid rgba(95, 214, 255, 0.35)",
                  color: "#9be7ff",
                  fontSize: "12px",
                  letterSpacing: "0.06em",
                  fontFamily: "monospace",
                }}
              >
                CAM LIVE · GAZE: {vision.gaze} · EXPR: {vision.expression} · HAND: {vision.gesture}
                {vision.movement !== "STILL" ? ` (${vision.movement})` : ""}
              </div>
            )}

            {!sidePanelOpen && !camExpanded && (
              <button
                onClick={() => setSidePanelOpen(true)}
                title="Open Vision & Controls Side Panel"
                style={{
                  position: "absolute",
                  right: "14px",
                  top: "14px",
                  zIndex: 25,
                  padding: "6px 12px",
                  borderRadius: "999px",
                  border: "1px solid rgba(95, 214, 255, 0.45)",
                  background: "rgba(8, 15, 26, 0.88)",
                  color: "#9be7ff",
                  fontSize: "11px",
                  fontFamily: "monospace",
                  letterSpacing: "0.08em",
                  cursor: "pointer",
                }}
              >
                ◂ PANEL
              </button>
            )}

            {(sidePanelOpen || camExpanded) && (
            <aside
              style={
                camExpanded
                  ? {
                      position: "fixed",
                      inset: "54px 24px 24px 24px",
                      background: "rgba(8, 15, 26, 0.96)",
                      border: "1px solid rgba(95, 214, 255, 0.45)",
                      borderRadius: "14px",
                      padding: "14px",
                      backdropFilter: "blur(14px)",
                      zIndex: 40,
                      display: "flex",
                      flexDirection: "column",
                    }
                  : {
                      position: "absolute",
                      right: "14px",
                      top: "14px",
                      bottom: "14px",
                      width: isCompact ? "240px" : "296px",
                      background: "rgba(8, 15, 26, 0.88)",
                      border: "1px solid rgba(95, 214, 255, 0.3)",
                      borderRadius: "14px",
                      padding: "12px",
                      backdropFilter: "blur(12px)",
                      zIndex: 20,
                      display: "flex",
                      flexDirection: "column",
                      gap: "10px",
                      overflowY: "auto",
                    }
              }
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "6px" }}>
                <span style={{ fontSize: "11px", fontFamily: "monospace", color: "#9be7ff", letterSpacing: "0.08em", fontWeight: 700 }}>
                  VISION & GESTURES
                </span>
                <div style={{ display: "flex", alignItems: "center", gap: "5px" }}>
                  <button
                    onClick={() => {
                      const next = !camExpanded;
                      setCamExpanded(next);
                      callPywebview("set_vision_options", { preview_hd: next });
                    }}
                    title={camExpanded ? "Shrink Camera Window" : "Expand Camera Window"}
                    style={{
                      fontSize: "11px",
                      fontFamily: "monospace",
                      padding: "2px 7px",
                      borderRadius: "6px",
                      border: "1px solid rgba(95,214,255,0.4)",
                      background: "rgba(15, 23, 42, 0.7)",
                      color: "#9be7ff",
                      cursor: "pointer",
                    }}
                  >
                    {camExpanded ? "⤡" : "⤢"}
                  </button>
                  {!camExpanded && (
                    <button
                      onClick={() => setSidePanelOpen(false)}
                      title="Collapse Side Panel"
                      style={{
                        fontSize: "11px",
                        fontFamily: "monospace",
                        padding: "2px 7px",
                        borderRadius: "6px",
                        border: "1px solid rgba(95,214,255,0.3)",
                        background: "rgba(15, 23, 42, 0.7)",
                        color: "#9be7ff",
                        cursor: "pointer",
                      }}
                    >
                      ▸
                    </button>
                  )}
                  <button
                    onClick={() => toggleVisionOpt("camera_enabled")}
                    style={{
                      fontSize: "10px",
                      fontFamily: "monospace",
                      padding: "2px 8px",
                      borderRadius: "999px",
                      border: "1px solid rgba(95,214,255,0.45)",
                      background: visionOpts.camera_enabled ? "rgba(0, 200, 140, 0.25)" : "rgba(255, 70, 70, 0.2)",
                      color: visionOpts.camera_enabled ? "#7dffcc" : "#ff9b9b",
                      cursor: "pointer",
                    }}
                  >
                    {visionOpts.camera_enabled ? "CAM ON" : "CAM OFF"}
                  </button>
                </div>
              </div>

              {visionOpts.camera_enabled ? (
                <img
                  src="/vision.mjpeg"
                  alt="JARVIS Camera"
                  style={{
                    width: "100%",
                    height: camExpanded ? "calc(100% - 170px)" : "156px",
                    flex: camExpanded ? 1 : undefined,
                    objectFit: "contain",
                    background: "#040810",
                    borderRadius: "8px",
                  }}
                />
              ) : (
                <div
                  style={{
                    width: "100%",
                    height: camExpanded ? "calc(100% - 170px)" : "112px",
                    flex: camExpanded ? 1 : undefined,
                    borderRadius: "8px",
                    background: "rgba(4, 9, 16, 0.8)",
                    border: "1px dashed rgba(95, 214, 255, 0.22)",
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "center",
                    color: "#64748b",
                    fontSize: "11px",
                    fontFamily: "monospace",
                    textAlign: "center",
                    padding: "8px",
                  }}
                >
                  Enable CAM ON to view live hand gestures & tracking
                </div>
              )}

              <div
                style={{
                  display: "grid",
                  gridTemplateColumns: "1fr 1fr",
                  gap: "6px",
                  padding: "8px",
                  borderRadius: "8px",
                  background: "rgba(4, 10, 20, 0.72)",
                  border: "1px solid rgba(95, 214, 255, 0.18)",
                  fontFamily: "monospace",
                  fontSize: "10px",
                }}
              >
                <div>
                  <div style={{ color: "#64748b" }}>HAND GESTURE</div>
                  <div style={{ color: "#7dffcc", fontWeight: 700 }}>{vision.gesture || "NONE"}</div>
                </div>
                <div>
                  <div style={{ color: "#64748b" }}>MOVEMENT</div>
                  <div style={{ color: "#9be7ff", fontWeight: 700 }}>{vision.movement || "STILL"}</div>
                </div>
                <div>
                  <div style={{ color: "#64748b" }}>GAZE / EXPR</div>
                  <div style={{ color: "#cbd5e1" }}>{vision.gaze} · {vision.expression}</div>
                </div>
                <div>
                  <div style={{ color: "#64748b" }}>STATUS</div>
                  <div style={{ color: "#9be7ff" }}>
                    {vision.camera_active ? "TRACKING LIVE" : "STANDBY"}
                  </div>
                </div>
              </div>

              <div style={{ fontSize: "10px", fontFamily: "monospace", color: "#64748b", letterSpacing: "0.08em" }}>
                TRACKING CONTROLS
              </div>
              <div style={{ display: "flex", flexWrap: "wrap", gap: "5px" }}>
                {(
                  [
                    ["hand_tracking_enabled", "HANDS"],
                    ["face_tracking_enabled", "FACE/EYE"],
                    ["show_tracing", "TRACING"],
                    ["gesture_actions_enabled", "ACTIONS"],
                    ["camera_mirror", "MIRROR"],
                  ] as const
                ).map(([k, lbl]) => (
                  <button
                    key={k}
                    onClick={() => toggleVisionOpt(k)}
                    style={{
                      flex: "1 1 46%",
                      fontSize: "10px",
                      fontFamily: "monospace",
                      padding: "5px 6px",
                      borderRadius: "6px",
                      border: `1px solid ${visionOpts[k] ? "rgba(95,214,255,0.5)" : "rgba(148,163,184,0.25)"}`,
                      background: visionOpts[k] ? "rgba(95, 214, 255, 0.16)" : "rgba(15, 23, 42, 0.6)",
                      color: visionOpts[k] ? "#e0f7ff" : "#64748b",
                      cursor: "pointer",
                    }}
                  >
                    {lbl}: {visionOpts[k] ? "ON" : "OFF"}
                  </button>
                ))}
              </div>

              {!camExpanded && (
                <>
                  <div style={{ fontSize: "10px", fontFamily: "monospace", color: "#64748b", letterSpacing: "0.08em", marginTop: "2px" }}>
                    HUD MODES
                  </div>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: "5px" }}>
                    {(
                      [
                        ["airdraw", "✏ AIR DRAW"],
                        ["argame", "🎮 AR GAME"],
                        ["chat", "💬 TERMINAL"],
                        ["dashboard", "▦ DASHBOARD"],
                      ] as const
                    ).map(([v, label]) => (
                      <button
                        key={v}
                        onClick={() => setView(v)}
                        style={{
                          flex: "1 1 46%",
                          fontSize: "10px",
                          fontFamily: "monospace",
                          padding: "5px 6px",
                          borderRadius: "6px",
                          border: "1px solid rgba(95, 214, 255, 0.28)",
                          background: "rgba(15, 23, 42, 0.72)",
                          color: "#9be7ff",
                          cursor: "pointer",
                        }}
                      >
                        {label}
                      </button>
                    ))}
                  </div>
                </>
              )}
            </aside>
            )}
          </div>
        )}
        {view === "chat" && <ChatPanel />}
        {view === "dashboard" && <Dashboard />}
        {view === "argame" && <ARGame />}
        {view === "airdraw" && <AirDraw />}

        {isCompact && (
          <button
            className={styles.floatExpandPill}
            onClick={handleExpand}
            title="Expand to Full HUD Window (1240x820)"
          >
            <span className={styles.expandIcon}>⤢</span>
            <span>EXPAND HUD</span>
          </button>
        )}
      </div>
      <ConfirmationModal />
    </div>
  );
}
