import { describe, expect, it } from "vitest";
import { languageNames, languagesFor, splitPreferred, titleCase } from "./languages";
import type { Offer, TitleLanguages } from "./types";

const offer = (provider: string, service: string | null, region = "SE"): Offer => ({
  region,
  provider,
  service,
  access: "subscription",
  link: null,
  source: "TMDB",
  verified_at: "2026-12-25T00:00:00Z",
});

const DATA: TitleLanguages = {
  enabled: true,
  regions: [
    {
      region: "SE",
      services: [
        { service: "netflix", name: "Netflix", audios: ["eng"], subtitles: ["swe"] },
        { service: null, name: "Viaplay", audios: ["swe"], subtitles: [] },
      ],
    },
  ],
};

describe("languagesFor", () => {
  it("matches Nido's services by key and other stores by name", () => {
    expect(languagesFor(offer("Netflix Standard with Ads", "netflix"), DATA)?.audios).toEqual(["eng"]);
    expect(languagesFor(offer("Viaplay", null), DATA)?.name).toBe("Viaplay");
    expect(languagesFor(offer("Disney Plus", "disney_plus"), DATA)).toBeNull();
    expect(languagesFor(offer("Netflix", "netflix", "NO"), DATA)).toBeNull();
    expect(languagesFor(offer("Netflix", "netflix"), null)).toBeNull();
  });
});

describe("languageNames", () => {
  it("names ISO 639-2 codes in the page language, its own and English first", () => {
    expect(languageNames(["swe", "eng", "jpn", "spa"], "es", "SE")).toEqual([
      "Español",
      "Inglés",
      "Sueco",
      "Japonés",
    ]);
    expect(languageNames(["fre", "eng", "swe"], "en", "SE")).toEqual(["English", "Swedish", "French"]);
  });

  it("keeps regional versions apart and drops duplicates", () => {
    const names = languageNames(["spa-419", "spa-ESP", "spa", "eng", "eng"], "en", "SE");
    expect(names).toContain("Latin American Spanish");
    expect(names).toContain("European Spanish");
    expect(names.filter((n) => n === "English")).toHaveLength(1);
  });
});

describe("splitPreferred", () => {
  it("keeps the family's order and leaves the rest in display order", () => {
    expect(splitPreferred(["eng", "swe", "spa", "dan"], ["sv", "es"], "es", "SE")).toEqual({
      preferred: [
        { name: "Sueco", variants: [] },
        { name: "Español", variants: [] },
      ],
      rest: ["Inglés", "Danés"],
    });
  });

  it("groups every regional version under the preferred language", () => {
    const { preferred, rest } = splitPreferred(["spa-419", "spa-ESP", "eng"], ["es"], "en", "SE");
    expect(preferred).toEqual([
      { name: "Spanish", variants: ["European Spanish", "Latin American Spanish"] },
    ]);
    expect(rest).toEqual(["English"]);
  });

  it("treats every Norwegian code as Norwegian", () => {
    expect(splitPreferred(["nob", "eng"], ["no"], "en", "NO").preferred).toEqual([
      { name: "Norwegian", variants: ["Norwegian Bokmål"] },
    ]);
  });

  it("returns nothing preferred when the service has none of them", () => {
    expect(splitPreferred(["dan", "fin"], ["sv"], "es", "SE")).toEqual({
      preferred: [],
      rest: ["Danés", "Finés"],
    });
  });
});

describe("titleCase", () => {
  it("capitalises every word but small linking words", () => {
    expect(titleCase("español latinoamericano", "es")).toBe("Español Latinoamericano");
    expect(titleCase("español de España", "es")).toBe("Español de España");
    expect(titleCase("Norwegian Bokmål", "en")).toBe("Norwegian Bokmål");
  });
});
