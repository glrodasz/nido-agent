import { useId, useState } from "preact/hooks";
import { fmt, t } from "../i18n";
import { MAX_CHILD_AGE, banLabel, defaultBanUntil } from "../logic/format";
import type { MarkChange, TitleMark } from "../logic/types";
import Icon, { type IconName } from "./Icon";
import Spinner, { usePending } from "./Spinner";

interface Props {
  mark: TitleMark | null;
  youngest: number;
  baselineAge: number | null;
  onMark: (change: MarkChange) => Promise<void>;
}

const VOTES = () =>
  [
    ["seen", t.marks.seen, "eye"],
    ["rewatch", t.marks.rewatch, "repeat"],
  ] as const;

/** One verdict per audience: liked, disliked or neither. Pressing one side clears the other. */
const VERDICTS = () =>
  [
    [
      ["liked_adults", t.marks.likedAdults, "heart"],
      ["disliked_adults", t.marks.dislikedAdults, "thumbs-down"],
    ],
    [
      ["liked_child", t.marks.likedChild, "smile"],
      ["disliked_child", t.marks.dislikedChild, "frown"],
    ],
  ] as const;

/** Seen, "on repeat", the two liked / didn't like verdicts and "don't suggest this" for one title. */
export default function TitleMarks({ mark, youngest, baselineAge, onMark }: Props) {
  const [choosing, setChoosing] = useState(false);
  // Profiles stop at 17, so a 17-year-old's ban can only be for every age.
  const canAgeBan = youngest < MAX_CHILD_AGE;
  const [scope, setScope] = useState<"age" | "always">(canAgeBan ? "age" : "always");
  const [untilAge, setUntilAge] = useState(() => defaultBanUntil(youngest, baselineAge));
  const [pending, track] = usePending();
  const busy = pending !== null;
  const group = useId();

  function change(key: string, next: MarkChange) {
    return track(key, async () => {
      await onMark(next);
      setChoosing(false);
    });
  }

  function toggle(
    field: string,
    label: string,
    icon: IconName,
    on: boolean,
    next: MarkChange,
    title: string,
    negative = false,
  ) {
    return (
      <button
        key={field}
        type="button"
        class={["key mark", negative ? "mark-no" : "", on ? "key-on" : ""].filter(Boolean).join(" ")}
        aria-pressed={on}
        aria-label={label}
        title={title}
        disabled={busy}
        aria-busy={pending === field}
        onClick={() => change(field, next)}
      >
        {pending === field ? <Spinner /> : <Icon name={icon} filled={on && icon === "heart"} />}
        <span class="mark-label">{label}</span>
      </button>
    );
  }

  if (mark?.ban && mark.ban_active) {
    return (
      <div class="marks">
        <p class="notice notice-warn hidden-note">
          <Icon name="eye-off" />
          {fmt(t.marks.hiddenNote, { label: banLabel(mark.ban, true) })}{" "}
          <button
            type="button"
            class="link link-quiet"
            disabled={busy}
            aria-busy={pending === "undo"}
            onClick={() => change("undo", { ban: null })}
          >
            {pending === "undo" && <Spinner />}
            {t.marks.undo}
          </button>
        </p>
      </div>
    );
  }

  const ages = Array.from({ length: MAX_CHILD_AGE - youngest }, (_, i) => youngest + 1 + i);
  return (
    <div class="marks">
      <div class="mark-row" role="group" aria-label={t.marks.group}>
        {VOTES().map(([field, label, icon]) => {
          const on = Boolean(mark?.[field]);
          // A favourite to rewatch has been seen, so turning it on marks it seen too.
          const next = field === "rewatch" && !on ? { rewatch: true, seen: true } : { [field]: !on };
          return toggle(field, label, icon, on, next, field === "rewatch" ? t.marks.rewatchHint : label);
        })}
        {VERDICTS().map(([yes, no]) => (
          <span key={yes[0]} class="mark-pair">
            {[yes, no].map(([field, label, icon]) => {
              const on = Boolean(mark?.[field]);
              return toggle(field, label, icon, on, { [field]: !on }, label, field === no[0]);
            })}
          </span>
        ))}
        <button
          type="button"
          class={choosing ? "key mark key-on" : "key mark"}
          aria-expanded={choosing}
          aria-label={t.marks.dontSuggest}
          title={t.marks.dontSuggest}
          disabled={busy}
          onClick={() => setChoosing(!choosing)}
        >
          <Icon name="eye-off" />
          <span class="mark-label">
            {/* Phones give this button a full row, so it can say what the choice is. */}
            {canAgeBan ? (
              <>
                <span class="dont-short">{t.marks.dontSuggest}</span>
                <span class="dont-long">{t.marks.dontSuggestLong}</span>
              </>
            ) : (
              t.marks.dontSuggest
            )}
          </span>
        </button>
      </div>
      {(mark?.disliked_adults || mark?.disliked_child) && (
        <p class="muted disliked-note">{t.marks.dislikedNote}</p>
      )}
      {choosing && (
        <fieldset class="ban-choice">
          <legend class="sr-only">{t.marks.howLong}</legend>
          {canAgeBan && (
            <label>
              <input
                type="radio"
                name={group}
                checked={scope === "age"}
                onChange={() => setScope("age")}
              />
              {t.marks.untilYoungest}{" "}
              <select
                value={untilAge}
                aria-label={t.marks.age}
                onChange={(e) => {
                  setScope("age");
                  setUntilAge(Number(e.currentTarget.value));
                }}
              >
                {ages.map((a) => (
                  <option key={a} value={a}>
                    {a}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label>
            <input
              type="radio"
              name={group}
              checked={scope === "always"}
              onChange={() => setScope("always")}
            />
            {t.marks.anyAge}
          </label>
          <div class="actions">
            <button
              type="button"
              class="btn btn-small btn-primary"
              disabled={busy}
              aria-busy={pending === "ban"}
              onClick={() =>
                change("ban", {
                  ban: scope === "always" ? { scope } : { scope, until_age: untilAge },
                })
              }
            >
              {pending === "ban" && <Spinner />}
              {t.marks.hide}
            </button>
            <button
              type="button"
              class="link link-quiet"
              disabled={busy}
              onClick={() => setChoosing(false)}
            >
              {t.marks.cancel}
            </button>
          </div>
        </fieldset>
      )}
    </div>
  );
}
