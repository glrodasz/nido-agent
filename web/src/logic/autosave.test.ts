import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { type AutosaveState, createAutosave } from "./autosave";

function setup(save: (v: number) => Promise<void>) {
  const states: AutosaveState[] = [];
  const auto = createAutosave<number>(save, (s) => states.push(s), 500);
  return { auto, states };
}

describe("createAutosave", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => vi.useRealTimers());

  it("saves only the newest value once the form is still", async () => {
    const save = vi.fn(async () => {});
    const { auto, states } = setup(save);
    auto.schedule(1);
    await vi.advanceTimersByTimeAsync(300);
    auto.schedule(2);
    await vi.advanceTimersByTimeAsync(499);
    expect(save).not.toHaveBeenCalled();
    await vi.advanceTimersByTimeAsync(1);
    expect(save).toHaveBeenCalledTimes(1);
    expect(save).toHaveBeenCalledWith(2);
    expect(states.at(-1)).toBe("saved");
    expect(auto.busy()).toBe(false);
  });

  it("sends a change made during a save right after it", async () => {
    let finish: () => void = () => {};
    const save = vi.fn(() => new Promise<void>((r) => (finish = r)));
    const { auto, states } = setup(save);
    auto.schedule(1);
    auto.flush();
    auto.schedule(2);
    auto.flush();
    expect(save).toHaveBeenCalledTimes(1);
    expect(auto.busy()).toBe(true);
    finish();
    await vi.advanceTimersByTimeAsync(0);
    expect(save).toHaveBeenLastCalledWith(2);
    finish();
    await vi.advanceTimersByTimeAsync(0);
    expect(save).toHaveBeenCalledTimes(2);
    expect(states.at(-1)).toBe("saved");
  });

  it("reports a failure and retries the same value", async () => {
    const save = vi.fn().mockRejectedValueOnce(new Error("down")).mockResolvedValue(undefined);
    const { auto, states } = setup(save);
    auto.schedule(7);
    await vi.advanceTimersByTimeAsync(500);
    expect(states.at(-1)).toBe("failed");
    auto.retry();
    await vi.advanceTimersByTimeAsync(0);
    expect(save).toHaveBeenLastCalledWith(7);
    expect(states.at(-1)).toBe("saved");
  });

  it("flush saves at once and does nothing when nothing waits", async () => {
    const save = vi.fn(async () => {});
    const { auto } = setup(save);
    auto.flush();
    expect(save).not.toHaveBeenCalled();
    auto.schedule(3);
    auto.flush();
    expect(save).toHaveBeenCalledWith(3);
    await vi.advanceTimersByTimeAsync(1000);
    expect(save).toHaveBeenCalledTimes(1);
  });
});
