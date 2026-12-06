import { describe, expect, it } from "vitest";
import { avatarDataUri, stableHash } from "./avatar";

describe("avatarDataUri", () => {
  it("draws the same avatar for the same seed", () => {
    expect(avatarDataUri("member-one")).toBe(avatarDataUri("member-one"));
  });

  it("draws different avatars for different seeds", () => {
    const seeds = ["member-one", "member-two", "member-three", "member-four"];
    expect(new Set(seeds.map(avatarDataUri)).size).toBe(seeds.length);
  });

  it("returns an inline SVG, so nothing is fetched", () => {
    expect(avatarDataUri("member-one")).toMatch(/^data:image\/svg\+xml/);
  });
});

describe("stableHash", () => {
  it("is the FNV-1a hash, fixed across devices and releases", () => {
    expect(stableHash("")).toBe(0x811c9dc5);
    expect(stableHash("a")).toBe(0xe40c292c);
  });
});
