// oo-session-hook: reports never carry messages; optional delivery reaches only the same open primary session.
import { spawn } from "node:child_process";

const command = __OO_COMMAND__;
const mode = __OO_MODE__;
const senders = __OO_SENDERS__;

export const OpenOrangeSessions = async ({ directory, client }) => {
  const sessions = new Map();
  const waits = new Map();
  const outgrown = new Set();
  const receivers = new Map();
  const primary = new Set();
  let seq = 0;
  let disposed = false;
  const send = (event, properties) => new Promise(resolve => {
    if (process.env.OO_HOOKS === "0") return resolve();
    seq = Math.max(seq + 10, Date.now() * 1000);
    try {
      const child = spawn(command[0], [...command.slice(1), "session", "hook", event, "--harness", "opencode", "--seq", String(seq),
        "--mode", mode, ...(mode === "report" ? [] : ["--hook-sync"])], {
        stdio: ["pipe", "ignore", "ignore"], detached: true,
      });
      // Callers await this report, so the guard stays referenced; it allows the worker's 10-second budget for startup.
      const timeout = setTimeout(() => child.kill(), 10000);
      child.once("exit", () => clearTimeout(timeout));
      child.on("error", () => resolve());
      child.on("close", () => resolve());
      child.stdin.on("error", () => {});
      child.stdin.end(JSON.stringify({ directory, properties, pid: process.pid }));
      child.unref();
    } catch { resolve(); }
  });
  const finish = (id, messages, action) => {
    for (const message of messages) {
      const child = spawn(command[0], [...command.slice(1), "session", action, "--harness", "opencode", "--session", id, "--message", message],
        { stdio: "ignore", timeout: 2000 });
      child.on("error", () => {});
    }
  };
  const listen = async (id, info) => {
    if (mode === "report" || receivers.has(id) || disposed || process.env.OO_HOOKS === "0") return;
    if (!primary.has(id)) {
      try {
        const session = info ?? (await client.session.get({ path: { id }, query: { directory } })).data;
        if (!session || session.parentID) return;
        primary.add(id);
      } catch { return; }
    }
    // A resumed session can close or acquire a listener while its metadata request is in flight.
    if (disposed || !sessions.has(id) || receivers.has(id)) return;
    const child = spawn(command[0], [...command.slice(1), "session", "deliver", "--harness", "opencode", "--session", id,
      "--wait", "60", "--listen", "--pid", String(process.pid), ...senders.map(id => `--from=${id}`)],
      { stdio: ["ignore", "pipe", "ignore"] });
    receivers.set(id, child);
    let buffer = "";
    let queue = Promise.resolve();
    child.stdout.on("data", chunk => {
      buffer += chunk;
      const lines = buffer.split("\n"); buffer = lines.pop() ?? "";
      for (const line of lines) queue = queue.then(async () => {
        let message;
        try {
          message = JSON.parse(line);
          if (disposed || receivers.get(id) !== child || !sessions.has(id)) throw new Error("session closed");
          // The plugin's SDK uses the v1 option envelope, including promptAsync's path/body fields.
          const options = { path: { id }, query: { directory }, body: { parts: message.parts, ...(mode === "inject" ? { noReply: true } : {}) } };
          const result = mode === "wake" ? await client.session.promptAsync(options) : await client.session.prompt(options);
          if (result.error) throw new Error("session refused delivery");
          finish(id, message.message_ids ?? [], "ack");
        } catch { if (message) finish(id, message.message_ids ?? [], "release"); }
      });
    });
    child.on("error", () => {});
    child.on("close", () => { if (receivers.get(id) === child) receivers.delete(id); });
  };
  return {
    event: async ({ event }) => {
      const props = event.properties ?? {};
      const id = props.sessionID ?? props.info?.id;
      if (typeof id !== "string") return;
      if (event.type === "session.created" || event.type === "session.deleted") {
        await send(event.type, { info: { id } });
        if (event.type === "session.deleted") {
          receivers.get(id)?.kill(); receivers.delete(id); primary.delete(id);
          sessions.delete(id); waits.delete(id);
        } else {
          sessions.set(id, "idle");
          await listen(id, props.info);
        }
      } else if (event.type === "session.status" || event.type === "session.idle") {
        const state = event.type === "session.idle" ? "idle" : props.status?.type;
        if (!["idle", "busy", "retry"].includes(state)) return;
        const running = state === "idle" ? "idle" : "busy";
        if (outgrown.delete(id) && running === "idle") {
          sessions.set(id, "idle"); waits.delete(id);
          return await send("session.error", { sessionID: id });
        }
        if (!sessions.has(id)) await send("session.created", { info: { id } });
        if (sessions.get(id) === running || (running === "busy" && waits.get(id)?.size)) return;
        sessions.set(id, running);
        if (running === "idle") waits.delete(id);
        await send("session.status", { sessionID: id, status: { type: running } });
        await listen(id);
      } else if (/^(permission|question)(\.v2)?\.(asked|replied|rejected)$/.test(event.type)) {
        const pending = waits.get(id) ?? new Set();
        const asked = event.type.endsWith(".asked");
        const key = props.id ?? props.requestID;
        if (asked) pending.add(key); else pending.delete(key);
        waits.set(id, pending);
        if (asked || pending.size === 0) await send(event.type, { sessionID: id });
      } else if (event.type === "todo.updated" && Array.isArray(props.todos)) {
        const step = props.todos.find((t) => t.status === "in_progress");
        await send(event.type, { sessionID: id, todos: step ? [{ status: "in_progress",
          content: String(step.content ?? "").replace(/\s+/g, " ").slice(0, 200) }] : [] });
      } else if (event.type === "session.error" && props.error?.name === "ContextOverflowError") {
        // The chat outgrew its model's window: OpenCode compacts it and goes on (busy), unless it goes idle.
        outgrown.add(id);
      } else if (event.type === "session.error") {
        sessions.set(id, "idle"); waits.delete(id);
        await send(event.type, { sessionID: id });
      }
    },
    dispose: async () => {
      disposed = true;
      for (const child of receivers.values()) child.kill();
      receivers.clear(); primary.clear();
      await Promise.all([...sessions.keys()].map(id => send("dispose", { sessionID: id })));
      sessions.clear();
    },
  };
};
