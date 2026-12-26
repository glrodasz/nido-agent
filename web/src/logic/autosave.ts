/** Where an autosaved form stands: nothing to save, waiting to save, saving, saved, or failed. */
export type AutosaveState = "idle" | "pending" | "saving" | "saved" | "failed";

export interface Autosave<T> {
  /** Save `value` once the form has been still for the delay; a newer value replaces it. */
  schedule: (value: T) => void;
  /** Save what is waiting now, without the delay (the page is closing, the tab changes). */
  flush: () => void;
  /** Try the last value that failed again. */
  retry: () => void;
  /** True while a change is waiting or on its way, so leaving the page would lose it. */
  busy: () => boolean;
  /** Drop the timer; what is already on its way still finishes. */
  cancel: () => void;
}

/**
 * Saves the latest value after a pause, one save at a time: a change made while a save is on
 * its way goes right after it, and only the newest change is ever sent.
 */
export function createAutosave<T>(
  save: (value: T) => Promise<void>,
  onState: (state: AutosaveState, error?: unknown) => void,
  delayMs = 700,
): Autosave<T> {
  let waiting: { value: T } | null = null;
  let failed: { value: T } | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let inFlight = false;

  function clearTimer() {
    if (timer !== null) clearTimeout(timer);
    timer = null;
  }

  async function run() {
    clearTimer();
    if (inFlight || !waiting) return;
    const { value } = waiting;
    waiting = null;
    inFlight = true;
    onState("saving");
    try {
      await save(value);
      failed = null;
      inFlight = false;
      if (waiting) run();
      else onState("saved");
    } catch (err) {
      inFlight = false;
      if (waiting) return run();
      failed = { value };
      onState("failed", err);
    }
  }

  return {
    schedule(value) {
      waiting = { value };
      failed = null;
      clearTimer();
      if (!inFlight) onState("pending");
      timer = setTimeout(run, delayMs);
    },
    flush() {
      if (waiting) run();
    },
    retry() {
      if (!failed || waiting) return;
      waiting = failed;
      run();
    },
    busy: () => inFlight || waiting !== null,
    cancel: clearTimer,
  };
}
