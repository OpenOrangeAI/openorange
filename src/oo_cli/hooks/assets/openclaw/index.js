// oo-session-hook: only session identity, project folder and state cross into oo; no prompts or tool payloads.
import { spawn } from "node:child_process";

const command = __OO_COMMAND__;

export default {
  id: "oo-session-hook",
  name: "OpenOrange sessions",
  register(api) {
    // Of one run OpenClaw may call the hooks of one copy of this plugin and hand its lifecycle events to another, as in
    // `openclaw agent --local`: the copies share what they know.
    const shared = globalThis[Symbol.for("oo-session-hook")] ??=
      { sessions: new Map(), blocked: new Set(), running: new Map(), seq: 0 };
    const { sessions, blocked, running } = shared;
    const send = (hook, event, ctx = {}) => {
      if (process.env.OO_HOOKS === "0") return;
      const key = ctx.sessionKey ?? event.sessionKey;
      if (typeof key === "string" && /:(direct|group|channel):/.test(key)) return;
      const sessionId = event.sessionId ?? ctx.sessionId ?? sessions.get(key);
      if (!sessionId) return;
      if (key) sessions.set(key, sessionId);
      const seq = shared.seq = Math.max(shared.seq + 10, Date.now() * 1000);
      try {
        const child = spawn(command[0], [...command.slice(1), "session", "hook", hook, "--harness", "openclaw", "--seq", String(seq)], {
          stdio: ["pipe", "ignore", "ignore"], detached: true,
        });
        // Allow the worker's 10-second budget for startup without keeping the harness alive for spawn's timeout.
        const timeout = setTimeout(() => child.kill(), 10000);
        timeout.unref();
        child.once("exit", () => clearTimeout(timeout));
        child.on("error", () => {});
        child.stdin.on("error", () => {});
        child.stdin.end(JSON.stringify({ pid: process.pid, event: { ...event, sessionId },
          context: { sessionId, sessionKey: key, workspaceDir: ctx.workspaceDir } }));
        child.unref();
      } catch {}
    };
    api.on("session_start", (event, ctx) => send("session_start", { sessionId: event.sessionId, sessionKey: event.sessionKey }, ctx));
    api.on("before_agent_run", (_event, ctx) => {
      if (ctx.sessionId && !sessions.has(ctx.sessionKey)) send("session_start", { sessionId: ctx.sessionId }, ctx);
      blocked.delete(ctx.sessionId ?? sessions.get(ctx.sessionKey));
      // Another attempt of the same run, as after a compaction.
      if (running.has(ctx.sessionKey) && running.get(ctx.sessionKey).runId === ctx.runId) return;
      running.set(ctx.sessionKey, ctx);
      send("before_agent_run", {}, ctx);
    });
    api.on("after_tool_call", (event, ctx) => {
      if (event.toolName !== "exec" || event.result?.details?.status !== "approval-pending") return;
      blocked.add(ctx.sessionId ?? sessions.get(ctx.sessionKey));
      send("after_tool_call", { toolName: "exec", result: { details: { status: "approval-pending" } } }, ctx);
    });
    const end = (event, ctx) => {
      running.delete(ctx.sessionKey);
      if (!blocked.has(ctx.sessionId ?? sessions.get(ctx.sessionKey))) send("agent_end", event, ctx);
    };
    // agent_end is called after each attempt of a run, and calls one whose model refused it a success. How the whole run
    // ended, OpenClaw's lifecycle events say since 2026.8. Since 2026.9 an error they don't mark as settled may be tried
    // again.
    const [year, month] = String(api.runtime?.version).split(".").map(Number);
    const version = year * 100 + month || 0;
    if (version < 202608) api.on("agent_end", (event, ctx) => end({ success: event.success }, ctx));
    else api.agent.events.registerAgentEventSubscription({
      id: "oo-session-hook-run-end", streams: ["lifecycle"], phases: ["end", "error"], payload: "metadata",
      handle({ runId, data }) {
        const ctx = [...running.values()].find(run => run.runId === runId);
        const aborted = data.aborted === true;
        const failed = data.phase === "error"
          && (aborted || data.executionSettled || data.fallbackExhaustedFailure || version < 202609);
        // Before 2026.11 OpenClaw sends every phase here.
        if (ctx && (data.phase === "end" || failed)) end({ success: !failed && !aborted, aborted }, ctx);
      },
    });
    api.on("session_end", (event, ctx) => {
      send("session_end", { sessionId: event.sessionId, sessionKey: event.sessionKey }, ctx);
      sessions.delete(ctx?.sessionKey ?? event.sessionKey);
      running.delete(ctx?.sessionKey ?? event.sessionKey);
      blocked.delete(event.sessionId);
    });
  },
};
