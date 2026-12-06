import { createContext } from "preact";
import type { TitleInfo } from "../logic/api";
import type { MarkChange, TitleMark, TitleResult } from "../logic/types";

/** The family's saved titles and marks, for cards that open from inside another card (a poster
 * of its Collection or Similar list) and so have no list of their own to read them from. */
export interface FamilyTitles {
  savedKeys: Set<string>;
  marks: Map<string, TitleMark>;
  onMark: (info: TitleInfo, change: MarkChange) => Promise<void>;
}

export const FamilyTitlesContext = createContext<FamilyTitles | null>(null);

/** Set inside a card's dialog: shows another title in that same dialog. A poster pressed in
 * there replaces the open card instead of stacking a second dialog on top, so closing always
 * goes back to the page. */
export const ReplaceCardContext = createContext<((card: TitleResult) => void) | null>(null);
