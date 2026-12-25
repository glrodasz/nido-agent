import { describe, expect, it } from "vitest";
import { languageNames, languagesFor } from "./languages";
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
      "español",
      "inglés",
      "sueco",
      "japonés",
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
