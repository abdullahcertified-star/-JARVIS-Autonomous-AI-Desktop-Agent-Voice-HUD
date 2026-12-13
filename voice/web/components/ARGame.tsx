"use client";

import { useEffect, useRef, useState } from "react";
import { callPywebview } from "@/lib/bridge";

interface Zone {
  cx: number;
  cy: number;
  edge_density: number;
  kind: string;
}

interface Obstacle {
  x: number;
  y: number;
  w: number;
  h: number;
}

interface TargetDrone {
  id: number;
  x: number;
  y: number;
  radius: number;
  points: number;
}

export default function ARGame() {
  const [frame, setFrame] = useState<string>("");
  const [camActive, setCamActive] = useState(false);
  const [mirrorCam, setMirrorCam] = useState(false);
  const [scanning, setScanning] = useState(false);
  const [zones, setZones] = useState<Zone[]>([]);
  const [obstacles, setObstacles] = useState<Obstacle[]>([]);
  const [scanMsg, setScanMsg] = useState("Click SCAN ROOM to map your real room into the AR arena.");
  const [playing, setPlaying] = useState(false);
  const [score, setScore] = useState(0);
  const [combo, setCombo] = useState(1);
  const [timeLeft, setTimeLeft] = useState(45);
  const [targets, setTargets] = useState<TargetDrone[]>([]);
  const [aim, setAim] = useState<[number, number] | null>(null);
  const [gesture, setGesture] = useState("NONE");

  const nextIdRef = useRef(1);
  const lastFireRef = useRef(0);
  const zonesRef = useRef<Zone[]>([]);
  zonesRef.current = zones;
  const targetsRef = useRef<TargetDrone[]>([]);
  targetsRef.current = targets;

  // Turn on HD camera preview when entering AR Game
  useEffect(() => {
    callPywebview("set_vision_options", {
      camera_enabled: true,
      hand_tracking_enabled: true,
      preview_hd: true,
      show_tracing: false,
    });
    return () => {
      callPywebview("set_vision_options", { preview_hd: false, show_tracing: true });
    };
  }, []);

  // Poll camera + hand pointing coordinates
  useEffect(() => {
    let active = true;
    const poll = async () => {
      const res = await callPywebview<{ success: boolean; frame: string; options: any; status?: any }>("get_vision_frame");
      if (!active || !res) return;
      setCamActive(Boolean(res.options?.camera_enabled));
      if (typeof res.options?.camera_mirror === "boolean") {
        setMirrorCam(res.options.camera_mirror);
      }
      if (res.frame) setFrame(res.frame);
      if (res.status) {
        setGesture(res.status.gesture || "NONE");
        if (Array.isArray(res.status.pointing_tip_xy)) {
          setAim([res.status.pointing_tip_xy[0], res.status.pointing_tip_xy[1]]);
        }
      }
    };
    poll();
    const id = setInterval(poll, 90);
    return () => {
      active = false;
      clearInterval(id);
    };
  }, []);

  const spawnTarget = () => {
    const zList = zonesRef.current;
    let x = 0.2 + Math.random() * 0.6;
    let y = 0.2 + Math.random() * 0.6;
    if (zList.length > 0) {
      const pick = zList[Math.floor(Math.random() * Math.min(zList.length, 8))];
      x = Math.min(0.88, Math.max(0.12, pick.cx + (Math.random() - 0.5) * 0.14));
      y = Math.min(0.85, Math.max(0.15, pick.cy + (Math.random() - 0.5) * 0.14));
    }
    setTargets((prev) => [
      ...prev.slice(-3),
      { id: nextIdRef.current++, x, y, radius: 0.065, points: 100 },
    ]);
  };

  // Game countdown & target spawner
  useEffect(() => {
    if (!playing) return;
    const timerId = setInterval(() => {
      setTimeLeft((t) => {
        if (t <= 1) {
          setPlaying(false);
          return 0;
        }
        return t - 1;
      });
    }, 1000);
    const spawnId = setInterval(spawnTarget, 1300);
    return () => {
      clearInterval(timerId);
      clearInterval(spawnId);
    };
  }, [playing]);

  const fireAt = (fx: number, fy: number) => {
    const now = Date.now();
    if (now - lastFireRef.current < 260) return;
    lastFireRef.current = now;

    const currentTargets = targetsRef.current;
    const hitIdx = currentTargets.findIndex((t) => Math.hypot(t.x - fx, t.y - fy) <= t.radius * 1.35);
    if (hitIdx === -1) {
      setCombo(1);
      return;
    }
    const hit = currentTargets[hitIdx];
    setScore((s) => s + hit.points * combo);
    setCombo((c) => Math.min(8, c + 1));
    setTargets((prev) => prev.filter((t) => t.id !== hit.id));
  };

  // Trigger shot on PINCH or FIST while pointing/aiming
  useEffect(() => {
    if (!playing || !aim) return;
    if (gesture === "PINCH" || gesture === "FIST") {
      fireAt(aim[0], aim[1]);
    }
  }, [gesture, aim, playing]);

  const handleScanRoom = async () => {
    setScanning(true);
    setScanMsg("Scanning room surfaces & spatial zones...");
    const res = await callPywebview<{ success: boolean; open_zones: Zone[]; obstacles: Obstacle[]; message: string }>("scan_room");
    setTimeout(() => {
      setScanning(false);
      if (res?.success) {
        setZones(res.open_zones || []);
        setObstacles(res.obstacles || []);
        setScanMsg(res.message || "Room mapped!");
      } else {
        setScanMsg(res?.message || "Enable camera first to scan room.");
      }
    }, 900);
  };

  const handleStartGame = () => {
    setScore(0);
    setCombo(1);
    setTimeLeft(45);
    setTargets([]);
    setPlaying(true);
    spawnTarget();
  };

  return (
    <div style={{ position: "relative", width: "100%", height: "100%", background: "#040810", overflow: "hidden" }}>
      {camActive ? (
        <img
          src="/vision.mjpeg"
          alt="AR Room"
          style={{ width: "100%", height: "100%", objectFit: "cover", opacity: 0.92 }}
        />
      ) : (
        <div style={{ display: "flex", height: "100%", alignItems: "center", justifyContent: "center", color: "#64748b", fontFamily: "monospace" }}>
          {camActive ? "Connecting phone camera stream..." : "Camera off — waiting for stream..."}
        </div>
      )}

      {/* Scanned room obstacle wireframes & spawn grid */}
      <div
        onClick={(e) => {
          if (!playing) return;
          const rect = e.currentTarget.getBoundingClientRect();
          const nx = (e.clientX - rect.left) / rect.width;
          const ny = (e.clientY - rect.top) / rect.height;
          setAim([nx, ny]);
          fireAt(nx, ny);
        }}
        style={{ position: "absolute", inset: 0, cursor: playing ? "crosshair" : "default" }}
      >
        {scanning && (
          <div
            style={{
              position: "absolute",
              inset: 0,
              background: "linear-gradient(180deg, rgba(0,255,200,0.06) 0%, rgba(0,220,255,0.22) 50%, rgba(0,255,200,0.06) 100%)",
              border: "2px solid rgba(0, 240, 255, 0.65)",
            }}
          />
        )}

        {obstacles.map((ob, i) => (
          <div
            key={`ob-${i}`}
            style={{
              position: "absolute",
              left: `${ob.x * 100}%`,
              top: `${ob.y * 100}%`,
              width: `${ob.w * 100}%`,
              height: `${ob.h * 100}%`,
              border: "1px dashed rgba(95, 214, 255, 0.45)",
              background: "rgba(95, 214, 255, 0.04)",
              pointerEvents: "none",
            }}
          />
        ))}

        {playing &&
          targets.map((t) => (
            <div
              key={t.id}
              style={{
                position: "absolute",
                left: `${t.x * 100}%`,
                top: `${t.y * 100}%`,
                transform: "translate(-50%, -50%)",
                width: "68px",
                height: "68px",
                borderRadius: "50%",
                border: "3px solid #ff9d2e",
                background: "radial-gradient(circle, rgba(255,157,46,0.55) 0%, rgba(255,60,60,0.18) 70%, transparent 100%)",
                boxShadow: "0 0 22px rgba(255, 157, 46, 0.85)",
                display: "flex",
                alignItems: "center",
                justifyContent: "center",
                color: "#fff",
                fontFamily: "monospace",
                fontSize: "11px",
                fontWeight: 700,
                pointerEvents: "none",
              }}
            >
              +{t.points * combo}
            </div>
          ))}

        {aim && (
          <div
            style={{
              position: "absolute",
              left: `${aim[0] * 100}%`,
              top: `${aim[1] * 100}%`,
              transform: "translate(-50%, -50%)",
              width: "34px",
              height: "34px",
              borderRadius: "50%",
              border: "2px solid #00ffc8",
              boxShadow: "0 0 14px #00ffc8",
              pointerEvents: "none",
            }}
          />
        )}
      </div>

      {/* Top HUD Controls */}
      <div
        style={{
          position: "absolute",
          top: "14px",
          left: "14px",
          right: "14px",
          display: "flex",
          justifyContent: "space-between",
          alignItems: "center",
          gap: "12px",
          background: "rgba(6, 12, 22, 0.82)",
          border: "1px solid rgba(95, 214, 255, 0.35)",
          borderRadius: "10px",
          padding: "8px 14px",
          fontFamily: "monospace",
          color: "#e2f5ff",
        }}
      >
        <div style={{ fontSize: "12px" }}>
          <strong style={{ color: "#5fd6ff" }}>AR ROOM ARENA</strong> · {scanMsg}
        </div>
        <div style={{ display: "flex", alignItems: "center", gap: "10px", fontSize: "12px" }}>
          <span>SCORE: <b>{score}</b></span>
          <span>COMBO: <b>x{combo}</b></span>
          <span>TIME: <b>{timeLeft}s</b></span>
          <button
            onClick={() => {
              const next = !mirrorCam;
              setMirrorCam(next);
              callPywebview("set_vision_options", { camera_mirror: next });
            }}
            style={{
              padding: "5px 10px",
              borderRadius: "6px",
              border: `1px solid ${mirrorCam ? "rgba(56,189,248,0.8)" : "rgba(148,163,184,0.35)"}`,
              background: mirrorCam ? "rgba(14,116,144,0.45)" : "rgba(15,23,42,0.7)",
              color: "#e2e8f0",
              cursor: "pointer",
              fontFamily: "monospace",
            }}
          >
            {mirrorCam ? "MIRROR: ON" : "MIRROR: OFF"}
          </button>
          <button
            onClick={handleScanRoom}
            style={{
              padding: "5px 10px",
              borderRadius: "6px",
              border: "1px solid #5fd6ff",
              background: "rgba(95, 214, 255, 0.16)",
              color: "#9be7ff",
              cursor: "pointer",
              fontFamily: "monospace",
            }}
          >
            {scanning ? "SCANNING..." : "SCAN ROOM"}
          </button>
          <button
            onClick={() => (playing ? setPlaying(false) : handleStartGame())}
            style={{
              padding: "5px 12px",
              borderRadius: "6px",
              border: "1px solid #ffb347",
              background: playing ? "rgba(255, 70, 70, 0.25)" : "rgba(255, 179, 71, 0.22)",
              color: playing ? "#ff9b9b" : "#ffd28a",
              cursor: "pointer",
              fontFamily: "monospace",
            }}
          >
            {playing ? "STOP" : "START GAME"}
          </button>
        </div>
      </div>

      <div
        style={{
          position: "absolute",
          bottom: "12px",
          left: "14px",
          background: "rgba(6, 12, 22, 0.78)",
          border: "1px solid rgba(95, 214, 255, 0.25)",
          borderRadius: "8px",
          padding: "5px 10px",
          fontSize: "11px",
          fontFamily: "monospace",
          color: "#9be7ff",
        }}
      >
        AIM: Point Finger / Mouse · FIRE: Pinch / Fist / Click · HAND: {gesture}
      </div>
    </div>
  );
}
