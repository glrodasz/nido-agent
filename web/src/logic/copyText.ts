// Puts text on the clipboard from a button press.
//
// `navigator.clipboard` alone is not enough: iOS browsers other than Safari (Brave, Chrome,
// in-app views) can lack it or refuse it, and the Quality page's Copy button then did nothing.
// So the press first copies the old way, from a selected off-screen textarea, which works
// wherever a tap counts as a user gesture, and only then asks the Clipboard API.

/** Copies by selecting the text in a textarea; must run inside the press's own handler. */
export function copyBySelection(text: string, doc: Document = document): boolean {
  const area = doc.createElement("textarea");
  area.value = text;
  // Read-only keeps the phone's keyboard closed; 16px keeps iOS from zooming into the field.
  area.setAttribute("readonly", "");
  area.setAttribute("aria-hidden", "true");
  area.style.cssText = "position:fixed;top:0;left:-9999px;font-size:16px;opacity:0";
  const focused = doc.activeElement as HTMLElement | null;
  doc.body.appendChild(area);
  try {
    area.select();
    // iOS ignores select() on a textarea; the explicit range is what selects there.
    area.setSelectionRange(0, text.length);
    return doc.execCommand("copy");
  } catch {
    return false;
  } finally {
    area.remove();
    focused?.focus?.();
  }
}

/** True when the text reached the clipboard. Call it straight from the click handler. */
export async function copyText(text: string): Promise<boolean> {
  if (copyBySelection(text)) return true;
  try {
    await navigator.clipboard.writeText(text);
    return true;
  } catch {
    return false;
  }
}
