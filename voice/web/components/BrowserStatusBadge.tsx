"use client";

import React, { useEffect, useState } from "react";

interface BrowserStatus {
  connected: boolean;
  browser: string;
  url: string;
  title: string;
  active_tab: number;
  tab_count: number;
  current_task: string;
  progress: string;
  last_action: string;
  last_success: boolean | null;
  last_error: string;
  approval_pending: string;
}

export default function BrowserStatusBadge() {
  const [st, setSt] = useState<BrowserStatus | null>(null);
  const [dismissedError, setDismissedError] = useState<string>("");

  useEffect(() => {
    let active = true;
    const poll = async () => {
      try {
        const res = await fetch("/browser.status", { cache: "no-store" });
        if (!active || !res.ok) return;
        const data = await res.json();
        if (data?.success) setSt(data);
      } catch {
        // Ignore transient poll errors when HUD shuts down
      }
    };
    poll();
    const id = setInterval(poll, 1000);
    return () => {
      active = false;
      clearInterval(id);
    };
  }, []);

  const handleCancel = async () => {
    try {
      await fetch("/browser.cancel", { cache: "no-store" });
    } catch {
      // ignore
    }
  };

  if (!st || (!st.connected && !st.current_task && !st.last_action && !st.approval_pending)) {
    return null;
  }
  if (!st.connected && !st.current_task && st.last_error && st.last_error === dismissedError) {
    return null;
  }

  const busy = Boolean(st.current_task) || st.progress === "Running" || Boolean(st.approval_pending);
  const statusColor = st.approval_pending
    ? "#fbbf24"
    : st.last_success === false
      ? "#f87171"
      : st.connected
        ? "#5fd6ff"
        : "#94a3b8";

  return (
    <div
      style={{
        position: "absolute",
        bottom: "16px",
        left: "16px",
        width: "290px",
        background: "rgba(6, 12, 22, 0.84)",
        border: `1px solid ${statusColor}55`,
        borderRadius: "10px",
        padding: "8px 11px",
        fontFamily: "monospace",
        fontSize: "10px",
        color: "#e2f5ff",
        backdropFilter: "blur(10px)",
        zIndex: 18,
      }}
    >
      <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", marginBottom: "4px" }}>
        <span style={{ color: statusColor, fontWeight: 700, letterSpacing: "0.06em" }}>
          BROWSER: {st.connected ? (st.browser || "READY").toUpperCase() : "IDLE"}
        </span>
        <span style={{ color: "#94a3b8", display: "flex", alignItems: "center", gap: "6px" }}>
          TAB {st.tab_count > 0 ? `${st.active_tab + 1}/${st.tab_count}` : "0/0"}
          {!busy && st.last_error && (
            <button
              onClick={() => setDismissedError(st.last_error)}
              title="Dismiss"
              style={{
                background: "transparent",
                border: "none",
                color: "#94a3b8",
                cursor: "pointer",
                padding: 0,
                fontSize: "12px",
                lineHeight: 1,
              }}
            >
              ×
            </button>
          )}
        </span>
      </div>

      {st.url && (
        <div style={{ color: "#9be7ff", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
          {st.title || st.url}
        </div>
      )}

      <div style={{ color: "#cbd5e1", marginTop: "3px" }}>
        {st.current_task ? `Task: ${st.current_task}` : `Last: ${st.last_action || "—"}`} · {st.progress || "Idle"}
      </div>

      {st.approval_pending && (
        <div style={{ color: "#fde68a", marginTop: "3px" }}>
          Approval needed: {st.approval_pending}
        </div>
      )}

      {st.last_error && (
        <div style={{ color: "#fca5a5", marginTop: "3px", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
          Error: {st.last_error}
        </div>
      )}

      {busy && (
        <button
          onClick={handleCancel}
          style={{
            marginTop: "6px",
            width: "100%",
            padding: "3px 8px",
            borderRadius: "5px",
            border: "1px solid rgba(248,113,113,0.65)",
            background: "rgba(185,28,28,0.28)",
            color: "#fecaca",
            cursor: "pointer",
            fontFamily: "monospace",
            fontSize: "10px",
          }}
        >
          CANCEL BROWSER TASK
        </button>
      )}
    </div>
  );
}
