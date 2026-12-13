"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { callPywebview } from "@/lib/bridge";

interface Point {
  x: number; // normalized 0..1
  y: number; // normalized 0..1
}

type FingerName = "thumb" | "index" | "middle" | "ring" | "pinky";
type FingerRule = "any" | "1" | "2" | "3" | "4" | "pinch";

interface HandPointer {
  gesture: string;
  tip_xy: [number, number];
  palm_xy?: [number, number];
  palm_size?: number;
  pinching?: boolean;
  finger_count?: number;
  fingers?: Partial<Record<FingerName, boolean>>;
  finger_tips?: Partial<Record<FingerName, [number, number]>>;
  label?: string;
}

interface CursorState extends Point {
  key: string;
  drawing: boolean;
  erasing?: boolean;
  eraserPx?: number;
}

type BrushStyle = "neon" | "marker" | "rainbow";
type ShapeKind = "free" | "line" | "rect" | "circle" | "zigzag" | "dashed";

interface Stroke {
  points: Point[];
  color: string;
  size: number;
  erase: boolean;
  eraserPx?: number;
  style?: BrushStyle;
  shape?: ShapeKind;
}

class OneEuroAxis {
  private xPrev: number | null = null;
  private dxPrev = 0;
  private tPrev = 0;

  filter(x: number, tSec: number, minCutoff = 1.8, beta = 8.0, dCutoff = 1.0): number {
    if (this.xPrev === null) {
      this.xPrev = x;
      this.tPrev = tSec;
      return x;
    }
    const dt = Math.max(1e-3, Math.min(0.2, tSec - this.tPrev));
    this.tPrev = tSec;
    const alpha = (cutoff: number) => {
      const tau = 1.0 / (2 * Math.PI * cutoff);
      return 1.0 / (1.0 + tau / dt);
    };
    const dx = (x - this.xPrev) / dt;
    const aD = alpha(dCutoff);
    const dxHat = aD * dx + (1 - aD) * this.dxPrev;
    this.dxPrev = dxHat;
    const cutoff = minCutoff + beta * Math.abs(dxHat);
    const aX = alpha(cutoff);
    const xHat = aX * x + (1 - aX) * this.xPrev;
    this.xPrev = xHat;
    return xHat;
  }
}

function smoothChaikin(pts: Point[], iterations = 2): Point[] {
  if (pts.length < 3) return pts;
  let curr = pts;
  for (let it = 0; it < iterations; it++) {
    const next: Point[] = [curr[0]];
    for (let i = 0; i < curr.length - 1; i++) {
      const p0 = curr[i];
      const p1 = curr[i + 1];
      next.push({ x: p0.x * 0.75 + p1.x * 0.25, y: p0.y * 0.75 + p1.y * 0.25 });
      next.push({ x: p0.x * 0.25 + p1.x * 0.75, y: p0.y * 0.25 + p1.y * 0.75 });
    }
    next.push(curr[curr.length - 1]);
    curr = next;
  }
  return curr;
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
  const [fingerRule, setFingerRule] = useState<FingerRule>("any");
  const [enabledFingers, setEnabledFingers] = useState<Record<FingerName, boolean>>({
    thumb: false,
    index: true,
    middle: true,
    ring: true,
    pinky: true,
  });
  const [multiTip, setMultiTip] = useState(false);
  const [palmErase, setPalmErase] = useState(true);
  const [showFingerMenu, setShowFingerMenu] = useState(false);
  const [brushStyle, setBrushStyle] = useState<BrushStyle>("neon");
  const [shapeKind, setShapeKind] = useState<ShapeKind>("free");
  const [color, setColor] = useState("#38bdf8");
  const [brushSize, setBrushSize] = useState(6);
  const [tool, setTool] = useState<"pen" | "eraser">("pen");
  const [gesture, setGesture] = useState("NONE");
  const [cursors, setCursors] = useState<CursorState[]>([]);
  const [strokeCount, setStrokeCount] = useState(0);

  const canvasRef = useRef<HTMLCanvasElement | null>(null);
  const strokesRef = useRef<Stroke[]>([]);
  const activeHandStrokesRef = useRef<Map<string, Stroke>>(new Map());
  const handDrawHitsRef = useRef<Map<string, number>>(new Map());
  const handMissCountRef = useRef<Map<string, number>>(new Map());
  const activeMouseStrokeRef = useRef<Stroke | null>(null);
  const euroFiltersRef = useRef<Map<string, { fx: OneEuroAxis; fy: OneEuroAxis; last?: Point }>>(new Map());
  const mirrorRef = useRef(mirrorCam);
  mirrorRef.current = mirrorCam;
  const drawEnabledRef = useRef(drawEnabled);
  drawEnabledRef.current = drawEnabled;
  const fingerRuleRef = useRef(fingerRule);
  fingerRuleRef.current = fingerRule;
  const enabledFingersRef = useRef(enabledFingers);
  enabledFingersRef.current = enabledFingers;
  const multiTipRef = useRef(multiTip);
  multiTipRef.current = multiTip;
  const palmEraseRef = useRef(palmErase);
  palmEraseRef.current = palmErase;
  const brushStyleRef = useRef(brushStyle);
  brushStyleRef.current = brushStyle;
  const shapeKindRef = useRef(shapeKind);
  shapeKindRef.current = shapeKind;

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
      const style = s.style ?? "neon";
      const shape = s.shape ?? "free";

      let strokePaint: string | CanvasGradient = s.color;
      if (!s.erase && style === "rainbow" && s.points.length >= 2) {
        const first = s.points[0];
        const last = s.points[s.points.length - 1];
        const grad = ctx.createLinearGradient(first.x * w, first.y * h, last.x * w, last.y * h);
        grad.addColorStop(0, "#38bdf8");
        grad.addColorStop(0.25, "#a855f7");
        grad.addColorStop(0.5, "#ec4899");
        grad.addColorStop(0.75, "#facc15");
        grad.addColorStop(1, "#4ade80");
        strokePaint = grad;
      }

      if (s.erase) {
        ctx.globalCompositeOperation = "destination-out";
        ctx.strokeStyle = "rgba(0,0,0,1)";
        ctx.lineWidth = s.eraserPx ?? s.size * 3.2;
      } else {
        ctx.globalCompositeOperation = "source-over";
        ctx.strokeStyle = strokePaint;
        ctx.lineWidth = s.size;
        if (shape === "dashed") {
          ctx.setLineDash([s.size * 2.5, s.size * 2.0]);
        }
        if (style === "neon" || style === "rainbow") {
          ctx.shadowColor = style === "rainbow" ? "#a855f7" : s.color;
          ctx.shadowBlur = 14;
        }
      }

      const drawPath = () => {
        ctx.beginPath();
        const p0 = s.points[0];
        const pEnd = s.points[s.points.length - 1];
        if (shape === "line" && s.points.length >= 2) {
          ctx.moveTo(p0.x * w, p0.y * h);
          ctx.lineTo(pEnd.x * w, pEnd.y * h);
        } else if (shape === "rect" && s.points.length >= 2) {
          ctx.rect(p0.x * w, p0.y * h, (pEnd.x - p0.x) * w, (pEnd.y - p0.y) * h);
        } else if (shape === "circle" && s.points.length >= 2) {
          const r = Math.hypot((pEnd.x - p0.x) * w, (pEnd.y - p0.y) * h);
          ctx.arc(p0.x * w, p0.y * h, r, 0, Math.PI * 2);
        } else if (shape === "zigzag" && s.points.length >= 2) {
          ctx.moveTo(p0.x * w, p0.y * h);
          const amp = 10 + s.size * 1.1;
          let sign = 1;
          for (let i = 1; i < s.points.length; i++) {
            const ax = s.points[i - 1].x * w;
            const ay = s.points[i - 1].y * h;
            const bx = s.points[i].x * w;
            const by = s.points[i].y * h;
            const dx = bx - ax;
            const dy = by - ay;
            const len = Math.hypot(dx, dy);
            if (len < 6) {
              ctx.lineTo(bx, by);
              continue;
            }
            const nx = -dy / len;
            const ny = dx / len;
            const mx = (ax + bx) * 0.5 + nx * amp * sign;
            const my = (ay + by) * 0.5 + ny * amp * sign;
            sign *= -1;
            ctx.lineTo(mx, my);
            ctx.lineTo(bx, by);
          }
        } else {
          const curvePts = s.erase ? s.points : smoothChaikin(s.points, 2);
          const cp0 = curvePts[0];
          ctx.moveTo(cp0.x * w, cp0.y * h);
          if (curvePts.length === 1) {
            ctx.lineTo(cp0.x * w + 0.1, cp0.y * h + 0.1);
          } else {
            for (let i = 1; i < curvePts.length - 1; i++) {
              const xc = ((curvePts[i].x + curvePts[i + 1].x) / 2) * w;
              const yc = ((curvePts[i].y + curvePts[i + 1].y) / 2) * h;
              ctx.quadraticCurveTo(curvePts[i].x * w, curvePts[i].y * h, xc, yc);
            }
            const last = curvePts[curvePts.length - 1];
            ctx.lineTo(last.x * w, last.y * h);
          }
        }
      };

      drawPath();
      ctx.stroke();

      // Viral-Reels style bright inner core for neon strokes
      if (!s.erase && style === "neon") {
        ctx.shadowBlur = 0;
        ctx.strokeStyle = "rgba(255, 255, 255, 0.72)";
        ctx.lineWidth = Math.max(1.2, s.size * 0.35);
        drawPath();
        ctx.stroke();
      }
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

  // Enable HD camera & hand tracking (keep face tracking & media gesture actions off while drawing)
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
      handDrawHitsRef.current.delete(key);
      euroFiltersRef.current.delete(key);
    };

    const poll = async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        const resp = await fetch("/vision.status", { cache: "no-store" });
        if (!active || !resp.ok) return;
        const res = await resp.json();
        setCamActive(Boolean(res?.camera_active));
        if (typeof res?.camera_mirror === "boolean") {
          setMirrorCam(res.camera_mirror);
        }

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
          const handKey = ptr.label || `H${idx}`;
          const rule = fingerRuleRef.current;
          const allowed = enabledFingersRef.current;
          const fMap = ptr.fingers || {};
          const fTips = ptr.finger_tips || {};

          const isEraserMode = toolRef.current === "eraser";

          // In PALM ERASE mode, pointing/drawing is disabled and any open hand (3+ fingers) erases.
          // In PEN mode, explicit OPEN_PALM erases when palmErase is ON (unless user specifically chose 4-finger draw with thumb tucked).
          const isOpenHand =
            ptr.gesture === "OPEN_PALM" || (typeof ptr.finger_count === "number" && ptr.finger_count >= 4);
          const isPalmErase =
            drawEnabledRef.current &&
            (isEraserMode
              ? isOpenHand || (typeof ptr.finger_count === "number" && ptr.finger_count >= 3)
              : palmEraseRef.current &&
                ptr.gesture === "OPEN_PALM" &&
                (fMap.thumb !== false || rule !== "4"));

          // Closed fist guard: 0 extended fingers (and not pinching) NEVER draws or erases
          const fCount = typeof ptr.finger_count === "number" ? ptr.finger_count : ptr.gesture === "FIST" ? 0 : 1;
          const isFistClosed = ptr.gesture === "FIST" || (fCount === 0 && !ptr.pinching && !fMap.thumb);

          const orderedFingers: FingerName[] = ["index", "middle", "ring", "pinky", "thumb"];
          const activeEnabledFingers = orderedFingers.filter((fn) => allowed[fn] && fMap[fn]);

          // Decide which tip(s) to track for this hand
          const tipTargets: { subKey: string; ptRaw: [number, number]; canDraw: boolean }[] = [];
          if (isPalmErase) {
            const pPt = Array.isArray(ptr.palm_xy) && ptr.palm_xy.length >= 2 ? ptr.palm_xy : ptr.tip_xy;
            tipTargets.push({ subKey: handKey, ptRaw: pPt, canDraw: false });
          } else if (isEraserMode) {
            // In PALM ERASE mode, pointing/drawing is disabled
            const pPt = Array.isArray(ptr.palm_xy) && ptr.palm_xy.length >= 2 ? ptr.palm_xy : ptr.tip_xy;
            tipTargets.push({ subKey: handKey, ptRaw: pPt, canDraw: false });
          } else if (rule === "pinch") {
            tipTargets.push({ subKey: handKey, ptRaw: ptr.tip_xy, canDraw: Boolean(ptr.pinching) && !isFistClosed });
          } else {
            const countOk =
              rule === "any"
                ? activeEnabledFingers.length >= 1
                : activeEnabledFingers.length === Number(rule);
            const fallbackPt =
              activeEnabledFingers.length > 0 && Array.isArray(fTips[activeEnabledFingers[0]])
                ? (fTips[activeEnabledFingers[0]] as [number, number])
                : ptr.tip_xy;

            if (multiTipRef.current && countOk && activeEnabledFingers.length > 1) {
              activeEnabledFingers.forEach((fn) => {
                const pt = Array.isArray(fTips[fn]) ? (fTips[fn] as [number, number]) : fallbackPt;
                tipTargets.push({ subKey: `${handKey}:${fn}`, ptRaw: pt, canDraw: !isFistClosed });
              });
            } else {
              const singleCanDraw =
                !isFistClosed &&
                (activeEnabledFingers.length > 0
                  ? countOk
                  : ptr.gesture === "POINTING" && allowed.index && (rule === "any" || rule === "1"));
              tipTargets.push({ subKey: handKey, ptRaw: fallbackPt, canDraw: singleCanDraw });
            }
          }

          for (const tgt of tipTargets) {
            const key = tgt.subKey;
            seenKeys.add(key);

            const rawX = Math.max(0, Math.min(1, Number(tgt.ptRaw[0])));
            const rawPt: Point = {
              x: rawX,
              y: Math.max(0, Math.min(1, Number(tgt.ptRaw[1]))),
            };
            let pair = euroFiltersRef.current.get(key);
            if (!pair) {
              pair = { fx: new OneEuroAxis(), fy: new OneEuroAxis() };
              euroFiltersRef.current.set(key, pair);
            }
            const tSec = performance.now() / 1000;
            const filtered: Point = {
              x: pair.fx.filter(rawPt.x, tSec),
              y: pair.fy.filter(rawPt.y, tSec),
            };
            const smoothed =
              pair.last && Math.hypot(filtered.x - pair.last.x, filtered.y - pair.last.y) < 0.002
                ? pair.last
                : filtered;
            pair.last = smoothed;

            const palmEraserPx = Math.max(
              90,
              Math.round((ptr.palm_size ?? 0.16) * (canvasRef.current?.width ?? 1000) * 0.8)
            );

            const drawActive = drawEnabledRef.current && tgt.canDraw && !isPalmErase;

            // 2-frame draw-start hysteresis prevents accidental dots from depth jitter
            let isPtrDrawing = false;
            if (drawActive) {
              const hits = (handDrawHitsRef.current.get(key) ?? 0) + 1;
              handDrawHitsRef.current.set(key, hits);
              isPtrDrawing = (activeHandStrokesRef.current.get(key)?.erase === false) || hits >= 2;
            } else {
              handDrawHitsRef.current.set(key, 0);
            }
            nextCursors.push({
              ...smoothed,
              key,
              drawing: isPtrDrawing,
              erasing: isPalmErase,
              eraserPx: isPalmErase ? palmEraserPx : undefined,
            });

            if (isPalmErase) {
              handMissCountRef.current.set(key, 0);
              let stroke = activeHandStrokesRef.current.get(key);
              if (stroke && !stroke.erase) {
                commitHandStroke(key);
                stroke = undefined;
              }
              if (!stroke) {
                stroke = {
                  points: [smoothed],
                  color: colorRef.current,
                  size: sizeRef.current,
                  erase: true,
                  eraserPx: palmEraserPx,
                  shape: "free",
                };
                activeHandStrokesRef.current.set(key, stroke);
                needsRedraw = true;
              } else {
                const last = stroke.points[stroke.points.length - 1];
                const stepDist = Math.hypot(smoothed.x - last.x, smoothed.y - last.y);
                if (stepDist >= 0.003) {
                  if (stepDist > 0.04) {
                    const steps = Math.min(8, Math.ceil(stepDist / 0.025));
                    for (let k = 1; k < steps; k++) {
                      const t = k / steps;
                      stroke.points.push({
                        x: last.x + (smoothed.x - last.x) * t,
                        y: last.y + (smoothed.y - last.y) * t,
                      });
                    }
                  }
                  stroke.points.push(smoothed);
                  needsRedraw = true;
                }
              }
            } else if (isPtrDrawing) {
              handMissCountRef.current.set(key, 0);
              let stroke = activeHandStrokesRef.current.get(key);
              if (stroke && stroke.erase) {
                commitHandStroke(key);
                stroke = undefined;
              }
              if (!stroke) {
                stroke = {
                  points: [smoothed],
                  color: colorRef.current,
                  size: sizeRef.current,
                  erase: toolRef.current === "eraser",
                  style: brushStyleRef.current,
                  shape: toolRef.current === "eraser" ? "free" : shapeKindRef.current,
                };
                activeHandStrokesRef.current.set(key, stroke);
                needsRedraw = true;
              } else {
                const last = stroke.points[stroke.points.length - 1];
                const stepDist = Math.hypot(smoothed.x - last.x, smoothed.y - last.y);
                if (stepDist > 0.55) {
                  commitHandStroke(key);
                  activeHandStrokesRef.current.set(key, {
                    points: [smoothed],
                    color: colorRef.current,
                    size: sizeRef.current,
                    erase: toolRef.current === "eraser",
                    style: brushStyleRef.current,
                    shape: toolRef.current === "eraser" ? "free" : shapeKindRef.current,
                  });
                  needsRedraw = true;
                } else if (stepDist >= 0.003) {
                  if (stepDist > 0.03 && (stroke.shape === "free" || stroke.shape === "zigzag" || stroke.shape === "dashed")) {
                    const steps = Math.min(10, Math.ceil(stepDist / 0.018));
                    for (let k = 1; k < steps; k++) {
                      const t = k / steps;
                      stroke.points.push({
                        x: last.x + (smoothed.x - last.x) * t,
                        y: last.y + (smoothed.y - last.y) * t,
                      });
                    }
                  }
                  stroke.points.push(smoothed);
                  needsRedraw = true;
                }
              }
            } else if (!drawEnabledRef.current || isFistClosed || rule === "pinch") {
              handMissCountRef.current.set(key, 0);
              if (activeHandStrokesRef.current.has(key)) {
                commitHandStroke(key);
                needsRedraw = true;
              }
            } else {
              const misses = (handMissCountRef.current.get(key) ?? 0) + 1;
              handMissCountRef.current.set(key, misses);
              if (misses >= 6 && activeHandStrokesRef.current.has(key)) {
                commitHandStroke(key);
                needsRedraw = true;
              }
            }
          }
        });

        // Commit any hands that left the frame (with brief grace period)
        for (const existingKey of Array.from(activeHandStrokesRef.current.keys())) {
          if (!seenKeys.has(existingKey)) {
            const misses = (handMissCountRef.current.get(existingKey) ?? 0) + 1;
            handMissCountRef.current.set(existingKey, misses);
            if (misses >= 8) {
              commitHandStroke(existingKey);
              handMissCountRef.current.delete(existingKey);
              needsRedraw = true;
            }
          }
        }
        for (const existingKey of Array.from(euroFiltersRef.current.keys())) {
          if (!seenKeys.has(existingKey)) {
            euroFiltersRef.current.delete(existingKey);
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
      style: brushStyle,
      shape: tool === "eraser" ? "free" : shapeKind,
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
  const isErasing = drawEnabled && cursors.some((c) => c.erasing);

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
            {isErasing ? "🧹 PALM ERASING" : isDrawing ? "● DRAWING (POINT)" : gesture === "PEACE" ? "◌ PEN UP (PEACE)" : `◌ ${gesture}`}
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
            onClick={() =>
              setBrushStyle((b) => (b === "neon" ? "rainbow" : b === "rainbow" ? "marker" : "neon"))
            }
            title="Cycle brush style: NEON / RAINBOW / MARKER"
            style={{
              fontSize: "11px",
              padding: "4px 10px",
              borderRadius: "6px",
              border: "1px solid rgba(168,85,247,0.6)",
              background: brushStyle === "rainbow" ? "rgba(88,28,135,0.55)" : "rgba(15,23,42,0.7)",
              color: "#e9d5ff",
              cursor: "pointer",
            }}
          >
            FX: {brushStyle.toUpperCase()}
          </button>

          <button
            onClick={() =>
              setShapeKind((s) =>
                s === "free"
                  ? "line"
                  : s === "line"
                    ? "rect"
                    : s === "rect"
                      ? "circle"
                      : s === "circle"
                        ? "zigzag"
                        : s === "zigzag"
                          ? "dashed"
                          : "free"
              )
            }
            title="Cycle pattern: FREEHAND / LINE / RECT / CIRCLE / ZIGZAG / DASHED"
            style={{
              fontSize: "11px",
              padding: "4px 10px",
              borderRadius: "6px",
              border: "1px solid rgba(56,189,248,0.45)",
              background: shapeKind !== "free" ? "rgba(14,116,144,0.45)" : "rgba(15,23,42,0.7)",
              color: "#e2e8f0",
              cursor: "pointer",
            }}
          >
            {shapeKind === "free" ? "FREEHAND" : shapeKind.toUpperCase()}
          </button>

          <button
            onClick={() => setShowFingerMenu((v) => !v)}
            title="Customize how many fingers & which fingers draw"
            style={{
              fontSize: "11px",
              padding: "4px 10px",
              borderRadius: "6px",
              border: `1px solid ${showFingerMenu ? "rgba(56,189,248,0.85)" : "rgba(56,189,248,0.4)"}`,
              background: showFingerMenu ? "rgba(14,116,144,0.55)" : "rgba(15,23,42,0.7)",
              color: "#e2e8f0",
              cursor: "pointer",
            }}
          >
            {fingerRule === "pinch"
              ? "🤏 PINCH"
              : fingerRule === "any"
                ? "✋ FINGERS: 1-4"
                : `✋ ${fingerRule} FINGER${fingerRule === "1" ? "" : "S"}`}
          </button>

          <button
            onClick={() => setTool((t) => (t === "pen" ? "eraser" : "pen"))}
            title="Switch between PEN (drawing) and PALM ERASE (disables pointing, open hand erases)"
            style={{
              fontSize: "11px",
              padding: "4px 10px",
              borderRadius: "6px",
              border: `1px solid ${tool === "eraser" ? "rgba(244,114,182,0.85)" : "rgba(56,189,248,0.4)"}`,
              background: tool === "eraser" ? "rgba(157,23,77,0.55)" : "rgba(15,23,42,0.7)",
              color: "#f8fafc",
              cursor: "pointer",
            }}
          >
            {tool === "eraser" ? "🖐 PALM ERASE: ON" : "✏ PEN"}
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
            onClick={() => {
              const next = !mirrorCam;
              setMirrorCam(next);
              callPywebview("set_vision_options", { camera_mirror: next });
            }}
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

      {/* User-Friendly Finger Customization Panel */}
      {showFingerMenu && (
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: "10px",
            background: "rgba(8, 20, 38, 0.92)",
            border: "1px solid rgba(56, 189, 248, 0.35)",
            borderRadius: "10px",
            padding: "8px 12px",
            fontFamily: "monospace",
            fontSize: "11px",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
            <span style={{ color: "#9be7ff", fontWeight: 700 }}>COUNT:</span>
            {(
              [
                { id: "any", label: "ANY (1-4)" },
                { id: "1", label: "1" },
                { id: "2", label: "2" },
                { id: "3", label: "3" },
                { id: "4", label: "4" },
                { id: "pinch", label: "PINCH" },
              ] as { id: FingerRule; label: string }[]
            ).map((opt) => (
              <button
                key={opt.id}
                onClick={() => setFingerRule(opt.id)}
                style={{
                  padding: "3px 8px",
                  borderRadius: "6px",
                  border: `1px solid ${fingerRule === opt.id ? "rgba(56,189,248,0.85)" : "rgba(148,163,184,0.3)"}`,
                  background: fingerRule === opt.id ? "rgba(14,116,144,0.55)" : "rgba(15,23,42,0.65)",
                  color: "#f8fafc",
                  cursor: "pointer",
                }}
              >
                {opt.label}
              </button>
            ))}
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: "6px", flexWrap: "wrap" }}>
            <span style={{ color: "#9be7ff", fontWeight: 700 }}>ENABLE FINGERS:</span>
            {(
              [
                { id: "thumb", label: "👍 Thumb" },
                { id: "index", label: "☝️ Index" },
                { id: "middle", label: "🖕 Middle" },
                { id: "ring", label: "💍 Ring" },
                { id: "pinky", label: "🤙 Pinky" },
              ] as { id: FingerName; label: string }[]
            ).map((f) => {
              const active = enabledFingers[f.id];
              return (
                <button
                  key={f.id}
                  onClick={() =>
                    setEnabledFingers((prev) => ({ ...prev, [f.id]: !prev[f.id] }))
                  }
                  style={{
                    padding: "3px 8px",
                    borderRadius: "6px",
                    border: `1px solid ${active ? "rgba(74,222,128,0.75)" : "rgba(148,163,184,0.3)"}`,
                    background: active ? "rgba(20,83,45,0.45)" : "rgba(15,23,42,0.65)",
                    color: active ? "#bbf7d0" : "#94a3b8",
                    cursor: "pointer",
                  }}
                >
                  {f.label}
                </button>
              );
            })}
          </div>

          <div style={{ display: "flex", alignItems: "center", gap: "6px" }}>
            <button
              onClick={() => setMultiTip((v) => !v)}
              title="Draw parallel lines from every active enabled finger at once"
              style={{
                padding: "3px 8px",
                borderRadius: "6px",
                border: `1px solid ${multiTip ? "rgba(168,85,247,0.8)" : "rgba(148,163,184,0.3)"}`,
                background: multiTip ? "rgba(88,28,135,0.5)" : "rgba(15,23,42,0.65)",
                color: "#f8fafc",
                cursor: "pointer",
              }}
            >
              {multiTip ? "MULTI-TIP: ON" : "SINGLE TIP"}
            </button>

            <button
              onClick={() => setPalmErase((v) => !v)}
              title="Open all 5 fingers to wipe/erase the screen"
              style={{
                padding: "3px 8px",
                borderRadius: "6px",
                border: `1px solid ${palmErase ? "rgba(244,114,182,0.75)" : "rgba(148,163,184,0.3)"}`,
                background: palmErase ? "rgba(157,23,77,0.45)" : "rgba(15,23,42,0.65)",
                color: "#f8fafc",
                cursor: "pointer",
              }}
            >
              {palmErase ? "🖐 PALM ERASE: ON" : "PALM ERASE: OFF"}
            </button>
          </div>
        </div>
      )}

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

        {/* Live Hand Fingertip / Palm Eraser Cursors (supports 1 or 2 hands) */}
        {cursors.map((c) => {
          const isEraser = Boolean(c.erasing) || tool === "eraser";
          const diameter = c.erasing && c.eraserPx
            ? c.eraserPx
            : c.drawing
              ? Math.max(14, brushSize * 2)
              : 18;
          const borderCol = isEraser ? "#f472b6" : color;
          return (
            <div
              key={c.key}
              style={{
                position: "absolute",
                left: `${c.x * 100}%`,
                top: `${c.y * 100}%`,
                transform: "translate(-50%, -50%)",
                width: `${diameter}px`,
                height: `${diameter}px`,
                borderRadius: "999px",
                border: `2px ${c.erasing ? "dashed" : "solid"} ${borderCol}`,
                background: c.erasing
                  ? "rgba(244, 114, 182, 0.18)"
                  : c.drawing
                    ? `${borderCol}44`
                    : "transparent",
                boxShadow: `0 0 14px ${borderCol}`,
                pointerEvents: "none",
              }}
            />
          );
        })}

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
          {tool === "eraser"
            ? "🖐 PALM ERASE MODE (Pointing Disabled): Open Hand to Wipe Screen | ✊ Fist: Stop | Mouse: Erase"
            : fingerRule === "pinch"
              ? "🤏 PINCH: Draw | ✊ Closed Fist: Lift Pen | 🖐 Open Palm: Full-Hand Erase"
              : `✋ ${fingerRule === "any" ? "1-4 Enabled Fingers" : `${fingerRule} Finger(s)`}: Draw | ✊ Closed Fist: Lift Pen | 🖐 Open Palm: Erase`}
        </div>
      </div>
    </div>
  );
}
