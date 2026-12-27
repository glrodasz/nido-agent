import { useEffect, useState } from "preact/hooks";

/** The width where the card switches to its phone layout; keep in step with the CSS. */
export const PHONE_QUERY = "(max-width: 560px)";

/** Whether the page is at its phone layout, following the window as it resizes. */
export function usePhone(): boolean {
  const [phone, setPhone] = useState(
    () => typeof window !== "undefined" && Boolean(window.matchMedia?.(PHONE_QUERY).matches),
  );
  useEffect(() => {
    const query = window.matchMedia?.(PHONE_QUERY);
    if (!query) return;
    const update = () => setPhone(query.matches);
    update();
    query.addEventListener("change", update);
    return () => query.removeEventListener("change", update);
  }, []);
  return phone;
}
