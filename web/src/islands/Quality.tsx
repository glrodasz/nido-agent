import { useEffect, useMemo, useRef, useState } from "preact/hooks";
import { api } from "../logic/api";
import { copyText } from "../logic/copyText";
import { askLogText, forWhoLines, listed, modelLine, reactionLines, seconds, when, whose } from "../logic/askLogText";
import type { AppConfig, AskLog, QualityReport } from "../logic/types";
import { fmt, formatNumber, plural, t } from "../i18n";
import Icon from "./Icon";
import Markdown from "./Markdown";
import Spinner from "./Spinner";

const PERIODS = [1, 7, 30] as const;
type Filter = "all" | "down" | "failed" | "noCards" | "quiet";
const FILTERS: Filter[] = ["all", "down", "failed", "noCards", "quiet"];
const FAILED = new Set(["too_slow", "busy", "no_answer"]);

const failed = (item: AskLog) => FAILED.has(item.outcome);
const acted = (item: AskLog) => item.events.some((e) => e.kind !== "asked_again");

const KEEP: Record<Filter, (item: AskLog) => boolean> = {
  all: () => true,
  down: (i) => i.rating === "down",
  failed,
  noCards: (i) => !failed(i) && i.cards.length === 0,
  quiet: (i) => !failed(i) && !acted(i) && i.rating === null,
};

const COPIED_MS = 2000;

/** Nido's owners only: every Ask Nido question of the last days, to judge the answers. */
export default function Quality({ config }: { config: AppConfig }) {
  const [days, setDays] = useState<number>(7);
  const [report, setReport] = useState<QualityReport | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [filter, setFilter] = useState<Filter>("all");

  useEffect(() => {
    let stale = false;
    setLoading(true);
    setError(null);
    api.quality(days).then(
      (r) => !stale && setReport(r),
      (err) => !stale && setError(err instanceof Error ? err.message : t.quality.failed),
    ).finally(() => !stale && setLoading(false));
    return () => {
      stale = true;
    };
  }, [days]);

  const items = useMemo(() => (report?.items ?? []).filter(KEEP[filter]), [report, filter]);
  const services = new Map(config.services.map((s) => [s.key, s.name]));
  const s = report?.summary;

  return (
    <section class="panel quality" aria-labelledby="quality-title">
      <div class="quality-head">
        <div>
          <h2 id="quality-title" class="section-title">
            {t.quality.title}
          </h2>
          <p class="quality-intro">{t.quality.intro}</p>
        </div>
        <div class="segmented" role="group" aria-label={t.quality.period}>
          {PERIODS.map((n) => (
            <button
              key={n}
              type="button"
              class={days === n ? "active" : ""}
              aria-pressed={days === n}
              disabled={loading}
              onClick={() => setDays(n)}
            >
              {loading && days === n ? <Spinner /> : null}
              {plural(n, t.quality.days)}
            </button>
          ))}
        </div>
      </div>

      {error && (
        <p class="error" role="alert">
          {error}
        </p>
      )}
      {!report && loading && (
        <p class="loading" role="status">
          <Spinner />
          {t.quality.loading}
        </p>
      )}

      {s && (
        <dl class={`quality-stats${loading ? " is-stale" : ""}`}>
          {(
            [
              [t.quality.stats.questions, formatNumber(s.questions)],
              [t.quality.stats.families, formatNumber(s.families)],
              [t.quality.stats.helpful, formatNumber(s.up)],
              [t.quality.stats.notHelpful, formatNumber(s.down)],
              [t.quality.stats.failed, formatNumber(s.failed)],
              [t.quality.stats.noCards, formatNumber(s.no_cards)],
              [t.quality.stats.acted, formatNumber(s.acted)],
              [t.quality.stats.fallback, formatNumber(s.fallback)],
              [t.quality.stats.median, seconds(s.median_ms)],
              [t.quality.stats.slowest, seconds(s.slowest_ms)],
            ] as const
          ).map(([label, value]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      )}

      {report && (
        <>
          <div class="chips quality-filters" role="group" aria-label={t.quality.filters.label}>
            {FILTERS.map((f) => (
              <button
                key={f}
                type="button"
                class={`chip-btn${filter === f ? " chip-on" : ""}`}
                aria-pressed={filter === f}
                onClick={() => setFilter(f)}
              >
                {t.quality.filters[f]} · {formatNumber(report.items.filter(KEEP[f]).length)}
              </button>
            ))}
          </div>
          {items.length === 0 ? (
            <p class="quality-empty">{t.quality.empty}</p>
          ) : (
            <ol class={`quality-list${loading ? " is-stale" : ""}`}>
              {items.map((item) => (
                <QualityItem key={item.id} item={item} services={services} />
              ))}
            </ol>
          )}
        </>
      )}
    </section>
  );
}

function CopyEntry({ item, services }: { item: AskLog; services: Map<string, string> }) {
  const [state, setState] = useState<"idle" | "copied" | "failed">("idle");
  const [manual, setManual] = useState<string | null>(null);
  const timer = useRef<ReturnType<typeof setTimeout>>();
  const manualRef = useRef<HTMLTextAreaElement>(null);

  useEffect(() => () => clearTimeout(timer.current), []);
  useEffect(() => manualRef.current?.select(), [manual]);

  async function copy() {
    clearTimeout(timer.current);
    let text: string;
    try {
      text = askLogText(item, services);
    } catch {
      setState("failed");
      return;
    }
    if (await copyText(text)) {
      setState("copied");
      timer.current = setTimeout(() => setState("idle"), COPIED_MS);
    } else {
      // Nothing reached the clipboard: the text shows, selected, to copy by hand.
      setManual(text);
      setState("failed");
    }
  }

  return (
    <div class="quality-copy">
      <button type="button" class={`btn btn-small${state === "copied" ? " is-copied" : ""}`} onClick={copy}>
        <Icon name={state === "copied" ? "check" : "copy"} />
        {state === "copied" ? t.quality.copied : t.quality.copy}
      </button>
      <span class="sr-only" role="status">
        {state === "copied" ? t.quality.copied : ""}
      </span>
      {state === "failed" && (
        <span class="error" role="alert">
          {t.quality.copyFailed}
        </span>
      )}
      {state === "failed" && manual !== null && (
        <textarea ref={manualRef} class="quality-copy-manual" readOnly rows={6} value={manual} aria-label={t.quality.copy} />
      )}
    </div>
  );
}

function QualityItem({ item, services }: { item: AskLog; services: Map<string, string> }) {
  const reactions = reactionLines(item);
  return (
    <li class={`quality-item${failed(item) ? " is-failed" : ""}`}>
      <details>
        <summary>
          <span class="quality-meta">
            <span>{when(item.at)}</span>
            <span>{whose(item)}</span>
            <span class={`quality-outcome outcome-${item.outcome}`}>{t.quality.outcome[item.outcome]}</span>
            {item.rating && (
              <span class={`quality-rating rating-${item.rating}`} aria-label={item.rating === "up" ? t.feedback.up : t.feedback.down}>
                <Icon name={item.rating === "up" ? "thumbs-up" : "thumbs-down"} />
              </span>
            )}
            <span>
              {plural(item.cards.length, t.quality.cards)} · {seconds(item.latency_ms)}
            </span>
          </span>
          <span class="quality-question">{item.question}</span>
          {item.comment && <span class="quality-comment">“{item.comment}”</span>}
        </summary>

        <div class="quality-body">
          <CopyEntry item={item} services={services} />
          <section>
            <h3>{t.quality.forWho}</h3>
            {forWhoLines(item, services).map((line) => (
              <p key={line}>{line}</p>
            ))}
          </section>

          <section>
            <h3>{t.quality.tools}</h3>
            {item.tools.length === 0 ? (
              <p>{t.quality.noTools}</p>
            ) : (
              <ol class="quality-tools">
                {item.tools.map((tool, i) => (
                  <li key={i}>
                    <code class="quality-tool-name">{tool.name}</code>
                    {tool.found && (
                      <span class="quality-found">
                        {fmt(t.quality.found, { results: tool.found.results, misses: tool.found.near_misses })}
                      </span>
                    )}
                    <pre>{JSON.stringify(tool.args, null, 1)}</pre>
                    {tool.found?.titles && <p class="quality-titles">{tool.found.titles.map(listed).join(" · ")}</p>}
                  </li>
                ))}
              </ol>
            )}
          </section>

          <section>
            <h3>{t.quality.reply}</h3>
            {item.reply ? <Markdown text={item.reply} /> : <p>–</p>}
            {item.note && (
              <p>
                <strong>{t.quality.note}:</strong> {item.note}
              </p>
            )}
            {item.error && (
              <p class="error">
                <strong>{t.quality.error}:</strong> {item.error}
              </p>
            )}
          </section>

          {item.cards.length > 0 && (
            <section>
              <h3>{t.quality.shown}</h3>
              <ol class="quality-cards">
                {item.cards.map((c) => (
                  <li key={c.key}>{listed(c)}</li>
                ))}
              </ol>
            </section>
          )}

          <section>
            <h3>{t.quality.reactions}</h3>
            {reactions.length === 0 ? (
              <p>{t.quality.noReactions}</p>
            ) : (
              <ul class="quality-events">
                {reactions.map((line, i) => (
                  <li key={i}>{line}</li>
                ))}
              </ul>
            )}
          </section>

          <p class="quality-model">
            <strong>{t.quality.model}:</strong> {modelLine(item)}
          </p>
        </div>
      </details>
    </li>
  );
}
