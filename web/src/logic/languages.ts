import type { Offer, ServiceLanguages, TitleLanguages } from "./types";

// The API names regions with three letters (ESP) or a UN M49 number (419); Intl wants two
// letters or the number. Only regions that tell two versions of one language apart matter.
const REGION_CODES: Record<string, string> = {
  ESP: "ES",
  MEX: "MX",
  BRA: "BR",
  PRT: "PT",
  USA: "US",
  GBR: "GB",
  CAN: "CA",
  FRA: "FR",
  BEL: "BE",
  CHE: "CH",
  AUT: "AT",
  DEU: "DE",
  CHN: "CN",
  TWN: "TW",
  HKG: "HK",
};

// The main language of each catalog region Nido offers, listed right after the page's own.
const REGION_LANGUAGE: Record<string, string> = {
  SE: "sv",
  NO: "nb",
  DK: "da",
  FI: "fi",
  US: "en",
  GB: "en",
  ES: "es",
  MX: "es",
  BR: "pt",
  PT: "pt",
  DE: "de",
  FR: "fr",
  NL: "nl",
};

const normalized = (name: string) => name.toLowerCase().replace(/[^a-z0-9]/g, "");

/** The languages of an offer's service in its region, or null when the API did not list it. */
export function languagesFor(offer: Offer, data: TitleLanguages | null): ServiceLanguages | null {
  const region = data?.regions.find((r) => r.region === offer.region.toUpperCase());
  if (!region) return null;
  const provider = normalized(offer.provider);
  return (
    region.services.find((s) => offer.service !== null && s.service === offer.service) ??
    // A store Nido does not know ("Viaplay", "SF Anytime"): matched by name.
    region.services.find((s) => {
      const name = normalized(s.name);
      return name.length > 0 && (provider === name || provider.startsWith(name));
    }) ??
    null
  );
}

function tag(code: string): string {
  const [language, region] = code.split("-");
  if (!region) return language;
  const short = /^\d{3}$/.test(region) ? region : REGION_CODES[region];
  return short ? `${language}-${short}` : language;
}

function baseLanguage(code: string): string {
  try {
    // Intl folds ISO 639-2 codes into their two-letter form ("spa" -> "es") when asked for it.
    return Intl.getCanonicalLocales(code.split("-")[0])[0] ?? code;
  } catch {
    return code;
  }
}

// Norwegian comes as "nor", "nob" or "nno"; a family that prefers Norwegian wants any of them.
const SAME_LANGUAGE: Record<string, string> = { nb: "no", nn: "no" };

// Small linking words that stay lowercase in a title-cased name ("Español de España").
const LOWER_WORDS = new Set(["de", "del", "do", "da", "dos", "das", "of", "and", "y", "e"]);

/** Every word capitalised, in the page's language, except small linking words. */
export function titleCase(name: string, pageLocale: string): string {
  return name
    .split(" ")
    .map((word, i) =>
      i > 0 && LOWER_WORDS.has(word)
        ? word
        : word.replace(/\p{L}/u, (c) => c.toLocaleUpperCase(pageLocale)),
    )
    .join(" ");
}

/** The two-letter code a preference is saved as: "spa-419" and "es" both give "es". */
export function languageKey(code: string): string {
  const base = baseLanguage(code).toLowerCase();
  return SAME_LANGUAGE[base] ?? base;
}

/** Languages a family can mark as preferred, by code. Intl names them in the page's language. */
export const PREFERABLE_LANGUAGES = [
  "ar", "cs", "da", "de", "el", "en", "es", "fi", "fr", "he", "hi", "hu", "is", "it", "ja",
  "ko", "nl", "no", "pl", "pt", "ro", "ru", "sv", "th", "tr", "uk", "zh",
];

/** A language's name in the page's language ("es" -> "español"). */
export function languageName(code: string, pageLocale: string): string {
  try {
    return titleCase(new Intl.DisplayNames([pageLocale], { type: "language" }).of(tag(code)) ?? code, pageLocale);
  } catch {
    return code;
  }
}

interface Named {
  name: string;
  key: string;
}

function named(codes: string[], pageLocale: string, region: string): Named[] {
  let names: Intl.DisplayNames;
  try {
    names = new Intl.DisplayNames([pageLocale], { type: "language" });
  } catch {
    return codes.map((code) => ({ name: code, key: languageKey(code) }));
  }
  const first = [pageLocale.split("-")[0], "en", REGION_LANGUAGE[region.toUpperCase()] ?? ""];
  const rank = (code: string) => {
    const i = first.indexOf(baseLanguage(code));
    return i === -1 ? first.length : i;
  };
  const seen = new Set<string>();
  const found: (Named & { rank: number })[] = [];
  for (const code of codes) {
    let name: string;
    try {
      name = titleCase(names.of(tag(code)) ?? code, pageLocale);
    } catch {
      name = code;
    }
    if (seen.has(name)) continue;
    seen.add(name);
    found.push({ name, key: languageKey(code), rank: rank(code) });
  }
  return found
    .sort((a, b) => a.rank - b.rank || a.name.localeCompare(b.name, pageLocale))
    .map(({ name, key }) => ({ name, key }));
}

/** Display names in the page's language, deduplicated: the page's language first, then English,
 * then the region's own, then the rest alphabetically. */
export function languageNames(codes: string[], pageLocale: string, region: string): string[] {
  return named(codes, pageLocale, region).map((n) => n.name);
}

export interface PreferredLanguage {
  // The language as the family picked it ("Español").
  name: string;
  // The versions this service has under another name ("Español Latinoamericano"); empty when
  // it only has the plain language.
  variants: string[];
}

/** A service's languages split for the card: the family's preferred ones it has, one per
 * preferred language in the family's order with its regional versions grouped under it, and
 * the rest in `languageNames` order. */
export function splitPreferred(
  codes: string[],
  preferred: string[],
  pageLocale: string,
  region: string,
): { preferred: PreferredLanguage[]; rest: string[] } {
  const all = named(codes, pageLocale, region);
  const order = [...new Set(preferred.map(languageKey))];
  return {
    preferred: order.flatMap((key) => {
      const found = all.filter((n) => n.key === key);
      if (found.length === 0) return [];
      const name = languageName(key, pageLocale);
      return [{ name, variants: found.map((n) => n.name).filter((n) => n !== name) }];
    }),
    rest: all.filter((n) => !order.includes(n.key)).map((n) => n.name),
  };
}
