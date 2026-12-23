import { useEffect, useRef } from "react";
import { X } from "lucide-react";

export function Dialog({
  title,
  close,
  busy = false,
  children,
}: {
  title: string;
  close: () => void;
  busy?: boolean;
  children: React.ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const node = ref.current!;
    const previous = document.activeElement;
    node.showModal();
    return () => {
      node.close();
      if (previous instanceof HTMLElement && previous.isConnected)
        previous.focus();
    };
  }, []);
  return (
    <dialog
      ref={ref}
      aria-label={title}
      onCancel={(event) => {
        if (busy) event.preventDefault();
        else close();
      }}
      onClick={(e) => {
        if (e.target === ref.current && !busy) close();
      }}
    >
      <div className="dialog-body">
        <div className="flex items-center justify-between mb-6">
          <h2>{title}</h2>
          <button
            className="icon"
            aria-label="Close"
            onClick={close}
            disabled={busy}
          >
            <X />
          </button>
        </div>
        {children}
      </div>
    </dialog>
  );
}

export function Loading({
  error,
  retry,
}: {
  error: string;
  retry: () => void;
}) {
  return (
    <div className="empty" role="status">
      {error ? (
        <>
          <p>{error}</p>
          <button className="outline-btn" onClick={retry}>
            Try again
          </button>
        </>
      ) : (
        "Opening library…"
      )}
    </div>
  );
}
