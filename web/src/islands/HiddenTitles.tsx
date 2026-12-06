import { useState } from "preact/hooks";
import { fmt, t } from "../i18n";
import type { TitleInfo } from "../logic/api";
import { type HiddenReason, hiddenGroups } from "../logic/format";
import type { MarkChange, Profile, TitleMark, TitleResult } from "../logic/types";
import ConfirmDialog from "./ConfirmDialog";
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

interface Asking {
  info: TitleInfo;
  change: MarkChange;
  body: string;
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
  const ask = async (info: TitleInfo, change: MarkChange, body: string) =>
    setAsking({ info, change, body });

  // The open card has its own "Suggest again" link, which asks first here too.
  const onCardMark = (info: TitleInfo, change: MarkChange) =>
    change.ban === null && markByKey.get(`${info.media_type}:${info.tmdb_id}`)?.ban_active
      ? ask(info, change, t.hidden.confirmBody)
      : onMark(info, change);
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
            : ask(
                info(fromMark(m)),
                change,
                reason === "disliked" ? t.hidden.confirmDislikedBody : t.hidden.confirmBody,
              )
        }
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

  if (groups.length === 0) return null;
  const count = groups.reduce((n, g) => n + g.marks.length, 0);

  return (
    <details class="hidden-titles">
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
          <ul class="watchlist">
            {group.map((m) =>
              row(fromMark(m), undo(reason, m), pills(reason, m), cardActions(reason, m)),
            )}
          </ul>
        </section>
      ))}
      {asking && (
        <ConfirmDialog
          title={fmt(t.hidden.confirmTitle, { title: asking.info.title })}
          body={asking.body}
          confirmLabel={t.hidden.suggestAgain}
          onConfirm={() => onMark(asking.info, asking.change).finally(() => setAsking(null))}
          onClose={() => setAsking(null)}
        />
      )}
    </details>
  );
}
