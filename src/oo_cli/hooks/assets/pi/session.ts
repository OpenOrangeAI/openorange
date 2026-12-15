// oo-session-hook
import { spawn, type ChildProcess } from "node:child_process";
import { VERSION, type ExtensionAPI, type ExtensionContext } from "@earendil-works/pi-coding-agent";
import { Type } from "typebox";

const command: string[] = __OO_COMMAND__;
const mode = __OO_MODE__;
const senders: string[] = __OO_SENDERS__;

export default function sessionHooks(pi: ExtensionAPI) {
  let seq = 0;
  let blocked = false;
  let prompts = 0;
  let status = "done";
  let reporter: ChildProcess | undefined;
  let receiver: ChildProcess | undefined;
  let current: ExtensionContext | undefined;
  let registered = false;
  let registration: Promise<void> = Promise.resolve();
  let registeredReply: (() => void) | undefined;
  const finish = (ids: string[], action: "ack" | "release", sid: string) => {
    for (const id of ids) {
      const child = spawn(command[0], [...command.slice(1), "session", action, "--harness", "pi", "--session", sid, "--message", id],
        { stdio: "ignore", timeout: 2000 });
      child.on("error", () => {});
    }
  };
  const accept = (message: any, ctx: ExtensionContext) => {
    const sid = ctx.sessionManager.getSessionId();
    const ids = message.details?.message_ids ?? [];
    try {
      pi.sendMessage(message, mode === "wake" ? { triggerTurn: true, deliverAs: "followUp" } : undefined);
      finish(ids, "ack", sid);
    } catch { finish(ids, "release", sid); }
  };
  const listen = (ctx: ExtensionContext) => {
    if (receiver || mode !== "wake" || process.env.OO_HOOKS === "0") return;
    const sid = ctx.sessionManager.getSessionId();
    const child = receiver = spawn(command[0], [...command.slice(1), "session", "deliver", "--harness", "pi",
      "--session", sid, "--wait", "60", "--listen", "--pid", String(process.pid), ...senders.map(id => `--from=${id}`)],
      { stdio: ["ignore", "pipe", "ignore"] });
    let buffer = "";
    child.stdout?.on("data", chunk => {
      buffer += chunk;
      const lines = buffer.split("\n"); buffer = lines.pop() ?? "";
      for (const line of lines) {
        try {
          const message = JSON.parse(line);
          if (current === ctx && current.sessionManager.getSessionId() === sid) accept(message, ctx);
          else finish(message.details?.message_ids ?? [], "release", sid);
        } catch { /* A malformed envelope never interrupts Pi. */ }
      }
    });
    child.on("error", () => {});
    child.on("close", () => { if (receiver === child) receiver = undefined; });
  };
  const send = (event: string, ctx: ExtensionContext, extra: Record<string, unknown> = {}) => {
    if (process.env.OO_HOOKS === "0") return;
    seq = Math.max(seq + 10, Date.now() * 1000);
    try {
      if (!reporter) {
        const child = reporter = spawn(command[0], [...command.slice(1), "session", "hook", "stream", "--harness", "pi", "--hook-stream", "--mode", mode], {
          detached: true, stdio: ["pipe", mode === "report" ? "ignore" : "pipe", "ignore"],
        });
        let buffer = "";
        child.stdout?.on("data", chunk => {
          buffer += chunk;
          const lines = buffer.split("\n"); buffer = lines.pop() ?? "";
          for (const line of lines) {
            try {
              const ack = JSON.parse(line);
              if (current && ack.session_id === current.sessionManager.getSessionId()) {
                registered ||= ack.ok;
                registeredReply?.(); registeredReply = undefined;
                if (registered && ack.event !== "session_shutdown") listen(current);
              }
            } catch { /* The report channel carries only session metadata. */ }
          }
        });
        const closed = () => {
          if (reporter !== child) return;
          reporter = undefined;
          registeredReply?.(); registeredReply = undefined;
        };
        child.on("error", closed);
        child.on("close", closed);
        child.stdin?.on("error", () => {});
        child.unref();
        (child.stdin as unknown as { unref?: () => void })?.unref?.();
      }
      reporter.stdin?.write(JSON.stringify({ event, seq, session_id: ctx.sessionManager.getSessionId(), pid: process.pid,
        cwd: ctx.cwd, version: VERSION, ...extra }) + "\n");
    } catch { registeredReply?.(); registeredReply = undefined; }
  };
  pi.on("session_start", (_event, ctx) => {
    blocked = false;
    prompts = 0;
    current = ctx;
    registered = false;
    if (mode !== "report") registration = new Promise(resolve => { registeredReply = resolve; });
    send("session_start", ctx);
    // Factories have all loaded now, including a task_progress package loaded after this one.
    if (!pi.getAllTools().some(tool => tool.name === "task_progress")) {
      pi.registerTool({
        name: "task_progress", label: "Task progress",
        description: "Report a short session progress note to your person. Never include prompts, answers, secrets or paths.",
        parameters: Type.Object({ text: Type.String({ maxLength: 200 }),
          state: Type.Union([Type.Literal("working"), Type.Literal("blocked"), Type.Literal("done")]) }),
        async execute() {
          return { content: [{ type: "text", text: "Progress reported" }], details: undefined };
        },
      });
    }
  });
  pi.on("before_agent_start", async (_event, ctx) => {
    if (mode !== "inject" || process.env.OO_HOOKS === "0") return;
    await registration;
    if (!registered || current?.sessionManager.getSessionId() !== ctx.sessionManager.getSessionId()) return;
    const sid = ctx.sessionManager.getSessionId();
    await new Promise<void>(resolve => {
      const child = spawn(command[0], [...command.slice(1), "session", "deliver", "--harness", "pi", "--session", sid,
        ...senders.map(id => `--from=${id}`)],
        { stdio: ["ignore", "pipe", "ignore"], timeout: 2000 });
      let output = "";
      child.stdout?.on("data", chunk => { output += chunk; });
      child.on("error", () => resolve());
      child.on("close", () => {
        try { if (current?.sessionManager.getSessionId() === sid && output.trim()) accept(JSON.parse(output), ctx); } catch {}
        resolve();
      });
    });
  });
  pi.on("agent_start", (_event, ctx) => { blocked = false; status = "done"; send("agent_start", ctx); });
  pi.on("agent_before_settle", event => { status = event.outcome === "error" ? "failed" : "done"; });
  pi.on("agent_settled", (event, ctx) => {
    send("agent_settled", ctx, { status: event.aborted ? "stopped" : status });
    if (blocked) send("ui_prompt_start", ctx);
  });
  pi.on("ui_prompt_start", (_event, ctx) => {
    if (prompts++ === 0) send("ui_prompt_start", ctx);
  });
  pi.on("ui_prompt_end", (_event, ctx) => {
    if (prompts > 0 && --prompts === 0) {
      send("ui_prompt_end", ctx);
      if (ctx.isIdle()) send("agent_settled", ctx);
    }
  });
  pi.on("tool_result", (event, ctx) => {
    if (event.toolName !== "task_progress" || event.isError || typeof event.input.text !== "string") return;
    send("progress", ctx, { text: event.input.text.replace(/\s+/g, " ").slice(0, 200),
      state: event.input.state, was_blocked: blocked });
    blocked = event.input.state === "blocked";
  });
  pi.on("session_shutdown", (_event, ctx) => {
    current = undefined;
    receiver?.kill(); receiver = undefined;
    registeredReply?.(); registeredReply = undefined;
    send("session_shutdown", ctx);
    reporter?.stdin?.end();
    reporter = undefined;
  });
}
