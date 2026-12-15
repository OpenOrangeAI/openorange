// oo-session-hook: only session identity, project folder and state cross into oo; no prompts or tool payloads.
import { spawn } from "node:child_process";

const command = __OO_COMMAND__;

export default {
  id: "oo-session-hook",
  name: "OpenOrange sessions",
  register(api) {
    const sessions = new Map();
    const blocked = new Set();
    let seq = 0;
    const send = (hook, event, ctx = {}) => {
      if (process.env.OO_HOOKS === "0") return;
      const key = ctx.sessionKey ?? event.sessionKey;
      if (typeof key === "string" && /:(direct|group|channel):/.test(key)) return;
      const sessionId = event.sessionId ?? ctx.sessionId ?? sessions.get(key);
      if (!sessionId) return;
      if (key) sessions.set(key, sessionId);
      seq = Math.max(seq + 10, Date.now() * 1000);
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
      send("before_agent_run", {}, ctx);
    });
    api.on("after_tool_call", (event, ctx) => {
      if (event.toolName !== "exec" || event.result?.details?.status !== "approval-pending") return;
      blocked.add(ctx.sessionId ?? sessions.get(ctx.sessionKey));
      send("after_tool_call", { toolName: "exec", result: { details: { status: "approval-pending" } } }, ctx);
    });
    api.on("agent_end", (event, ctx) => {
      if (!blocked.has(ctx.sessionId ?? sessions.get(ctx.sessionKey))) send("agent_end", { success: event.success }, ctx);
    });
    api.on("session_end", (event, ctx) => {
      send("session_end", { sessionId: event.sessionId, sessionKey: event.sessionKey }, ctx);
      sessions.delete(ctx?.sessionKey ?? event.sessionKey);
      blocked.delete(event.sessionId);
    });
  },
};
