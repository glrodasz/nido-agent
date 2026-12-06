import { createAvatar } from "@dicebear/core";
import * as thumbs from "@dicebear/thumbs";

/** Background, shape and face colours that read well together, all from the Nido palette. */
const PALETTES = [
  { background: "f5f1ea", shape: "2b4257", face: "f5f1ea" },
  { background: "fbe9e1", shape: "f0795a", face: "1f2a35" },
  { background: "1f2a35", shape: "f0795a", face: "1f2a35" },
  { background: "e3e9ef", shape: "1f2a35", face: "f5f1ea" },
  { background: "f0795a", shape: "f5f1ea", face: "1f2a35" },
  { background: "2b4257", shape: "f5f1ea", face: "1f2a35" },
] as const;

/** FNV-1a: a small stable hash, so the same seed picks the same palette on every device. */
export function stableHash(text: string): number {
  let hash = 0x811c9dc5;
  for (let i = 0; i < text.length; i++) {
    hash ^= text.charCodeAt(i);
    hash = Math.imul(hash, 0x01000193);
  }
  return hash >>> 0;
}

const cache = new Map<string, string>();

/** A face drawn in the browser from the seed alone: same seed, same avatar, no request. */
export function avatarDataUri(seed: string): string {
  let uri = cache.get(seed);
  if (!uri) {
    const palette = PALETTES[stableHash(seed) % PALETTES.length];
    uri = createAvatar(thumbs, {
      seed,
      backgroundColor: [palette.background],
      shapeColor: [palette.shape],
      eyesColor: [palette.face],
      mouthColor: [palette.face],
    }).toDataUri();
    cache.set(seed, uri);
  }
  return uri;
}
