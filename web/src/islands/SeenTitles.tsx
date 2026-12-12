import { fmt, t } from "../i18n";
import type { TitleInfo } from "../logic/api";
import { seenDate, seenTitles } from "../logic/format";
import type { MarkChange, Profile, TitleMark, TitleResult } from "../logic/types";
import Icon from "./Icon";
import PagedList from "./PagedList";
import { fromMark, useTitleRows } from "./TitleRows";
import { MarkBadges } from "./Watchlist";

interface Props {
  marks: TitleMark[];
  onMark: (info: TitleInfo, change: MarkChange) => Promise<void>;
  profile: Profile;
  savedKeys: Set<string>;
  onToggleSave: (result: TitleResult) => Promise<void>;
}

/** What the family has already watched, the last one marked seen first. It follows the two lists
 * of the Watchlist tab as a section that stays folded until asked for. Seen is still one mark on
 * the card: a row has no action of its own, and taking Seen back in the open card takes the
 * title off. */
export default function SeenTitles({ marks, onMark, profile, savedKeys, onToggleSave }: Props) {
  const row = useTitleRows({ marks, onMark, profile, savedKeys, onToggleSave });
  const seen = seenTitles(marks);
  if (seen.length === 0) return null;

  // Only a mark that kept its day says it: an older one would show when it last changed.
  const note = (m: TitleMark) => (
    <>
      {m.seen_at && (
        <span class="why-pills">
          <span class="why-pill why-seen">{fmt(t.seenList.seenOn, { date: seenDate(m.seen_at) })}</span>
        </span>
      )}
      <MarkBadges mark={m} />
    </>
  );

  return (
    <details class="fold-section seen-titles">
      <summary>
        <h2 class="section-title section-title-icon">
          <Icon name="eye" /> {t.seenList.title}
        </h2>
        <span class="hidden-count">{seen.length}</span>
        <span class="hidden-chev">
          <Icon name="chevron-down" />
        </span>
      </summary>
      <p class="muted">{t.seenList.body}</p>
      <PagedList items={seen} label={t.seenList.title}>
        {(m) => row(fromMark(m), null, note(m), null)}
      </PagedList>
    </details>
  );
}
