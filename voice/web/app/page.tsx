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
  const vision = useJarvisStore((s) => s.vision);
  const [isCompact, setIsCompact] = useState(false);
  const [camExpanded, setCamExpanded] = useState(false);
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
            {!camExpanded && vision.camera_active && (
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

            <div
              style={
                camExpanded
                  ? {
                      position: "fixed",
                      inset: "48px 10px 10px 10px",
                      background: "#040810",
                      border: "1px solid rgba(95, 214, 255, 0.35)",
                      borderRadius: "10px",
                      overflow: "hidden",
                      zIndex: 40,
                      display: "flex",
                      flexDirection: "column",
                    }
                  : {
                      position: "absolute",
                      right: "18px",
                      bottom: "18px",
                      width: "268px",
                      background: "rgba(8, 15, 26, 0.85)",
                      border: "1px solid rgba(95, 214, 255, 0.28)",
                      borderRadius: "12px",
                      padding: "10px",
                      backdropFilter: "blur(10px)",
                      zIndex: 20,
                    }
              }
            >
              {camExpanded ? (
                <div style={{ position: "relative", width: "100%", height: "100%", flex: 1 }}>
                  {visionOpts.camera_enabled ? (
                    <img
                      src="/vision.mjpeg"
                      alt="JARVIS Camera"
                      style={{
                        position: "absolute",
                        inset: 0,
                        width: "100%",
                        height: "100%",
                        objectFit: "cover",
                        background: "#040810",
                      }}
                    />
                  ) : (
                    <div
                      style={{
                        position: "absolute",
                        inset: 0,
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "center",
                        color: "#64748b",
                        fontSize: "12px",
                        fontFamily: "monospace",
                      }}
                    >
                      Camera Off
                    </div>
                  )}

                  <div
                    style={{
                      position: "relative",
                      zIndex: 2,
                      display: "flex",
                      alignItems: "center",
                      justifyContent: "space-between",
                      gap: "8px",
                      padding: "7px 12px",
                      margin: "8px 10px 0 10px",
                      borderRadius: "8px",
                      background: "rgba(6, 14, 26, 0.78)",
                      border: "1px solid rgba(95, 214, 255, 0.3)",
                      backdropFilter: "blur(8px)",
                      flexWrap: "wrap",
                    }}
                  >
                    <div style={{ display: "flex", alignItems: "center", gap: "8px" }}>
                      <span style={{ fontSize: "11px", fontFamily: "monospace", color: "#9be7ff", letterSpacing: "0.08em", fontWeight: 700 }}>
                        VISION CAM
                      </span>
                      {vision.camera_active && (
                        <span
                          style={{
                            fontSize: "10px",
                            fontFamily: "monospace",
                            color: "#7dffcc",
                            padding: "2px 8px",
                            borderRadius: "999px",
                            background: "rgba(10, 22, 38, 0.85)",
                            border: "1px solid rgba(95, 214, 255, 0.28)",
                          }}
                        >
                          GAZE: {vision.gaze} · EXPR: {vision.expression} · HAND: {vision.gesture}
                          {vision.movement !== "STILL" ? ` (${vision.movement})` : ""}
                        </span>
                      )}
                    </div>

                    <div style={{ display: "flex", alignItems: "center", gap: "5px", flexWrap: "wrap" }}>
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
                            fontSize: "10px",
                            fontFamily: "monospace",
                            padding: "3px 8px",
                            borderRadius: "6px",
                            border: `1px solid ${visionOpts[k] ? "rgba(95,214,255,0.5)" : "rgba(148,163,184,0.25)"}`,
                            background: visionOpts[k] ? "rgba(95, 214, 255, 0.18)" : "rgba(15, 23, 42, 0.7)",
                            color: visionOpts[k] ? "#e0f7ff" : "#94a3b8",
                            cursor: "pointer",
                          }}
                        >
                          {lbl}: {visionOpts[k] ? "ON" : "OFF"}
                        </button>
                      ))}
                      <button
                        onClick={() => {
                          setCamExpanded(false);
                          callPywebview("set_vision_options", { preview_hd: false });
                        }}
                        title="Shrink Camera Window"
                        style={{
                          fontSize: "11px",
                          fontFamily: "monospace",
                          padding: "3px 8px",
                          borderRadius: "6px",
                          border: "1px solid rgba(95,214,255,0.4)",
                          background: "rgba(15, 23, 42, 0.78)",
                          color: "#9be7ff",
                          cursor: "pointer",
                        }}
                      >
                        ⤡
                      </button>
                      <button
                        onClick={() => toggleVisionOpt("camera_enabled")}
                        style={{
                          fontSize: "10px",
                          fontFamily: "monospace",
                          padding: "3px 9px",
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
                </div>
              ) : (
                <>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "6px", gap: "6px" }}>
                    <span style={{ fontSize: "11px", fontFamily: "monospace", color: "#9be7ff", letterSpacing: "0.08em" }}>
                      VISION CAM
                    </span>
                    <div style={{ display: "flex", alignItems: "center", gap: "5px" }}>
                      <button
                        onClick={() => {
                          setCamExpanded(true);
                          callPywebview("set_vision_options", { preview_hd: true });
                        }}
                        title="Expand Camera Window"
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
                        ⤢
                      </button>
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
                        height: "140px",
                        objectFit: "contain",
                        background: "#040810",
                        borderRadius: "8px",
                        marginBottom: "8px",
                      }}
                    />
                  ) : (
                    <div
                      style={{
                        width: "100%",
                        height: "90px",
                        borderRadius: "8px",
                        background: "rgba(4, 9, 16, 0.8)",
                        border: "1px dashed rgba(95, 214, 255, 0.2)",
                        display: "flex",
                        alignItems: "center",
                        justifyContent: "center",
                        color: "#64748b",
                        fontSize: "11px",
                        fontFamily: "monospace",
                        marginBottom: "8px",
                      }}
                    >
                      {visionOpts.camera_enabled ? "Connecting camera..." : "Camera Off"}
                    </div>
                  )}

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
                          flex: "1 1 45%",
                          fontSize: "10px",
                          fontFamily: "monospace",
                          padding: "4px 6px",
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
                </>
              )}
            </div>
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
