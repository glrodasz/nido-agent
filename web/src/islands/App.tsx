import { useEffect, useState } from "preact/hooks";
import { ApiError, api } from "../logic/api";
import { authEnabled, signIn, signOut, watchUser } from "../logic/auth";
import { EMPTY_PROFILE } from "../logic/format";
import type {
  AppConfig,
  MarkChange,
  Profile,
  TitleMark,
  TitleResult,
  WatchlistItem,
} from "../logic/types";
import { fmt, formatNumber, t } from "../i18n";
import { currentTheme, setTheme, type Theme } from "../logic/theme";
import FamilyMembers from "./FamilyMembers";
import { FamilyTitlesContext, LanguagePrefsContext } from "./FamilyTitles";
import Finder from "./Finder";
import EstimatedAges from "./EstimatedAges";
import HiddenTitles from "./HiddenTitles";
import Icon from "./Icon";
import Landing from "./Landing";
import LanguageMenu from "./LanguageMenu";
import Logo from "./Logo";
import ProfileForm from "./ProfileForm";
import Quality from "./Quality";
import ScreenGuard from "./ScreenGuard";
import Spinner from "./Spinner";
import SeenTitles from "./SeenTitles";
import Watchlist from "./Watchlist";

type Tab = "find" | "watchlist" | "family" | "quality";
type Session =
  | { state: "loading" }
  | { state: "signed-out" }
  | { state: "in"; uid: string; email: string | null };

const itemKey = (i: WatchlistItem) => `${i.title.media_type}:${i.title.tmdb_id}`;

/** The token of an invite link (/?invite=…) this page was opened with. */
function inviteFromUrl(): string | null {
  return new URLSearchParams(location.search).get("invite");
}

function forgetInviteInUrl() {
  const url = new URL(location.href);
  url.searchParams.delete("invite");
  history.replaceState(null, "", url);
}

export default function App() {
  const [session, setSession] = useState<Session>(
    authEnabled ? { state: "loading" } : { state: "in", uid: "local", email: null },
  );
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [profile, setProfile] = useState<Profile | null | undefined>(undefined);
  const [watchlist, setWatchlist] = useState<WatchlistItem[]>([]);
  const [marks, setMarks] = useState<TitleMark[]>([]);
  const [tab, setTab] = useState<Tab>("find");
  // Nido's owners also get the Quality tab, with every Ask Nido question of the last days.
  const [canReview, setCanReview] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [theme, setThemeState] = useState<Theme>(currentTheme);
  const [invite, setInvite] = useState<string | null>(inviteFromUrl);
  // Bumped to load the family again, e.g. after leaving it.
  const [reload, setReload] = useState(0);

  useEffect(() => {
    api.config().then(setConfig, () => setError(t.app.serverDown));
    if (!authEnabled) return;
    let stop: (() => void) | undefined;
    watchUser((user) =>
      setSession(
        user ? { state: "in", uid: user.uid, email: user.email } : { state: "signed-out" },
      ),
    ).then((unsubscribe) => (stop = unsubscribe));
    return () => stop?.();
  }, []);

  // Keyed on the user, not just "signed in": another account must never see this one's family.
  const uid = session.state === "in" ? session.uid : null;
  useEffect(() => {
    setProfile(undefined);
    setWatchlist([]);
    setMarks([]);
    setTab("find");
    setCanReview(false);
    if (uid === null) return;
    setError(null);
    let stale = false;
    (async () => {
      let inviteProblem: string | null = null;
      if (invite) {
        // A link that cannot be used still lets an account that has a family in.
        inviteProblem = await api.acceptInvite(invite).then(
          () => null,
          (err) =>
            err instanceof ApiError && err.status === 410
              ? t.app.inviteGone
              : err instanceof Error
                ? err.message
                : t.app.inviteFailed,
        );
        forgetInviteInUrl();
        setInvite(null);
      }
      try {
        const [p, w, m, me] = await Promise.all([
          api.profile(),
          api.watchlist(),
          api.marks(),
          api.me().catch(() => ({ can_review: false })),
        ]);
        if (stale) return;
        setCanReview(me.can_review);
        setProfile(p);
        setWatchlist(w);
        setMarks(m);
        setError(inviteProblem);
      } catch (err) {
        if (stale) return;
        setProfile(undefined);
        setError(
          inviteProblem ?? (err instanceof Error ? err.message : t.app.loadFailed),
        );
      }
    })();
    return () => {
      stale = true;
    };
    // The invite is read when the user changes, not as a dependency: accepting it clears it.
  }, [uid, reload]);

  async function saveProfile(next: Profile) {
    const firstRun = profile === null;
    const agesChanged = profile?.children_ages.join() !== next.children_ages.join();
    setProfile(await api.saveProfile(next));
    // An age ban lifts once the youngest reaches its age, so the list depends on the ages.
    if (agesChanged) setMarks(await api.marks());
    // The first save starts the family on Find; later ones save as the parent edits.
    if (firstRun) setTab("find");
  }

  async function markTitle(
    info: Pick<TitleResult, "media_type" | "tmdb_id" | "title" | "year" | "poster_url">,
    change: MarkChange,
  ) {
    try {
      const updated = await api.mark(info, change);
      const empty =
        !updated.seen &&
        !updated.liked_adults &&
        !updated.liked_child &&
        !updated.disliked_adults &&
        !updated.disliked_child &&
        !updated.rewatch &&
        !updated.ban;
      setMarks((all) => [...(empty ? [] : [updated]), ...all.filter((m) => m.key !== updated.key)]);
      // Seen or just hidden: the server took it off the to-watch list.
      if (updated.seen || change.ban)
        setWatchlist((w) => w.filter((i) => itemKey(i) !== updated.key));
    } catch (err) {
      setError(err instanceof Error ? err.message : t.app.markFailed);
    }
  }

  async function toggleSave(result: TitleResult) {
    const key = `${result.media_type}:${result.tmdb_id}`;
    try {
      if (watchlist.some((i) => itemKey(i) === key)) {
        await api.unsave(result.media_type, result.tmdb_id);
        setWatchlist((w) => w.filter((i) => itemKey(i) !== key));
      } else {
        const item = await api.save(result);
        setWatchlist((w) => [item, ...w]);
        // To watch means not seen and not hidden: the server took Seen, On repeat and the ban back.
        if (marks.some((m) => m.key === key && (m.seen || m.ban))) setMarks(await api.marks());
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : t.app.watchlistFailed);
    }
  }

  function toggleTheme() {
    const next = theme === "dark" ? "light" : "dark";
    setTheme(next);
    setThemeState(next);
  }

  // Visitors without an invite get the landing page instead of the app.
  const landing = session.state === "signed-out" && !invite;

  const header = (
    <header class={landing ? "top top-wide" : "top"}>
      <div class="brand">
        <Logo />
      </div>
      {landing && (
        <nav class="lp-nav" aria-label={t.header.landingNav}>
          <a href="#que-hace">{t.header.whatItDoes}</a>
          <a href="#como-funciona">{t.header.howItWorks}</a>
        </nav>
      )}
      {session.state === "in" && profile && (
        <nav class="tabs" aria-label={t.header.sections}>
          {(
            [
              ["find", t.header.find],
              [
                "watchlist",
                watchlist.length ? fmt(t.header.watchlistCount, { n: watchlist.length }) : t.header.watchlist,
              ],
              ["family", t.header.family],
              ...(canReview ? ([["quality", t.header.quality]] as const) : []),
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              class={tab === id ? "active" : ""}
              aria-current={tab === id ? "page" : undefined}
              onClick={() => setTab(id)}
            >
              {label}
            </button>
          ))}
        </nav>
      )}
      <div class="top-end">
        <LanguageMenu />
        <button
          type="button"
          class="icon-btn"
          aria-label={theme === "dark" ? t.header.useLight : t.header.useDark}
          title={theme === "dark" ? t.header.lightTheme : t.header.darkTheme}
          onClick={toggleTheme}
        >
          <Icon name={theme === "dark" ? "sun" : "moon"} />
        </button>
      </div>
    </header>
  );

  let body;
  if (session.state === "loading" || (session.state === "in" && profile === undefined && !error)) {
    body = (
      <p class="loading" role="status">
        <Spinner />
        {t.app.loading}
      </p>
    );
  } else if (session.state === "signed-out") {
    // Only an invite link gets here; other visitors see the landing page.
    body = (
      <section class="hero">
        <div class="hero-text">
          <h1>{t.invite.title}</h1>
          <p>{t.invite.body}</p>
          <button type="button" class="btn btn-primary" onClick={() => signIn().catch(() => {})}>
            {t.invite.signIn}
          </button>
        </div>
        <HeroSample />
      </section>
    );
  } else if (!config || profile === undefined) {
    body = null;
  } else if (profile === null || tab === "family") {
    body = (
      <>
        <ProfileForm
          config={config}
          initial={profile ?? { ...EMPTY_PROFILE, regions: config.default_regions }}
          firstRun={profile === null}
          onSave={saveProfile}
        />
        {profile && <FamilyMembers onLeft={() => setReload((n) => n + 1)} />}
        {authEnabled && <SignOutButton />}
      </>
    );
  } else if (tab === "quality" && canReview) {
    body = <Quality config={config} />;
  } else if (tab === "watchlist") {
    const lists = {
      marks,
      onMark: markTitle,
      profile,
      savedKeys: new Set(watchlist.map(itemKey)),
      onToggleSave: toggleSave,
    };
    body = (
      <>
        <Watchlist items={watchlist} {...lists} />
        <SeenTitles {...lists} />
        <HiddenTitles {...lists} />
        <EstimatedAges {...lists} />
      </>
    );
  } else {
    body = (
      <Finder
        config={config}
        profile={profile}
        savedKeys={new Set(watchlist.map(itemKey))}
        onToggleSave={toggleSave}
        marks={new Map(marks.map((m) => [m.key, m]))}
        onMark={markTitle}
      />
    );
  }

  if (landing) {
    return (
      <>
        {header}
        <Landing onSignIn={signIn} error={error} />
      </>
    );
  }

  return (
    <>
      {header}
      <main class="main">
        {error && (
          <p class="error" role="alert">
            {error}
          </p>
        )}
        <FamilyTitlesContext.Provider
          value={{
            savedKeys: new Set(watchlist.map(itemKey)),
            marks: new Map(marks.map((m) => [m.key, m])),
            onMark: markTitle,
          }}
        >
          <LanguagePrefsContext.Provider
            value={{
              audio: profile?.audio_languages ?? [],
              subtitles: profile?.subtitle_languages ?? [],
            }}
          >
            <ScreenGuard>{body}</ScreenGuard>
          </LanguagePrefsContext.Provider>
        </FamilyTitlesContext.Provider>
      </main>
    </>
  );
}

/** A made-up pick that shows what a result looks like before signing in. */
function HeroSample() {
  return (
    <div class="card hero-sample" aria-hidden="true">
      <div class="poster-empty" style={{ "--hue": 150 }}>
        <span>My Neighbor Totoro</span>
      </div>
      <div class="card-body">
        <div class="card-head">
          <div>
            <h3>My Neighbor Totoro</h3>
            <p class="muted">1988 · {t.card.movie} · {fmt(t.card.minutes, { n: 86 })}</p>
          </div>
        </div>
        <div class="watch">
          <span class="svc-btn" style={{ "--brand": "#5b2bd6", "--brand-text": "#ffffff" }}>
            HBO Max
            <Icon name="play" filled />
          </span>
          <span class="imdb">
            <Icon name="star" filled />
            IMDb <strong>{formatNumber(8.1)}</strong>
          </span>
        </div>
        <p class="verdict verdict-fit">
          <span class="verdict-dot" />
          <strong>{t.invite.sampleVerdict}</strong>
          <span class="verdict-why"> · {t.invite.sampleWhy}</span>
        </p>
      </div>
    </div>
  );
}

/** Ends the session; sits at the end of the Family tab as the one destructive account action. */
function SignOutButton() {
  const [busy, setBusy] = useState(false);
  const leave = () => {
    setBusy(true);
    signOut().catch(() => setBusy(false));
  };
  return (
    <div class="sign-out">
      <button type="button" class="btn btn-danger" disabled={busy} aria-busy={busy} onClick={leave}>
        {busy ? <Spinner /> : <Icon name="log-out" />}
        {busy ? t.header.signingOut : t.header.signOut}
      </button>
    </div>
  );
}
