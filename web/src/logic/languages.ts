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

/** Display names in the page's language, deduplicated: the page's language first, then English,
 * then the region's own, then the rest alphabetically. */
export function languageNames(codes: string[], pageLocale: string, region: string): string[] {
  let names: Intl.DisplayNames;
  try {
    names = new Intl.DisplayNames([pageLocale], { type: "language" });
  } catch {
    return codes;
  }
  const first = [pageLocale.split("-")[0], "en", REGION_LANGUAGE[region.toUpperCase()] ?? ""];
  const rank = (code: string) => {
    const i = first.indexOf(baseLanguage(code));
    return i === -1 ? first.length : i;
  };
  const seen = new Set<string>();
  const found: { name: string; rank: number }[] = [];
  for (const code of codes) {
    let name: string;
    try {
      name = names.of(tag(code)) ?? code;
    } catch {
      name = code;
    }
    if (seen.has(name)) continue;
    seen.add(name);
    found.push({ name, rank: rank(code) });
  }
  return found
    .sort((a, b) => a.rank - b.rank || a.name.localeCompare(b.name, pageLocale))
    .map((f) => f.name);
}
