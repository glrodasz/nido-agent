import { afterEach, describe, expect, it, vi } from "vitest";
import { copyBySelection, copyText } from "./copyText";

function fakeDocument(copies: boolean | Error) {
  const area = {
    value: "",
    style: { cssText: "" },
    setAttribute: vi.fn(),
    select: vi.fn(),
    setSelectionRange: vi.fn(),
    remove: vi.fn(),
  };
  const button = { focus: vi.fn() };
  const doc = {
    activeElement: button,
    body: { appendChild: vi.fn() },
    createElement: vi.fn(() => area),
    execCommand: vi.fn(() => {
      if (copies instanceof Error) throw copies;
      return copies;
    }),
  };
  return { doc: doc as unknown as Document, area, button, execCommand: doc.execCommand };
}

afterEach(() => vi.unstubAllGlobals());

describe("copyBySelection", () => {
  it("selects the whole text, copies it and cleans up", () => {
    const { doc, area, button, execCommand } = fakeDocument(true);
    expect(copyBySelection("# eva y beba", doc)).toBe(true);
    expect(area.value).toBe("# eva y beba");
    expect(area.setSelectionRange).toHaveBeenCalledWith(0, 12);
    expect(execCommand).toHaveBeenCalledWith("copy");
    expect(area.remove).toHaveBeenCalled();
    expect(button.focus).toHaveBeenCalled();
  });

  it("says no when the browser refuses or throws", () => {
    expect(copyBySelection("x", fakeDocument(false).doc)).toBe(false);
    const broken = fakeDocument(new Error("not allowed"));
    expect(copyBySelection("x", broken.doc)).toBe(false);
    expect(broken.area.remove).toHaveBeenCalled();
  });
});

describe("copyText", () => {
  it("does not need the Clipboard API when the selection copy works", async () => {
    vi.stubGlobal("document", fakeDocument(true).doc);
    vi.stubGlobal("navigator", {});
    expect(await copyText("x")).toBe(true);
  });

  it("falls back to the Clipboard API", async () => {
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal("document", fakeDocument(false).doc);
    vi.stubGlobal("navigator", { clipboard: { writeText } });
    expect(await copyText("x")).toBe(true);
    expect(writeText).toHaveBeenCalledWith("x");
  });

  it("reports a failure when neither way works", async () => {
    vi.stubGlobal("document", fakeDocument(false).doc);
    vi.stubGlobal("navigator", {});
    expect(await copyText("x")).toBe(false);
  });
});
