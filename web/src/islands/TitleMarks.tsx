import { useId, useState } from "preact/hooks";
import { fmt, t } from "../i18n";
import { MAX_CHILD_AGE, banLabel, defaultBanUntil } from "../logic/format";
import type { MarkChange, TitleMark } from "../logic/types";
import Icon, { type IconName } from "./Icon";
import Spinner, { usePending } from "./Spinner";

interface Props {
  mark: TitleMark | null;
  onMark: (change: MarkChange) => Promise<void>;
}

interface BanProps {
  youngest: number;
  baselineAge: number | null;
  onMark: (change: MarkChange) => Promise<void>;
  onDone: () => void;
}

/** Whether "don't suggest" can last until an age: profiles stop at 17, so a 17-year-old's ban
 * can only be for every age. */
export const canAgeBan = (youngest: number) => youngest < MAX_CHILD_AGE;

/** How long to hide a title: until the youngest reaches an age, or for every age. Opened by the
 * card's "Don't suggest" link. */
export function BanChoice({ youngest, baselineAge, onMark, onDone }: BanProps) {
  const [scope, setScope] = useState<"age" | "always">(canAgeBan(youngest) ? "age" : "always");
  const [untilAge, setUntilAge] = useState(() => defaultBanUntil(youngest, baselineAge));
  const [pending, track] = usePending();
  const busy = pending !== null;
  const group = useId();
  const ages = Array.from({ length: MAX_CHILD_AGE - youngest }, (_, i) => youngest + 1 + i);
  const change = (key: string, next: MarkChange) =>
    track(key, async () => {
      await onMark(next);
      onDone();
    });
  return (
    <fieldset class="ban-choice">
      <legend class="sr-only">{t.marks.howLong}</legend>
      {canAgeBan(youngest) && (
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
          onClick={onDone}
        >
          {t.marks.cancel}
        </button>
      </div>
    </fieldset>
  );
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

/** Seen, "on repeat" and the two liked / didn't like verdicts for one title. "Don't suggest" is
 * the card's own link (see BanChoice); once a title is hidden, this says so and offers to undo it or,
 * for a ban until an age, to hide it for good. */
export default function TitleMarks({ mark, onMark }: Props) {
  const [pending, track] = usePending();
  const busy = pending !== null;

  function change(key: string, next: MarkChange) {
    return track(key, () => onMark(next));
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
          {mark.ban.scope === "age" && (
            <>
              <span class="hidden-note-sep" aria-hidden="true">
                ·
              </span>
              <button
                type="button"
                class="link link-quiet"
                disabled={busy}
                aria-busy={pending === "always"}
                onClick={() => change("always", { ban: { scope: "always" } })}
              >
                {pending === "always" && <Spinner />}
                {t.marks.hideAlways}
              </button>
            </>
          )}
        </p>
      </div>
    );
  }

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
      </div>
      {(mark?.disliked_adults || mark?.disliked_child) && (
        <p class="muted disliked-note">{t.marks.dislikedNote}</p>
      )}
    </div>
  );
}
