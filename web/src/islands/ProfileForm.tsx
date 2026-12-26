import { useEffect, useRef, useState } from "preact/hooks";
import { fmt, genreLabel, intlLocale, t } from "../i18n";
import {
  ADULT_AGE,
  ageLabel,
  categoryLabel,
  GENRES,
  LENGTH_STOPS,
  lengthLabel,
  parseRegions,
  SCORE_STOPS,
  lengthTick,
  scoreTick,
  SHORT_MAX_MIN,
} from "../logic/format";
import { type AutosaveState, createAutosave } from "../logic/autosave";
import { languageName, PREFERABLE_LANGUAGES } from "../logic/languages";
import { profileLength, profileScore } from "../logic/quick";
import type { AppConfig, Profile } from "../logic/types";
import Icon from "./Icon";
import Spinner from "./Spinner";
import StopSlider from "./StopSlider";

interface Props {
  config: AppConfig;
  initial: Profile;
  firstRun: boolean;
  onSave: (profile: Profile) => Promise<void>;
}

function toggle(list: string[], value: string): string[] {
  return list.includes(value) ? list.filter((v) => v !== value) : [...list, value];
}

interface Child {
  age: number;
  name: string;
}

// A new child starts here; the stepper moves it from 0 (under 1) to 18 (adult).
const NEW_CHILD_AGE = 5;
const MAX_CHILDREN = 10;
const MAX_NICKNAME = 24;

function childrenOf(profile: Profile): Child[] {
  const kids = profile.children_ages.map((age, i) => ({
    age: Math.min(Math.max(age, 0), ADULT_AGE),
    name: profile.children_names?.[i] ?? "",
  }));
  return kids.length ? kids : [{ age: NEW_CHILD_AGE, name: "" }];
}

interface StepperProps {
  child: Child;
  index: number;
  onChange: (child: Child) => void;
  onRemove: (() => void) | null;
}

/** One child: an optional nickname and an age stepper that ends at "Adult · 18+". */
function ChildRow({ child, index, onChange, onRemove }: StepperProps) {
  const who = child.name.trim() || fmt(t.profile.childN, { n: index + 1 });
  const step = (by: number) =>
    onChange({ ...child, age: Math.min(ADULT_AGE, Math.max(0, child.age + by)) });
  return (
    <li class={child.age >= ADULT_AGE ? "child-row child-adult" : "child-row"}>
      <input
        class="child-name"
        value={child.name}
        maxLength={MAX_NICKNAME}
        placeholder={t.profile.nickname}
        aria-label={fmt(t.profile.nicknameLabel, { n: index + 1 })}
        onInput={(e) => onChange({ ...child, name: e.currentTarget.value })}
      />
      <div class="stepper" role="group" aria-label={fmt(t.profile.ageOf, { who })}>
        <button
          type="button"
          class="stepper-btn"
          aria-label={fmt(t.profile.younger, { who })}
          disabled={child.age <= 0}
          onClick={() => step(-1)}
        >
          <Icon name="minus" />
        </button>
        <output class="stepper-value" aria-live="polite">
          {ageLabel(child.age)}
        </output>
        <button
          type="button"
          class="stepper-btn"
          aria-label={fmt(t.profile.older, { who })}
          disabled={child.age >= ADULT_AGE}
          onClick={() => step(1)}
        >
          <Icon name="plus" />
        </button>
      </div>
      {onRemove && (
        <button type="button" class="child-remove" aria-label={fmt(t.profile.removeChild, { who })} onClick={onRemove}>
          <Icon name="x" />
        </button>
      )}
    </li>
  );
}

// The most preferred languages a family keeps for audio, and as many for subtitles.
const MAX_LANGUAGES = 4;

/** An ordered list of preferred languages: the number shows the rank, arrows move one up or
 * down, and a menu adds another until there are four. */
function LanguageOrder({
  id,
  label,
  codes,
  onChange,
}: {
  id: string;
  label: string;
  codes: string[];
  onChange: (codes: string[]) => void;
}) {
  const page = intlLocale();
  const name = (code: string) => languageName(code, page);
  const move = (from: number, to: number) => {
    const next = [...codes];
    [next[from], next[to]] = [next[to], next[from]];
    onChange(next);
  };
  const options = PREFERABLE_LANGUAGES.filter((c) => !codes.includes(c))
    .map((code) => ({ code, name: name(code) }))
    .sort((a, b) => a.name.localeCompare(b.name, page));
  return (
    <div class="lang-order" role="group" aria-labelledby={`${id}-label`}>
      <span class="lang-order-label" id={`${id}-label`}>
        {label}
      </span>
      {codes.length > 0 ? (
        <ol class="lang-order-list">
          {codes.map((code, i) => {
            const language = name(code);
            return (
              <li key={code}>
                <span class="lang-rank" aria-hidden="true">
                  {i + 1}
                </span>
                <span class="lang-order-name">{language}</span>
                <button
                  type="button"
                  class="stepper-btn"
                  aria-label={fmt(t.profile.moveLanguageUp, { language })}
                  disabled={i === 0}
                  onClick={() => move(i, i - 1)}
                >
                  <Icon name="chevron-up" />
                </button>
                <button
                  type="button"
                  class="stepper-btn"
                  aria-label={fmt(t.profile.moveLanguageDown, { language })}
                  disabled={i === codes.length - 1}
                  onClick={() => move(i, i + 1)}
                >
                  <Icon name="chevron-down" />
                </button>
                <button
                  type="button"
                  class="child-remove"
                  aria-label={fmt(t.profile.removeLanguage, { language })}
                  onClick={() => onChange(codes.filter((c) => c !== code))}
                >
                  <Icon name="x" />
                </button>
              </li>
            );
          })}
        </ol>
      ) : (
        <small class="muted">{t.profile.noLanguages}</small>
      )}
      {codes.length < MAX_LANGUAGES ? (
        <select
          class="lang-add"
          aria-label={`${label}: ${t.profile.addLanguage}`}
          value=""
          onChange={(e) => {
            const code = e.currentTarget.value;
            e.currentTarget.value = "";
            if (code) onChange([...codes, code]);
          }}
        >
          <option value="">{t.profile.addLanguage}</option>
          {options.map((o) => (
            <option key={o.code} value={o.code}>
              {o.name}
            </option>
          ))}
        </select>
      ) : (
        <small class="muted">{t.profile.languagesFull}</small>
      )}
    </div>
  );
}

export default function ProfileForm({ config, initial, firstRun, onSave }: Props) {
  const [children, setChildren] = useState<Child[]>(() => childrenOf(initial));
  const [regions, setRegions] = useState(initial.regions.join(", "));
  const [services, setServices] = useState(initial.services);
  const [avoid, setAvoid] = useState(initial.avoid_categories);
  const [genres, setGenres] = useState(initial.preferred_genres);
  // Saved as slider stops; an older profile's in-between value lands on the nearest one.
  const [runtime, setRuntime] = useState(profileLength(initial.max_runtime_min));
  const [minImdb, setMinImdb] = useState(profileScore(initial.min_imdb_rating));
  const [audioLanguages, setAudioLanguages] = useState(initial.audio_languages ?? []);
  const [subtitleLanguages, setSubtitleLanguages] = useState(initial.subtitle_languages ?? []);
  const [languagesInfo, setLanguagesInfo] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState<AutosaveState>("idle");

  /** The profile as the form shows it, or the reason it can't be saved yet. */
  function draft(): Profile | string {
    const parsedRegions = parseRegions(regions);
    if (!parsedRegions) return t.profile.regionsInvalid;
    if (services.length === 0) return t.profile.servicesMissing;
    return {
      children_ages: children.map((c) => c.age),
      children_names: children.map((c) => c.name.trim()),
      regions: parsedRegions,
      services,
      avoid_categories: avoid,
      preferred_genres: genres,
      max_runtime_min: runtime,
      // The lowest stop is "Any": no minimum.
      min_imdb_rating: minImdb > SCORE_STOPS[0] ? minImdb : null,
      audio_languages: audioLanguages,
      subtitle_languages: subtitleLanguages,
    };
  }

  // A saved family's profile saves itself a moment after each change; the first run still
  // ends with "Start finding", which also takes the family to Find.
  const onSaveRef = useRef(onSave);
  onSaveRef.current = onSave;
  const autosave = useRef(
    createAutosave<Profile>(
      (profile) => onSaveRef.current(profile),
      (state, err) => {
        setStatus(state);
        if (state === "failed") setError(err instanceof Error ? err.message : t.profile.saveFailed);
        else if (state !== "pending") setError(null);
      },
    ),
  ).current;
  const current = draft();
  const key = typeof current === "string" ? current : JSON.stringify(current);
  const lastKey = useRef(key);

  useEffect(() => {
    if (firstRun || key === lastKey.current) return;
    lastKey.current = key;
    if (typeof current === "string") {
      // Nothing saves while a field is wrong; say why once typing pauses, not mid-word.
      autosave.cancel();
      const id = setTimeout(() => setError(current), 700);
      return () => clearTimeout(id);
    }
    setError(null);
    autosave.schedule(current);
  }, [key]);

  // "Saved" floats for a moment, then the line settles back at the end of the form.
  useEffect(() => {
    if (status !== "saved") return;
    const id = setTimeout(() => setStatus("idle"), 2500);
    return () => clearTimeout(id);
  }, [status]);

  // Leaving the tab or the page saves what is still waiting, and warns if it can't finish.
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => {
      if (!autosave.busy()) return;
      autosave.flush();
      e.preventDefault();
    };
    const hide = () => document.visibilityState === "hidden" && autosave.flush();
    window.addEventListener("beforeunload", warn);
    document.addEventListener("visibilitychange", hide);
    return () => {
      window.removeEventListener("beforeunload", warn);
      document.removeEventListener("visibilitychange", hide);
      autosave.flush();
    };
  }, []);

  async function submit(e: Event) {
    e.preventDefault();
    if (!firstRun) return autosave.flush();
    if (typeof current === "string") return setError(current);
    setError(null);
    setSaving(true);
    try {
      await onSave(current);
    } catch (err) {
      setError(err instanceof Error ? err.message : t.profile.saveFailed);
    } finally {
      setSaving(false);
    }
  }

  return (
    <form class="panel profile" onSubmit={submit}>
      <h2 class="section-title-icon">
        <Icon name="home" /> {firstRun ? t.profile.firstTitle : t.profile.title}
      </h2>
      <p class="muted">{t.profile.intro}</p>

      <fieldset class="field children">
        <legend>{t.profile.children}</legend>
        <ol class="child-list">
          {children.map((c, i) => (
            <ChildRow
              key={i}
              child={c}
              index={i}
              onChange={(next) => setChildren(children.map((old, j) => (j === i ? next : old)))}
              onRemove={
                children.length > 1 ? () => setChildren(children.filter((_, j) => j !== i)) : null
              }
            />
          ))}
        </ol>
        {children.length < MAX_CHILDREN && (
          <button
            type="button"
            class="btn btn-small btn-with-icon child-add"
            onClick={() => setChildren([...children, { age: NEW_CHILD_AGE, name: "" }])}
          >
            <Icon name="plus" />
            {t.profile.addChild}
          </button>
        )}
        <small class="muted">{fmt(t.profile.childrenHint, { adult: ADULT_AGE })}</small>
      </fieldset>

      <fieldset class="field">
        <legend>{t.profile.services}</legend>
        <div class="chips">
          {config.services.map((s) => (
            <label key={s.key} class="chip">
              <input
                type="checkbox"
                checked={services.includes(s.key)}
                onChange={() => setServices(toggle(services, s.key))}
              />
              {s.name}
            </label>
          ))}
        </div>
      </fieldset>

      <label class="field">
        <span>{t.profile.regions}</span>
        <input value={regions} onInput={(e) => setRegions(e.currentTarget.value)} placeholder="SE" />
        <small class="muted">{t.profile.regionsHint}</small>
      </label>

      <fieldset class="field lang-prefs">
        <legend>
          {t.profile.languages}
          <span class="info-tip">
            <button
              type="button"
              class="info-btn"
              aria-label={t.profile.languagesInfo}
              aria-expanded={languagesInfo}
              aria-describedby="languages-info"
              onClick={() => setLanguagesInfo(!languagesInfo)}
              onBlur={() => setLanguagesInfo(false)}
            >
              <Icon name="info" />
            </button>
            <span
              class={languagesInfo ? "info-bubble info-bubble-open" : "info-bubble"}
              id="languages-info"
              role="tooltip"
            >
              {t.profile.languagesHint}
            </span>
          </span>
        </legend>
        <div class="lang-prefs-grid">
          <LanguageOrder
            id="audio-languages"
            label={t.profile.audioLanguages}
            codes={audioLanguages}
            onChange={setAudioLanguages}
          />
          <LanguageOrder
            id="subtitle-languages"
            label={t.profile.subtitleLanguages}
            codes={subtitleLanguages}
            onChange={setSubtitleLanguages}
          />
        </div>
      </fieldset>

      <fieldset class="field">
        <legend>{t.profile.avoid}</legend>
        <div class="chips">
          {config.categories.map((c) => (
            <label key={c} class="chip">
              <input
                type="checkbox"
                checked={avoid.includes(c)}
                onChange={() => setAvoid(toggle(avoid, c))}
              />
              {categoryLabel(c)}
            </label>
          ))}
        </div>
        <small class="muted">{t.profile.avoidHint}</small>
      </fieldset>

      <fieldset class="field">
        <legend>{t.profile.genres}</legend>
        <div class="chips">
          {GENRES.map((g) => (
            <label key={g} class="chip">
              <input
                type="checkbox"
                checked={genres.includes(g)}
                onChange={() => setGenres(toggle(genres, g))}
              />
              {genreLabel(g)}
            </label>
          ))}
        </div>
      </fieldset>

      <fieldset class="field profile-defaults">
        <legend>{t.profile.defaults}</legend>
        <small class="muted">{t.profile.defaultsHint}</small>
        <div class="filters-grid">
          <StopSlider
            id="profile-length"
            label={t.finder.maxLength}
            stops={LENGTH_STOPS}
            value={runtime}
            valueText={
              runtime !== null && runtime <= SHORT_MAX_MIN
                ? fmt(t.profile.lengthShorts, { length: lengthLabel(runtime) })
                : lengthLabel(runtime)
            }
            tick={lengthTick}
            onChange={setRuntime}
          />
          <StopSlider
            id="profile-score"
            fill="above"
            label={t.finder.minScore}
            stops={SCORE_STOPS}
            value={minImdb}
            valueText={minImdb > SCORE_STOPS[0] ? `${minImdb}+` : t.finder.any}
            tick={scoreTick}
            onChange={setMinImdb}
          />
        </div>
      </fieldset>

      {firstRun ? (
        <>
          {error && (
            <p class="error" role="alert">
              {error}
            </p>
          )}
          <div class="actions">
            <button class="btn btn-primary" type="submit" disabled={saving} aria-busy={saving}>
              {saving ? (
                <>
                  <Spinner />
                  {t.profile.saving}
                </>
              ) : (
                t.profile.start
              )}
            </button>
          </div>
        </>
      ) : (
        <p
          class={error || status !== "idle" ? "autosave-status autosave-live" : "autosave-status"}
          role="status"
          aria-live="polite"
        >
          {error ? (
            <span class="error">
              {error}
              {status === "failed" && (
                <>
                  {" "}
                  <button type="button" class="link" onClick={() => autosave.retry()}>
                    {t.profile.retry}
                  </button>
                </>
              )}
            </span>
          ) : status === "pending" || status === "saving" ? (
            <span class="muted">
              <Spinner />
              {t.profile.saving}
            </span>
          ) : status === "saved" ? (
            <span class="muted">
              <Icon name="check" />
              {t.profile.saved}
            </span>
          ) : (
            <span class="muted">{t.profile.autosaveHint}</span>
          )}
        </p>
      )}
    </form>
  );
}
