import type { ComponentChildren } from "preact";
import { useEffect, useRef, useState } from "preact/hooks";
import { t } from "../i18n";
import Spinner from "./Spinner";
import { lockScroll } from "../logic/scrollLock";

interface Props {
  title: string;
  body: string;
  // What the question is about, shown between the question and its consequence.
  children?: ComponentChildren;
  confirmLabel: string;
  onConfirm: () => Promise<void>;
  onClose: () => void;
}

/** Asks before an action the family may not mean: a native modal dialog, like the poster viewer,
 * so Escape, focus and the backdrop work as people expect. It stays open, with the spinner on its
 * confirm button, until the action is done. */
export default function ConfirmDialog({
  title,
  body,
  children,
  confirmLabel,
  onConfirm,
  onClose,
}: Props) {
  const ref = useRef<HTMLDialogElement>(null);
  const [working, setWorking] = useState(false);

  useEffect(() => {
    const dialog = ref.current;
    if (dialog && !dialog.open) dialog.showModal?.();
    return lockScroll();
  }, []);

  async function confirm() {
    setWorking(true);
    try {
      await onConfirm();
    } finally {
      ref.current?.close();
    }
  }

  return (
    <dialog
      ref={ref}
      class="confirm-dialog"
      aria-labelledby="confirm-dialog-title"
      aria-describedby="confirm-dialog-body"
      onClose={onClose}
      onCancel={(e) => {
        if (working) e.preventDefault();
      }}
      onClick={(e) => {
        if (e.target === e.currentTarget && !working) ref.current?.close();
      }}
    >
      <div class="confirm-dialog-content">
        <h2 id="confirm-dialog-title" class="confirm-dialog-title">
          {title}
        </h2>
        {children}
        <p id="confirm-dialog-body" class="muted">
          {body}
        </p>
        <div class="confirm-dialog-actions">
          <button
            type="button"
            class="link link-quiet"
            disabled={working}
            onClick={() => ref.current?.close()}
          >
            {t.marks.cancel}
          </button>
          <button
            type="button"
            class="btn btn-primary confirm-dialog-ok"
            aria-busy={working}
            disabled={working}
            onClick={confirm}
          >
            {working && <Spinner />}
            {confirmLabel}
          </button>
        </div>
      </div>
    </dialog>
  );
}
