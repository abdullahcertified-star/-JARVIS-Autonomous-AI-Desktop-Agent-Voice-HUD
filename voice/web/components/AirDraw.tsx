"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { callPywebview } from "@/lib/bridge";

interface Point {
  x: number; // normalized 0..1
  y: number; // normalized 0..1
}

interface HandPointer {
  gesture: string;
  tip_xy: [number, number];
  pinching?: boolean;
  label?: string;
}

interface CursorState extends Point {
  key: string;
  drawing: boolean;
}

interface Stroke {
  points: Point[];
  color: string;
  size: number;
  erase: boolean;
}

const COLORS = [
  { label: "Cyan", value: "#38bdf8" },
  { label: "Gold", value: "#facc15" },
  { label: "Neon", value: "#4ade80" },
  { label: "Rose", value: "#f472b6" },
  { label: "White", value: "#f8fafc" },
];

const SIZES = [
  { label: "Fine", value: 3 },
  { label: "Med", value: 6 },
  { label: "Bold", value: 11 },
];

export default function AirDraw() {
  const [camActive, setCamActive] = useState(false);
  const [showCam, setShowCam] = useState(true);
  const [mirrorCam, setMirrorCam] = useState(false);
  const [drawEnabled, setDrawEnabled] = useState(true);
  const [drawMode, setDrawMode] = useState<"auto" | "pinch">("auto");
  const [color, setColor] = useState("#38bdf8");
  const [brushSize, setBrushSize] = useState(6);
  const [tool, setTool] = useState<"pen" | "eraser">("pen");
  const [gesture, setGesture] = useState("NONE");
  const [cursors, setCursors] = useState<CursorState[]>([]);
  const [strokeCount, setStrokeCount] = useState(0);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const strokesRef = useRef<Stroke[]>([]);
  const activeHandStrokesRef = useRef<Map<string, Stroke>>(new Map());
  const handMissCountRef = useRef<Map<string, number>>(new Map());
  const activeMouseStrokeRef = useRef<Stroke | null>(null);
  const smoothPtsRef = useRef<Map<string, Point>>(new Map());
  const mirrorRef = useRef(mirrorCam);
  mirrorRef.current = mirrorCam;
  const drawEnabledRef = useRef(drawEnabled);
  drawEnabledRef.current = drawEnabled;
  const drawModeRef = useRef(drawMode);
  drawModeRef.current = drawMode;

  const colorRef = useRef(color);
  colorRef.current = color;
  const sizeRef = useRef(brushSize);
  sizeRef.current = brushSize;
  const toolRef = useRef(tool);
  toolRef.current = tool;

  const redrawCanvas = useCallback(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;

    const w = canvas.width;
    const h = canvas.height;
    ctx.clearRect(0, 0, w, h);

    const allStrokes = [...strokesRef.current];
    activeHandStrokesRef.current.forEach((s) => allStrokes.push(s));
    if (activeMouseStrokeRef.current) allStrokes.push(activeMouseStrokeRef.current);

    for (const s of allStrokes) {
      if (s.points.length === 0) continue;
      ctx.save();
      ctx.lineCap = "round";
      ctx.lineJoin = "round";
      if (s.erase) {
        ctx.globalCompositeOperation = "destination-out";
        ctx.strokeStyle = "rgba(0,0,0,1)";
        ctx.lineWidth = s.size * 3.2;
      } else {
        ctx.globalCompositeOperation = "source-over";
        ctx.strokeStyle = s.color;
        ctx.lineWidth = s.size;
        ctx.shadowColor = s.color;
        ctx.shadowBlur = 10;
      }

      ctx.beginPath();
      const p0 = s.points[0];
      ctx.moveTo(p0.x * w, p0.y * h);
      if (s.points.length === 1) {
        ctx.lineTo(p0.x * w + 0.1, p0.y * h + 0.1);
      } else {
        for (let i = 1; i < s.points.length - 1; i++) {
          const xc = ((s.points[i].x + s.points[i + 1].x) / 2) * w;
          const yc = ((s.points[i].y + s.points[i + 1].y) / 2) * h;
          ctx.quadraticCurveTo(s.points[i].x * w, s.points[i].y * h, xc, yc);
        }
        const last = s.points[s.points.length - 1];
        ctx.lineTo(last.x * w, last.y * h);
      }
      ctx.stroke();
      ctx.restore();
    }
  }, []);

  // Keep canvas resolution synced to container size
  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const syncSize = () => {
      const rect = canvas.getBoundingClientRect();
      const nw = Math.max(320, Math.round(rect.width));
      const nh = Math.max(240, Math.round(rect.height));
      if (canvas.width !== nw || canvas.height !== nh) {
        canvas.width = nw;
        canvas.height = nh;
        redrawCanvas();
      }
    };
    syncSize();
    const ro = new ResizeObserver(syncSize);
    ro.observe(canvas);
    return () => ro.disconnect();
  }, [redrawCanvas]);

  // Enable HD camera & hand tracking (pause face tracking & media gesture actions while drawing)
  useEffect(() => {
    callPywebview("set_vision_options", {
      camera_enabled: true,
      hand_tracking_enabled: true,
      face_tracking_enabled: false,
      preview_hd: true,
      show_tracing: false,
      gesture_actions_enabled: false,
    });
    return () => {
      callPywebview("set_vision_options", {
        face_tracking_enabled: true,
        preview_hd: false,
        show_tracing: true,
        gesture_actions_enabled: true,
      });
    };
  }, []);

  // Poll /vision.status at ~40 Hz via fast local HTTP for smooth 1- or 2-hand air drawing
  useEffect(() => {
    let active = true;
    let inFlight = false;

    const commitHandStroke = (key: string) => {
      const s = activeHandStrokesRef.current.get(key);
      if (s) {
        if (s.points.length > 0) {
          strokesRef.current.push(s);
          setStrokeCount(strokesRef.current.length);
        }
        activeHandStrokesRef.current.delete(key);
      }
      smoothPtsRef.current.delete(key);
    };

    const poll = async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        const resp = await fetch("/vision.status", { cache: "no-store" });
        if (!active || !resp.ok) return;
        const res = await resp.json();
        setCamActive(Boolean(res?.camera_active));

        const st = res?.status;
        if (!st) return;
        const g: string = st.gesture || "NONE";
        setGesture(g);

        const rawPointers: HandPointer[] = Array.isArray(st.hand_pointers) && st.hand_pointers.length > 0
          ? st.hand_pointers
          : Array.isArray(st.pointing_tip_xy)
            ? [{ gesture: g, tip_xy: st.pointing_tip_xy, pinching: g === "PINCH", label: "H0" }]
            : [];

        const seenKeys = new Set<string>();
        const nextCursors: CursorState[] = [];
        let needsRedraw = false;

        rawPointers.forEach((ptr, idx) => {
          if (!Array.isArray(ptr.tip_xy) || ptr.tip_xy.length < 2) return;
          const key = ptr.label || `H${idx}`;
          seenKeys.add(key);

          const rawX = Math.max(0, Math.min(1, Number(ptr.tip_xy[0])));
          const rawPt: Point = {
            x: mirrorRef.current ? 1 - rawX : rawX,
            y: Math.max(0, Math.min(1, Number(ptr.tip_xy[1]))),
          };
          const prev = smoothPtsRef.current.get(key);
          let smoothed = rawPt;
          if (prev) {
            const delta = Math.hypot(rawPt.x - prev.x, rawPt.y - prev.y);
            if (delta < 0.0025) {
              smoothed = prev;
            } else {
              const alpha = delta > 0.03 ? 0.62 : 0.28;
              smoothed = {
                x: prev.x * (1 - alpha) + rawPt.x * alpha,
                y: prev.y * (1 - alpha) + rawPt.y * alpha,
              };
            }
          }
          smoothPtsRef.current.set(key, smoothed);

          const wantsDraw =
            drawModeRef.current === "pinch"
              ? Boolean(ptr.pinching)
              : Boolean(ptr.pinching) || ptr.gesture === "POINTING" || ptr.gesture === "PEACE";
          const isPtrDrawing = drawEnabledRef.current && wantsDraw;
          nextCursors.push({ ...smoothed, key, drawing: isPtrDrawing });

          if (isPtrDrawing) {
            handMissCountRef.current.set(key, 0);
            let stroke = activeHandStrokesRef.current.get(key);
            if (!stroke) {
              stroke = {
                points: [smoothed],
                color: colorRef.current,
                size: sizeRef.current,
                erase: toolRef.current === "eraser",
              };
              activeHandStrokesRef.current.set(key, stroke);
              needsRedraw = true;
            } else {
              const last = stroke.points[stroke.points.length - 1];
              const stepDist = Math.hypot(smoothed.x - last.x, smoothed.y - last.y);
              if (stepDist > 0.08) {
                commitHandStroke(key);
                activeHandStrokesRef.current.set(key, {
                  points: [smoothed],
                  color: colorRef.current,
                  size: sizeRef.current,
                  erase: toolRef.current === "eraser",
                });
                needsRedraw = true;
              } else if (stepDist >= 0.0025) {
                stroke.points.push(smoothed);
                needsRedraw = true;
              }
            }
          } else if (!drawEnabledRef.current || ptr.gesture === "OPEN_PALM" || ptr.gesture === "FIST" || drawModeRef.current === "pinch") {
            handMissCountRef.current.set(key, 0);
            if (activeHandStrokesRef.current.has(key)) {
              commitHandStroke(key);
              needsRedraw = true;
            }
          } else {
            const misses = (handMissCountRef.current.get(key) ?? 0) + 1;
            handMissCountRef.current.set(key, misses);
            if (misses >= 3 && activeHandStrokesRef.current.has(key)) {
              commitHandStroke(key);
              needsRedraw = true;
            }
          }
        });

        // Commit any hands that left the frame (with brief grace period)
        for (const existingKey of Array.from(activeHandStrokesRef.current.keys())) {
          if (!seenKeys.has(existingKey)) {
            const misses = (handMissCountRef.current.get(existingKey) ?? 0) + 1;
            handMissCountRef.current.set(existingKey, misses);
            if (misses >= 3) {
              commitHandStroke(existingKey);
              handMissCountRef.current.delete(existingKey);
              needsRedraw = true;
            }
          }
        }
        for (const existingKey of Array.from(smoothPtsRef.current.keys())) {
          if (!seenKeys.has(existingKey)) {
            smoothPtsRef.current.delete(existingKey);
          }
        }

        setCursors(nextCursors);
        if (needsRedraw) redrawCanvas();
      } catch {
        // Ignore transient fetch errors during startup/shutdown
      } finally {
        inFlight = false;
      }
    };

    poll();
    const id = setInterval(poll, 25);
    return () => {
      active = false;
      clearInterval(id);
    };
  }, [redrawCanvas]);

  const getNormFromPointer = (e: React.PointerEvent<HTMLCanvasElement>): Point => {
    const rect = e.currentTarget.getBoundingClientRect();
    return {
      x: Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width)),
      y: Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height)),
    };
  };

  const onPointerDown = (e: React.PointerEvent<HTMLCanvasElement>) => {
    e.stopPropagation();
    e.preventDefault();
    if (!drawEnabledRef.current) return;
    e.currentTarget.setPointerCapture(e.pointerId);
    const pt = getNormFromPointer(e);
    activeMouseStrokeRef.current = {
      points: [pt],
      color,
      size: brushSize,
      erase: tool === "eraser",
    };
    redrawCanvas();
  };

  const onPointerMove = (e: React.PointerEvent<HTMLCanvasElement>) => {
    e.stopPropagation();
    if (!activeMouseStrokeRef.current) return;
    const pt = getNormFromPointer(e);
    activeMouseStrokeRef.current.points.push(pt);
    redrawCanvas();
  };

  const onPointerUp = () => {
    if (activeMouseStrokeRef.current) {
      if (activeMouseStrokeRef.current.points.length > 0) {
        strokesRef.current.push(activeMouseStrokeRef.current);
        setStrokeCount(strokesRef.current.length);
      }
      activeMouseStrokeRef.current = null;
      redrawCanvas();
    }
  };

  const handleUndo = () => {
    strokesRef.current.pop();
    setStrokeCount(strokesRef.current.length);
    redrawCanvas();
  };

  const handleClear = () => {
    strokesRef.current = [];
    activeHandStrokesRef.current.clear();
    activeMouseStrokeRef.current = null;
    setStrokeCount(0);
    redrawCanvas();
  };

  const handleSavePng = () => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    const out = document.createElement("canvas");
    out.width = canvas.width;
    out.height = canvas.height;
    const ctx = out.getContext("2d");
    if (!ctx) return;
    ctx.fillStyle = "#040812";
    ctx.fillRect(0, 0, out.width, out.height);
    ctx.drawImage(canvas, 0, 0);
    const a = document.createElement("a");
    a.href = out.toDataURL("image/png");
    a.download = `jarvis-airdraw-${Date.now()}.png`;
    a.click();
  };

  const isDrawing = drawEnabled && cursors.some((c) => c.drawing);

  return (
    <div
      style={{
        display: "flex",
        flexDirection: "column",
        width: "100%",
        flex: 1,
        minWidth: 0,
        height: "100%",
        padding: "10px 14px 12px",
        gap: "10px",
        boxSizing: "border-box",
      }}
    >
      {/* Top Controls Bar */}
      <div
        style={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          flexWrap: "wrap",
          gap: "8px",
          background: "rgba(6, 15, 28, 0.85)",
          border: "1px solid rgba(56, 189, 248, 0.25)",
          borderRadius: "10px",
          padding: "8px 12px",
          fontFamily: "monospace",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "10px", flexWrap: "wrap" }}>
          <span style={{ color: "#9be7ff", fontWeight: 700, fontSize: "13px", letterSpacing: "0.08em" }}>
            AIR DRAW
          </span>
          <span
            style={{
              fontSize: "11px",
              padding: "2px 8px",
              borderRadius: "999px",
              border: `1px solid ${isDrawing ? "rgba(74, 222, 128, 0.65)" : "rgba(148, 163, 184, 0.4)"}`,
              color: isDrawing ? "#4ade80" : "#cbd5e1",
              background: isDrawing ? "rgba(22, 101, 52, 0.35)" : "rgba(15, 23, 42, 0.6)",
            }}
          >
            {isDrawing ? "● DRAWING (POINT)" : gesture === "PEACE" ? "◌ PEN UP (PEACE)" : `◌ ${gesture}`}
          </span>
        </div>

        {/* Colors */}
        <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
          {COLORS.map((c) => (
            <button
              key={c.value}
              title={c.label}
              onClick={() => {
                setColor(c.value);
                setTool("pen");
              }}
              style={{
                width: "20px",
                height: "20px",
                borderRadius: "999px",
                background: c.value,
                border: color === c.value && tool === "pen" ? "2px solid #ffffff" : "1px solid rgba(255,255,255,0.3)",
                boxShadow: color === c.value && tool === "pen" ? `0 0 10px ${c.value}` : "none",
                cursor: "pointer",
              }}
            />
          ))}
        </div>

        {/* Brush Sizes */}
        <div style={{ display: "flex", alignItems: "center", gap: "4px" }}>
          {SIZES.map((s) => (
            <button
              key={s.label}
              onClick={() => setBrushSize(s.value)}
              style={{
                fontSize: "11px",
                padding: "3px 8px",
                borderRadius: "6px",
                border: `1px solid ${brushSize === s.value ? "rgba(56,189,248,0.8)" : "rgba(148,163,184,0.3)"}`,
                background: brushSize === s.value ? "rgba(14,116,144,0.45)" : "rgba(15,23,42,0.6)",
                color: "#e2e8f0",
                cursor: "pointer",
              }}
            >
              {s.label}
            </button>
          ))}
        </div>

        {/* Tools & Actions */}
        <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
          <button
            onClick={() => setDrawEnabled((v) => !v)}
            style={{
              fontSize: "11px",
              padding: "4px 10px",
              borderRadius: "6px",
              border: `1px solid ${drawEnabled ? "rgba(74,222,128,0.75)" : "rgba(248,113,113,0.6)"}`,
              background: drawEnabled ? "rgba(20,83,45,0.5)" : "rgba(127,29,29,0.4)",
              color: drawEnabled ? "#bbf7d0" : "#fecaca",
              cursor: "pointer",
            }}
          >
            {drawEnabled ? "DRAW: ON" : "DRAW: OFF"}
          </button>

          <button
            onClick={() => setDrawMode((m) => (m === "auto" ? "pinch" : "auto"))}
            title="AUTO: Point / 2-Finger / Pinch | PINCH: Draw only when pinching thumb & index"
            style={{
              fontSize: "11px",
              padding: "4px 10px",
              borderRadius: "6px",
              border: "1px solid rgba(56,189,248,0.4)",
              background: drawMode === "pinch" ? "rgba(14,116,144,0.45)" : "rgba(15,23,42,0.7)",
              color: "#e2e8f0",
              cursor: "pointer",
            }}
          >
            {drawMode === "pinch" ? "MODE: PINCH" : "MODE: AUTO"}
          </button>

          <button
            onClick={() => setTool((t) => (t === "pen" ? "eraser" : "pen"))}
            style={{
              fontSize: "11px",
              padding: "4px 10px",
              borderRadius: "6px",
              border: `1px solid ${tool === "eraser" ? "rgba(244,114,182,0.8)" : "rgba(56,189,248,0.4)"}`,
              background: tool === "eraser" ? "rgba(157,23,77,0.45)" : "rgba(15,23,42,0.7)",
              color: "#f8fafc",
              cursor: "pointer",
            }}
          >
            {tool === "eraser" ? "ERASER ON" : "PEN"}
          </button>

          <button
            onClick={() => setShowCam((v) => !v)}
            style={{
              fontSize: "11px",
              padding: "4px 10px",
              borderRadius: "6px",
              border: "1px solid rgba(56,189,248,0.4)",
              background: showCam ? "rgba(14,116,144,0.4)" : "rgba(15,23,42,0.7)",
              color: "#e2e8f0",
              cursor: "pointer",
            }}
          >
            {showCam ? "CAM BG: ON" : "BOARD: DARK"}
          </button>

          <button
            onClick={() => setMirrorCam((v) => !v)}
            style={{
              fontSize: "11px",
              padding: "4px 10px",
              borderRadius: "6px",
              border: `1px solid ${mirrorCam ? "rgba(56,189,248,0.8)" : "rgba(148,163,184,0.35)"}`,
              background: mirrorCam ? "rgba(14,116,144,0.45)" : "rgba(15,23,42,0.7)",
              color: "#e2e8f0",
              cursor: "pointer",
            }}
          >
            {mirrorCam ? "MIRROR: ON" : "MIRROR: OFF"}
          </button>

          <button
            onClick={handleUndo}
            disabled={strokeCount === 0}
            style={{
              fontSize: "11px",
              padding: "4px 10px",
              borderRadius: "6px",
              border: "1px solid rgba(148,163,184,0.35)",
              background: "rgba(15,23,42,0.7)",
              color: strokeCount === 0 ? "#64748b" : "#e2e8f0",
              cursor: strokeCount === 0 ? "default" : "pointer",
            }}
          >
            UNDO
          </button>

          <button
            onClick={handleClear}
            style={{
              fontSize: "11px",
              padding: "4px 10px",
              borderRadius: "6px",
              border: "1px solid rgba(248,113,113,0.45)",
              background: "rgba(127,29,29,0.35)",
              color: "#fecaca",
              cursor: "pointer",
            }}
          >
            CLEAR
          </button>

          <button
            onClick={handleSavePng}
            style={{
              fontSize: "11px",
              padding: "4px 10px",
              borderRadius: "6px",
              border: "1px solid rgba(74,222,128,0.5)",
              background: "rgba(20,83,45,0.45)",
              color: "#bbf7d0",
              cursor: "pointer",
            }}
          >
            SAVE PNG
          </button>
        </div>
      </div>

      {/* Canvas + Live Camera Stage */}
      <div
        style={{
          position: "relative",
          flex: 1,
          borderRadius: "12px",
          overflow: "hidden",
          border: "1px solid rgba(56, 189, 248, 0.3)",
          background: showCam
            ? "#030712"
            : "radial-gradient(circle at center, #0c192c 0%, #030712 100%)",
        }}
      >
        {showCam && camActive && (
          <img
            src="/vision.mjpeg"
            alt="Air Draw Live Camera"
            style={{
              position: "absolute",
              inset: 0,
              width: "100%",
              height: "100%",
              objectFit: "fill",
              transform: mirrorCam ? "scaleX(-1)" : "none",
              opacity: 0.85,
              pointerEvents: "none",
            }}
          />
        )}

        <canvas
          ref={canvasRef}
          onMouseDown={(e) => e.stopPropagation()}
          onPointerDown={onPointerDown}
          onPointerMove={onPointerMove}
          onPointerUp={onPointerUp}
          onPointerCancel={onPointerUp}
          style={{
            position: "absolute",
            inset: 0,
            width: "100%",
            height: "100%",
            cursor: drawEnabled ? "crosshair" : "default",
            touchAction: "none",
          }}
        />

        {/* Live Hand Fingertip Cursors (supports 1 or 2 hands) */}
        {cursors.map((c) => (
          <div
            key={c.key}
            style={{
              position: "absolute",
              left: `${c.x * 100}%`,
              top: `${c.y * 100}%`,
              transform: "translate(-50%, -50%)",
              width: c.drawing ? `${Math.max(14, brushSize * 2)}px` : "18px",
              height: c.drawing ? `${Math.max(14, brushSize * 2)}px` : "18px",
              borderRadius: "999px",
              border: `2px solid ${tool === "eraser" ? "#f472b6" : color}`,
              background: c.drawing ? `${tool === "eraser" ? "#f472b6" : color}44` : "transparent",
              boxShadow: `0 0 14px ${tool === "eraser" ? "#f472b6" : color}`,
              pointerEvents: "none",
            }}
          />
        ))}

        {/* Gesture Legend Overlay */}
        <div
          style={{
            position: "absolute",
            left: "12px",
            bottom: "10px",
            padding: "5px 10px",
            borderRadius: "8px",
            background: "rgba(2, 6, 23, 0.72)",
            border: "1px solid rgba(56, 189, 248, 0.25)",
            fontFamily: "monospace",
            fontSize: "11px",
            color: "#cbd5e1",
            pointerEvents: "none",
          }}
        >
          {drawMode === "pinch"
            ? "🤏 PINCH (Thumb+Index): Draw | Open Fingers: Lift Pen | Mouse: Draw"
            : "☝️/✌️/🤏 Point, 2-Finger or Pinch: Draw | 🖐 Open Palm / ✊ Fist: Lift Pen | Mouse: Draw"}
        </div>
      </div>
    </div>
  );
}
