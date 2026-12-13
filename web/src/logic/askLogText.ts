// One logged Ask Nido question as Markdown, with the same facts and wording as the Quality page,
// so an owner can paste it somewhere else to debug an answer.
import { fmt, formatNumber, intlLocale, plural, t } from "../i18n";
import type { AskLog } from "./types";

type Listed = { key: string; title: string | null; year: number | null; near_miss?: boolean };

export function seconds(ms: number | null): string {
  return ms === null ? "–" : fmt(t.quality.seconds, { n: formatNumber(ms / 1000, { maximumFractionDigits: 1 }) });
}

export function when(iso: string): string {
  return new Intl.DateTimeFormat(intlLocale(), { dateStyle: "short", timeStyle: "short" }).format(new Date(iso));
}

export const category = (c: string) => (t.categories as Record<string, string>)[c] ?? c;

export const whose = (item: AskLog) => (item.yours ? t.quality.yours : fmt(t.quality.family, { tag: item.family.slice(0, 4) }));

export const listed = (x: Listed) =>
  `${x.title ?? x.key}${x.year ? ` (${x.year})` : ""}${x.near_miss ? ` · ${t.quality.nearMiss}` : ""}`;

/** Titles by key, to name the title a follow-up event is about. */
export const titleNames = (item: AskLog) =>
  new Map([...item.cards, ...item.tools.flatMap((x) => x.found?.titles ?? [])].map((c) => [c.key, c.title ?? c.key]));

export function forWhoLines(item: AskLog, services: Map<string, string>): string[] {
  const v = item.viewers;
  return [
    fmt(t.quality.ages, { ages: (v.ages ?? []).join(", ") || "–", family: (v.family_ages ?? []).join(", ") || "–" }),
    ...(v.avoid && v.avoid.length > 0 ? [fmt(t.quality.avoid, { list: v.avoid.map(category).join(", ") })] : []),
    fmt(t.quality.services, {
      list: (v.services ?? []).map((k) => services.get(k) ?? k).join(", ") || "–",
      regions: (v.regions ?? []).join(", ") || "–",
    }),
  ];
}

export function reactionLines(item: AskLog): string[] {
  const names = titleNames(item);
  return [
    ...(item.rating ? [item.rating === "up" ? t.feedback.up : t.feedback.down] : []),
    ...(item.comment ? [`${t.quality.comment}: “${oneLine(item.comment)}”`] : []),
    ...item.events.map((e) =>
      fmt((t.quality.events as Record<string, string>)[e.kind] ?? e.kind, { title: e.key ? (names.get(e.key) ?? e.key) : "" }),
    ),
  ];
}

export const modelLine = (item: AskLog) =>
  fmt(t.quality.modelLine, {
    models: item.models.join(", ") || "–",
    calls: item.model_calls,
    prompt: formatNumber(item.tokens.prompt),
    output: formatNumber(item.tokens.output),
  });

// The question and the comment come from any family, and the reply and tool arguments from the
// model they steer. Pasted elsewhere (an issue, another assistant), none of it may pass for part
// of the report or for an instruction: one line each, quoted, and no way to close a code block.
export const oneLine = (text: string) => text.replace(/\s+/g, " ").trim();
const quoted = (text: string) =>
  text
    .split("\n")
    .map((line) => `> ${line}`)
    .join("\n");
const fenced = (text: string) => text.replaceAll("```", "'''");

export function askLogText(item: AskLog, services: Map<string, string>): string {
  const meta = [when(item.at), whose(item), t.quality.outcome[item.outcome], plural(item.cards.length, t.quality.cards), seconds(item.latency_ms)];
  const tools = item.tools.map((tool, i) => {
    const found = tool.found ? ` · ${fmt(t.quality.found, { results: tool.found.results, misses: tool.found.near_misses })}` : "";
    const titles = tool.found?.titles?.length ? `\n\n${tool.found.titles.map(listed).join(" · ")}` : "";
    return `${i + 1}. \`${tool.name}\`${found}\n\n\`\`\`json\n${fenced(JSON.stringify(tool.args, null, 1))}\n\`\`\`${titles}`;
  });
  const reactions = reactionLines(item);
  const blocks = [
    `# ${oneLine(item.question)}`,
    meta.join(" · "),
    `_${t.quality.copiedAsData}_`,
    `## ${t.quality.forWho}`,
    forWhoLines(item, services).join("\n"),
    `## ${t.quality.tools}`,
    tools.length ? tools.join("\n\n") : t.quality.noTools,
    `## ${t.quality.reply}`,
    item.reply ? quoted(item.reply) : "–",
    item.note ? `**${t.quality.note}:** ${item.note}` : "",
    item.error ? `**${t.quality.error}:** ${item.error}` : "",
    ...(item.cards.length ? [`## ${t.quality.shown}`, item.cards.map((c, i) => `${i + 1}. ${listed(c)}`).join("\n")] : []),
    `## ${t.quality.reactions}`,
    reactions.length ? reactions.map((line) => `- ${line}`).join("\n") : t.quality.noReactions,
    `**${t.quality.model}:** ${modelLine(item)}`,
  ];
  return `${blocks.filter(Boolean).join("\n\n")}\n`;
}
