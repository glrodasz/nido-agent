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
 * the age bans that have lifted. Each row opens the title's full card. */
export default function HiddenTitles({ marks, onMark, profile, savedKeys, onToggleSave }: Props) {
  const [pending, track] = usePending();
  const row = useTitleRows({ marks, onMark, profile, savedKeys, onToggleSave });
  const groups = hiddenGroups(marks);

  const action = (m: TitleMark, id: string, label: string, change: MarkChange) => (
    <button
      type="button"
      class="btn btn-small hidden-act"
      aria-busy={pending === `${id}:${m.key}`}
      disabled={pending !== null}
      onClick={() => track(`${id}:${m.key}`, () => onMark(info(fromMark(m)), change))}
    >
      {pending === `${id}:${m.key}` && <Spinner />}
      {label}
    </button>
  );

  // Every closed row carries one action of one width, so the rows line up across groups; what
  // only some titles can do ("hide at every age") waits in the open card.
  const undo = (reason: HiddenReason, m: TitleMark) =>
    reason === "disliked"
      ? action(m, "like", t.hidden.suggestAgain, { disliked_adults: false, disliked_child: false })
      : action(m, "clear", reason === "lifted" ? t.hidden.clear : t.hidden.suggestAgain, {
          ban: null,
        });

  const cardActions = (reason: HiddenReason, m: TitleMark) => (
    <>
      {reason === "age" && action(m, "always", t.hidden.hideAlways, { ban: { scope: "always" } })}
      {undo(reason, m)}
    </>
  );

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
    <section class="panel hidden-titles">
      <h2 class="section-title">{t.hidden.title}</h2>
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
