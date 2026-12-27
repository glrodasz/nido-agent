import { describe, expect, it } from "vitest";
import { lockScroll } from "./scrollLock";

function fakeDocument(scrollY: number) {
  const scrolls: number[] = [];
  const doc = {
    documentElement: { style: {} as Record<string, string> },
    body: { style: {} as Record<string, string> },
    defaultView: { scrollY, scrollTo: (_x: number, y: number) => scrolls.push(y) },
  };
  return { doc: doc as unknown as Document, scrolls, body: doc.body.style, html: doc.documentElement.style };
}

describe("lockScroll", () => {
  it("pins the page where it was and puts it back on release", () => {
    const { doc, scrolls, body, html } = fakeDocument(640);
    const release = lockScroll(doc);
    expect(html.overflow).toBe("hidden");
    expect(body.position).toBe("fixed");
    expect(body.top).toBe("-640px");
    release();
    expect(html.overflow).toBe("");
    expect(body.position).toBe("");
    expect(scrolls).toEqual([640]);
  });

  it("keeps the page locked until the last of two stacked dialogs closes", () => {
    const { doc, scrolls, body } = fakeDocument(200);
    const outer = lockScroll(doc);
    const inner = lockScroll(doc);
    inner();
    inner();
    expect(body.position).toBe("fixed");
    outer();
    expect(body.position).toBe("");
    expect(scrolls).toEqual([200]);
  });
});
