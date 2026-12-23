// Always-on tap receiver for the questions bot (Telegram webhook).
//
// Telegram calls this the moment the operator taps a button or replies, laptop on or off.
// Each update is stored first (a Durable Object, so nothing is lost), then shown at once:
// a tick flips, a tapped answer turns into "⏳ <answer>: saving", "Type my own answer" opens
// the reply box, a typed reply gets a 👍. The laptop collects the stored updates (GET /updates),
// saves the answers and turns each message ✅, then acknowledges them (POST /ack).
//
// The feedback mirrors src/autoapply/questions.py instant_actions(); keep the two in step.
//
// Secrets (set at deploy): TG_TOKEN (questions bot), CHAT_ID, TG_SECRET (webhook header),
// RELAY_KEY (the laptop's key).

import { DurableObject } from "cloudflare:workers";

const SAVING = ["qa", "qk", "qu", "qe", "qd", "qs", "qo"];
const key = (id) => "u:" + String(id).padStart(15, "0");

export class Queue extends DurableObject {
  async fetch(req) {
    const path = new URL(req.url).pathname;
    const s = this.ctx.storage;
    if (path === "/put") {
      const u = await req.json();
      await s.put(key(u.update_id), u);
      return new Response("ok");
    }
    if (path === "/list") {
      const m = await s.list({ prefix: "u:", limit: 200 });
      return Response.json([...m.values()]);
    }
    if (path === "/ack") {
      const { offset } = await req.json();
      const m = await s.list({ prefix: "u:", end: key(offset) });
      const keys = [...m.keys()];
      for (let i = 0; i < keys.length; i += 128) await s.delete(keys.slice(i, i + 128));
      return Response.json({ deleted: keys.length });
    }
    return new Response("not found", { status: 404 });
  }
}

const flip = (t) => (t.startsWith("☑️ ") ? "⬜ " + t.slice("☑️ ".length)
  : t.startsWith("⬜ ") ? "☑️ " + t.slice("⬜ ".length) : t);

export function instantActions(u, chat) {
  const cq = u.callback_query;
  if (cq) {
    const msg = cq.message || {};
    if (String((msg.chat || {}).id) !== chat) return [];
    const data = cq.data || "";
    const kind = data.split(":")[0];
    const qid = (data.split(":")[1] || "");
    const mid = msg.message_id;
    let rows = ((msg.reply_markup || {}).inline_keyboard) || [];
    const btn = rows.flat().find((b) => b.callback_data === data);
    const label = btn ? btn.text || "" : "";
    if (kind === "qm") {
      rows = rows.map((r) => r.map((b) => (b.callback_data === data ? { ...b, text: flip(b.text || "") } : b)));
      const n = rows.flat().filter((b) => (b.callback_data || "").startsWith("qm:") && (b.text || "").startsWith("☑️ ")).length;
      const done = n ? `✅ Done (${n} picked)` : "✅ Done (tick one or more first)";
      rows = rows.map((r) => r.map((b) => ((b.callback_data || "").startsWith("qd:") ? { ...b, text: done } : b)));
      return [["answerCallbackQuery", { callback_query_id: cq.id }],
        ["editMessageReplyMarkup", { chat_id: chat, message_id: mid, reply_markup: { inline_keyboard: rows } }]];
    }
    if (SAVING.includes(kind)) {
      const shown = label.replace(/^[^\p{L}\p{N}]+\s*/u, "").trim() || "your answer";
      return [["answerCallbackQuery", { callback_query_id: cq.id, text: `Saved: ${shown}`.slice(0, 190) }],
        ["editMessageReplyMarkup", { chat_id: chat, message_id: mid, reply_markup: {
          inline_keyboard: [[{ text: `⏳ ${shown.slice(0, 50)}: saving`, callback_data: `qz:${qid}` }]] } }]];
    }
    if (kind === "qr") {
      return [["answerCallbackQuery", { callback_query_id: cq.id }],
        ["sendMessage", { chat_id: chat, reply_to_message_id: mid,
          text: `✍️ Type your answer to the question above [#${qid}]`,
          reply_markup: { force_reply: true, input_field_placeholder: "Type your answer" } }]];
    }
    return [["answerCallbackQuery", { callback_query_id: cq.id }]];
  }
  const msg = u.message || {};
  if (String((msg.chat || {}).id) === chat && msg.text && msg.reply_to_message) {
    return [["setMessageReaction", { chat_id: chat, message_id: msg.message_id,
      reaction: [{ type: "emoji", emoji: "👍" }] }]];
  }
  return [];
}

async function tg(env, method, payload) {
  try {
    await fetch(`https://api.telegram.org/bot${env.TG_TOKEN}/${method}`, {
      method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(payload) });
  } catch (e) { /* the laptop's save still turns the message ✅ */ }
}

export default {
  async fetch(req, env) {
    const path = new URL(req.url).pathname;
    const queue = env.QUEUE.get(env.QUEUE.idFromName("taps"));
    if (path === "/tg" && req.method === "POST") {
      if (req.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.TG_SECRET) {
        return new Response("forbidden", { status: 403 });
      }
      const u = await req.json();
      const chat = String(env.CHAT_ID);
      const cqChat = String((((u.callback_query || {}).message || {}).chat || {}).id || "");
      const msgChat = String(((u.message || {}).chat || {}).id || "");
      if (cqChat !== chat && msgChat !== chat) return new Response("ok");  // not the operator's chat
      await queue.fetch("https://q/put", { method: "POST", body: JSON.stringify(u) });  // stored before anything else
      for (const [method, payload] of instantActions(u, chat)) await tg(env, method, payload);
      return new Response("ok");
    }
    if (req.headers.get("Authorization") !== `Bearer ${env.RELAY_KEY}`) {
      return new Response("forbidden", { status: 403 });
    }
    if (path === "/updates" && req.method === "GET") return queue.fetch("https://q/list");
    if (path === "/ack" && req.method === "POST") {
      return queue.fetch("https://q/ack", { method: "POST", body: await req.text() });
    }
    return new Response("not found", { status: 404 });
  },
};
