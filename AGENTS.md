# AGENTS.md

Guidance for coding agents working on Nido, a family app for choosing what to watch together.

## Content guidelines

### Genres

The genres Nido offers (profile "Favourite genres" and the Find filters) live in
`GENRE_TYPES` in `web/src/logic/format.ts`.

- **Never offer violent or adult-leaning genres.** Crime, War, Horror and Thriller stay out
  of the lists, and so do any genres TMDB adds later in the same spirit.
- The same four genres never come back from a search either, for a family with a child under
  18: `NEVER_SUGGESTED` in `src/nido/agent/tools.py` leaves them out of every search and Similar
  list in code, whatever the model, a theme or a hand-written request asks for. Keep both lists
  in step.
- Leave out off-topic TV formats too: News, Soap, Talk and TV Movie.
- Every offered genre must exist in TMDB for the media types it is tagged with: movie and
  series genre lists differ (Kids and Reality are series-only; History, Music and Romance are
  movies-only). `tests/test_tmdb.py::test_every_offered_genre_resolves_for_its_media_type`
  checks this, so update it together with `GENRE_TYPES`.

## Titles no country rated

A title with no official age rating in any reference country is never suggested to a family
with a child under 18 until Nido has an age for it.

- `nido.age_estimate` asks Gemini for an age on Kijkwijzer's steps (0, 6, 9, 12, 14, 16, 18)
  and the content categories behind it, from the title's genres and synopsis, against fixed
  criteria in its prompt. The answer is a schema with no free text, the synopsis goes in as
  data, and `GENRE_FLOORS` sets a lowest age in code. Keep it that way: a card never shows
  words the model wrote.
- Estimates are cached for every family (`ESTIMATE_TTL`) and new ones spend a family share and
  a shared daily budget (`NIDO_MAX_FAMILY_AGE_ESTIMATES_PER_DAY`, `NIDO_MAX_AGE_ESTIMATES_PER_DAY`).
- A search never waits for the model: unrated titles come back in `age_pending`, the page asks
  `POST /api/age-estimates` once the cards show, and the ones that fit join them. A search by
  name estimates its own matches and folds the ones too old into `name_misses`, like any other.
- The card always says an age is Nido's AI estimate, never an official rating. The family's
  estimates are listed in the Watchlist tab, where each one can be deleted to be made again.

## Search by name

A title's name is part of the search, not only genres and themes.

- `Toolbox.look_up` searches movies and series at once, in the page's language, and returns
  every match that fits the family, the closest name first. Never make the model or the parent
  say whether a title is a movie or a series: a wrong guess finds nothing.
- The server tries every short Ask Nido question (`MAX_NAME_WORDS`) as a name too, beside the
  model's turn, and puts the titles named like it first (`with_named_first`).
- Output with `by_name` is already in order: the page never re-sorts it newest first.
- A match by name that does not fit (rated above the youngest child, rated by no country, or
  the other kind than the page's Movies/Series filter) never mixes with the cards: it goes in
  `name_misses`, at most five, which the page shows above the cards in a folded section the
  parent has to open (`details.fold-section.name-misses`).

## Languages

Nido speaks English (default, served at `/`), Spanish (`/es`) and Portuguese (`/pt`). The page
URL decides the language; `web/src/i18n/locale.ts` holds the rules (saved `locale` cookie, then
the browser's languages, for an unprefixed first visit).

- **No user-visible text in components.** Add every string to `web/src/i18n/messages/en.ts`
  (the type source) and to `es.ts` and `pt.ts`; the landing page's copy lives in
  `web/src/i18n/landing.ts`. `npm test` fails when a language misses a key.
- Spanish is neutral Latin American Spanish ("ustedes", "tu hijo"); Portuguese is Brazilian.
- Sentences the server writes for cards (reasons, cautions and misses from `ranking.assess` and
  `Toolbox.details`) need a translation rule in `src/nido/i18n.py`; `tests/test_i18n.py` lists
  them, so add new ones there.
- The web app sends its language in `X-Nido-Locale`; Ask Nido answers in it.

## Design and UI consistency

These are the family's standing design decisions. New UI follows them, and a change that
breaks one needs the owner's say first. Styles live in `web/src/styles/global.css`; reuse the
shared classes named here instead of writing new look-alikes.

### Cards and lists

- **One title card, the same everywhere.** `TitleCard` (`web/src/islands/TitleCard.tsx`) shows
  the same content in Find, Ask Nido, Today's picks, the Watchlist and the hidden-titles list.
  Anything added to the card shows up in all of them; never fork a per-screen variant.
- **Never a card inside a card.** A list of titles has no `.panel` around it: a section
  heading, then each title as its own card, like the results. Opening a row expands that card
  in place (`useTitleRows` in `web/src/islands/TitleRows.tsx`, shared by every list).
- **Rows are all the same size.** A closed row carries one action at most; every other action
  lives inside the open card.
- **A title sits in one list only.** The Watchlist tab has two lists: To watch (the card's
  "To watch" button, never called Save) and On repeat. Marking a title Seen takes it off To
  watch; On repeat marks it Seen too. Hiding a title (until an age or at every age) takes it
  off To watch as well, and showing it again does not put it back; saving a hidden title to
  watch lets Nido suggest it again. Seen is one mark on the card, and no list adds its own
  "watched" flag or button.
- **After the two lists come three folded sections** (`details.fold-section`, closed until
  pressed): Seen (`SeenTitles`), the titles Nido won't suggest (`HiddenTitles`), then the AI age
  estimates (`EstimatedAges`), which closes the tab. Seen lists what the family watched and has in no other list (not On repeat,
  not hidden or disliked), the last one marked first (`seen_at`, the mark's `updated_at` for
  older marks); its rows carry no action, the open card's Seen mark takes a title off.
- **Every list of the Watchlist tab shows ten titles at a time** (`PagedList`,
  `web/src/islands/PagedList.tsx`): To watch, On repeat, Seen and each group of the hidden
  titles. A list that fits has no pager; a longer one gets Previous and Next under it with
  "11–20 of 23" between them, aligned to the left like the list. A new list on this tab uses `PagedList` too.
- **The two lists have the last title added first**: To watch by `added_at`, On repeat by the
  mark's `rewatch_at` (for older marks `seen_at`, then `updated_at`). Never by name.
- **The hidden titles' groups go:** hidden until an age, hidden at every age, not liked, bans
  that lifted.
- **Every horizontal row of posters is a `ScrollRow`** (`web/src/islands/ScrollRow.tsx`), never
  a bare scrolling list. With a mouse it shows an arrow at each edge that has more (a page per
  press, none at the end it has reached), drags with a grab cursor (a drag never opens the
  poster under it) and hides its scrollbar. Touch screens keep the plain swipe, without arrows.
  On every screen the posters fade out at an edge that cuts them; never a hard cut.
- **Section headings carry an icon** (`.section-title` with `.section-title-icon`).
- **Phones (≤560px):** beside the poster only the title, meta and synopsis; the rest of the
  card (`.card-rest`) spans the full width under the poster. Marks are wide buttons with the
  icon and the full label, two per row, never icon-only.
- **The watch button is a split button** (`.svc-btn` + `.svc-split`): the main part opens the
  first service in `SERVICE_PRIORITY` (`web/src/logic/format.ts`) the family has, and the
  arrow lists their other services.
- **Ask Nido answers with cards only**, never a text answer next to them.

### Buttons, links and controls

- **Take-back actions are quiet links** (`.link.link-quiet`), never a boxed button: remove a
  title, remove or leave a member, suggest again, cancel.
- **"Suggest again" asks first** in the hidden-titles list, with `ConfirmDialog`
  (`web/src/islands/ConfirmDialog.tsx`): a themed native dialog, never `window.confirm`. A new
  confirmation reuses it; its confirm button carries the spinner. A dialog that asks about a
  title shows it with `TitleSummary` (`web/src/islands/TitleSummary.tsx`): the row's small
  poster, year, type, length, IMDb score and the list's own pills, such as why it is hidden.
- **Dialogs keep the page still.** Every modal dialog calls `lockScroll`
  (`web/src/logic/scrollLock.ts`) while open, so a swipe scrolls the dialog, never the page
  behind it. A title's card in a dialog (`.title-dialog`) keeps its close button in a fixed bar
  at the top and scrolls only the card under it; on phones (≤560px) it takes the whole screen.
  Once the card's own title scrolls under that bar, the bar shows a square of the poster, the
  title and year · type · length, so the family always knows which title they are reading.
  On phones the service button and To watch (`.watch-main`) leave the card for a footer fixed
  at the bottom of that dialog, always visible. Cards on the page keep them in place.
- **Destructive actions use `.btn-danger`** (red outline with an icon, like Sign out).
- **A title card ends in one row, under one divider** (`.card-tabs`): on the left the tabs,
  Details, Collection (when the movie has one) and Similar, all closed until pressed; on the
  right (`.card-tabs-end`) the destructive action as a red link (`.link.link-danger`), "Don't
  suggest", and then what a list adds, such as "Hide details" (`TitleCard`'s `end`). "Don't
  suggest" sits there, not among the marks, so on wide screens the marks fit in one row. Never
  add a footer or a second divider under this row. On phones (`usePhone`) "Don't suggest" moves
  instead right under the marks, aligned to the left, with its age
  choice under it; the tabs keep one line and what a list adds goes under them, on the right.
- **What changes a ban lives in the hidden note** (`TitleMarks`): "Suggest again" and, for a
  ban until an age, "Hide always", both quiet links beside the "Hidden until…" text.
- **Secondary add buttons** are `.btn.btn-small.btn-with-icon` with the plus icon.
- **Never two controls that do the same thing** on one screen. Labels are short, with an icon.
- **Chips never contain a checkbox**; the chip's own state shows the selection.
- **Every slider looks the same**: white thumb, 4px track, coral fill (`RangeSlider`,
  `StopSlider`). A new slider reuses one of them.

### Loading

- **Every action that makes a request shows a loading state, and only one.** Other controls
  are disabled meanwhile, without their own spinner.
- **Searches (Find and Ask Nido) load in the cards area**: one status line with a spinner and
  three `SkeletonCard`s. The chips and buttons that started the search are only disabled.
- **Actions on a card or row** (save, marks, remove, invite) show the spinner on the pressed
  control: `Spinner` and `usePending` from `web/src/islands/Spinner.tsx`.

### Theme

- **Light mode is the default.** Dark mode applies only when the user switches it on; never
  follow the OS `prefers-color-scheme`.

### Visual changes in pull requests

- **Always attach screenshots** of a visual change, desktop and phone, to the PR description.
  Host them on the never-merged `pr-assets` branch.
- **Fixtures are neutral**: placeholder names ("Oldest", "parent"), made-up titles
  ("Sample Movie A") and a placeholder SVG poster. No real people's names, photos or data.
- User-visible text ships in English, Spanish and Portuguese (see Languages).
