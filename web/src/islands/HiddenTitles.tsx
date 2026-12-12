import { useState } from "preact/hooks";
import { fmt, t } from "../i18n";
import type { TitleInfo } from "../logic/api";
import { type HiddenReason, hiddenGroups } from "../logic/format";
import type { MarkChange, Profile, TitleMark, TitleResult } from "../logic/types";
import ConfirmDialog from "./ConfirmDialog";
import Icon, { type IconName } from "./Icon";
import PagedList from "./PagedList";
import Spinner, { usePending } from "./Spinner";
import { fromMark, info, useTitleRows } from "./TitleRows";
import TitleSummary from "./TitleSummary";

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

interface Asking {
  mark: TitleMark;
  reason: HiddenReason;
  change: MarkChange;
}

/** Every title the family told Nido not to suggest or marked as not liked, grouped by why, and
 * the age bans that have lifted. It closes the Watchlist tab as a section that stays folded until
 * asked for; like the lists above it, each title is its own card with no panel around them. */
export default function HiddenTitles({ marks, onMark, profile, savedKeys, onToggleSave }: Props) {
  const [pending, track] = usePending();
  const [asking, setAsking] = useState<Asking | null>(null);
  const groups = hiddenGroups(marks);
  const markByKey = new Map(marks.map((m) => [m.key, m]));

  // Suggesting a title again puts it back in every search, so it asks first. The dialog's own
  // button is the one that waits on the server, so the link that opened it never spins.
  const ask = async (mark: TitleMark, reason: HiddenReason, change: MarkChange) =>
    setAsking({ mark, reason, change });

  // The open card has its own "Suggest again" link, which asks first here too.
  const onCardMark = (info: TitleInfo, change: MarkChange) => {
    const mark = markByKey.get(`${info.media_type}:${info.tmdb_id}`);
    return change.ban === null && mark?.ban?.scope && mark.ban_active
      ? ask(mark, mark.ban.scope, change)
      : onMark(info, change);
  };
  const row = useTitleRows({ marks, onMark: onCardMark, profile, savedKeys, onToggleSave });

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
        onClick={() =>
          reason === "lifted"
            ? track(id, () => onMark(info(fromMark(m)), change))
            : ask(m, reason, change)
        }
      >
        {pending === id && <Spinner />}
        {reason === "lifted" ? t.hidden.clear : t.hidden.suggestAgain}
      </button>
    );
  };

  // The open card already has "Suggest again" and "Hide always" in its own note, and the
  // dislike buttons among its marks; only a lifted ban has nothing there to clear it.
  const cardActions = (reason: HiddenReason, m: TitleMark) =>
    reason === "lifted" ? undo(reason, m) : null;

  // The heading says why a group is hidden; a pill adds what differs from row to row. The
  // dialog has no heading over it, so there (`alone`) a ban for every age gets its pill too.
  const pills = (reason: HiddenReason, m: TitleMark, alone = false) => {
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
            : alone
              ? [t.ban.always]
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

  if (groups.length === 0) return null;
  const count = groups.reduce((n, g) => n + g.marks.length, 0);

  return (
    <details class="fold-section hidden-titles">
      <summary>
        <h2 class="section-title section-title-icon">
          <Icon name="eye-off" /> {t.hidden.title}
        </h2>
        <span class="hidden-count">{count}</span>
        <span class="hidden-chev">
          <Icon name="chevron-down" />
        </span>
      </summary>
      <p class="muted">{t.hidden.body}</p>
      {groups.map(({ reason, marks: group }) => (
        <section key={reason} class="hidden-group">
          <h3 class={`hidden-why why-${reason}`}>
            <Icon name={GROUP_ICON[reason]} />
            {t.hidden.groups[reason]}
            <span class="hidden-count">{group.length}</span>
          </h3>
          <PagedList items={group} label={t.hidden.groups[reason]}>
            {(m) => row(fromMark(m), undo(reason, m), pills(reason, m), cardActions(reason, m))}
          </PagedList>
        </section>
      ))}
      {asking && (
        <ConfirmDialog
          title={fmt(t.hidden.confirmTitle, { title: asking.mark.name })}
          body={asking.reason === "disliked" ? t.hidden.confirmDislikedBody : t.hidden.confirmBody}
          confirmLabel={t.hidden.suggestAgain}
          onConfirm={() =>
            onMark(info(fromMark(asking.mark)), asking.change).finally(() => setAsking(null))
          }
          onClose={() => setAsking(null)}
        >
          <TitleSummary entry={fromMark(asking.mark)}>
            {pills(asking.reason, asking.mark, true)}
          </TitleSummary>
        </ConfirmDialog>
      )}
    </details>
  );
}
