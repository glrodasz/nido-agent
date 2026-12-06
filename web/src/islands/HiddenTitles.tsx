import { fmt, t } from "../i18n";
import type { TitleInfo } from "../logic/api";
import { type HiddenReason, hiddenGroups } from "../logic/format";
import type { MarkChange, Profile, TitleMark, TitleResult } from "../logic/types";
import Icon, { type IconName } from "./Icon";
import Spinner, { usePending } from "./Spinner";
import { fromMark, info, useTitleRows } from "./TitleRows";

interface Props {
  marks: TitleMark[];
  onMark: (info: TitleInfo, change: MarkChange) => Promise<void>;
  profile: Profile;
  savedKeys: Set<string>;
  onToggleSave: (result: TitleResult) => Promise<void>;
}

const GROUP_ICON: Record<HiddenReason, IconName> = {
  always: "eye-off",
  age: "eye-off",
  disliked: "thumbs-down",
  lifted: "eye",
};

/** Every title the family told Nido not to suggest or marked as not liked, grouped by why, and
 * the age bans that have lifted. Like the Watchlist, the list sits on the page with no panel around
 * it: each title is its own card, and that card is what grows when it opens. */
export default function HiddenTitles({ marks, onMark, profile, savedKeys, onToggleSave }: Props) {
  const [pending, track] = usePending();
  const row = useTitleRows({ marks, onMark, profile, savedKeys, onToggleSave });
  const groups = hiddenGroups(marks);

  const busy = pending !== null;
  // As in the Watchlist: taking a title off a list is a quiet link, so every closed row carries
  // one small action and the rows line up across groups.
  const undo = (reason: HiddenReason, m: TitleMark) => {
    const id = `undo:${m.key}`;
    const change: MarkChange =
      reason === "disliked" ? { disliked_adults: false, disliked_child: false } : { ban: null };
    return (
      <button
        type="button"
        class="link link-quiet"
        aria-busy={pending === id}
        disabled={busy}
        onClick={() => track(id, () => onMark(info(fromMark(m)), change))}
      >
        {pending === id && <Spinner />}
        {reason === "lifted" ? t.hidden.clear : t.hidden.suggestAgain}
      </button>
    );
  };

  // What only some titles can do waits in the open card. A hidden title's card already offers
  // "Suggest again" in its own note, so the footer does not repeat it.
  const cardActions = (reason: HiddenReason, m: TitleMark) => {
    const id = `always:${m.key}`;
    const banned = reason === "always" || reason === "age";
    return (
      <>
        {reason === "age" && (
          <button
            type="button"
            class="key key-small"
            aria-busy={pending === id}
            disabled={busy}
            onClick={() =>
              track(id, () => onMark(info(fromMark(m)), { ban: { scope: "always" } }))
            }
          >
            {pending === id ? <Spinner /> : <Icon name="eye-off" />}
            {t.hidden.hideAlways}
          </button>
        )}
        {banned ? null : undo(reason, m)}
      </>
    );
  };

  // The heading says why a group is hidden; a pill adds what differs from row to row.
  const pills = (reason: HiddenReason, m: TitleMark) => {
    const age = { age: m.ban?.until_age ?? "" };
    const labels =
      reason === "age"
        ? [fmt(t.hidden.untilAge, age)]
        : reason === "lifted"
          ? [fmt(t.hidden.wasUntilAge, age)]
          : reason === "disliked"
            ? [
                m.disliked_adults && t.marks.dislikedAdults,
                m.disliked_child && t.marks.dislikedChild,
              ].filter(Boolean)
            : [];
    if (labels.length === 0) return null;
    return (
      <span class="why-pills">
        {labels.map((label) => (
          <span key={label} class={`why-pill why-${reason}`}>
            {label}
          </span>
        ))}
      </span>
    );
  };

  return (
    <section class="hidden-titles">
      <h2 class="section-title section-title-icon">
        <Icon name="eye-off" /> {t.hidden.title}
      </h2>
      {groups.length === 0 ? (
        <p class="muted">{t.hidden.none}</p>
      ) : (
        groups.map(({ reason, marks: group }) => (
          <section key={reason} class="hidden-group">
            <h3 class={`hidden-why why-${reason}`}>
              <Icon name={GROUP_ICON[reason]} />
              {t.hidden.groups[reason]}
              <span class="hidden-count">{group.length}</span>
            </h3>
            <ul class="watchlist">
              {group.map((m) => row(fromMark(m), undo(reason, m), pills(reason, m), cardActions(reason, m)))}
            </ul>
          </section>
        ))
      )}
    </section>
  );
}
