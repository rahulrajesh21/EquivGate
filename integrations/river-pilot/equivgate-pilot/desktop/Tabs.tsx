import { useId, useRef, type KeyboardEvent, type ReactNode } from 'react';

// The report's tabs, by the usual rules for the keyboard: arrows move between them, Tab leaves them.

export function Tabs<T extends string>({
  tabs,
  active,
  change,
  children,
}: {
  tabs: { id: T; label: string }[];
  active: T;
  change: (to: T) => void;
  children: ReactNode;
}) {
  const id = useId();
  const strip = useRef<HTMLDivElement>(null);
  const move = (event: KeyboardEvent) => {
    const at = tabs.findIndex((tab) => tab.id === active);
    const to = { ArrowLeft: at - 1, ArrowRight: at + 1, Home: 0, End: tabs.length - 1 }[event.key];
    if (to === undefined || event.metaKey || event.ctrlKey || event.altKey) return;
    event.preventDefault();
    const next = (to + tabs.length) % tabs.length;
    change(tabs[next].id);
    strip.current?.querySelectorAll('button')[next]?.focus();
  };
  return (
    <>
      <div className="equivgate-tabs" role="tablist" aria-label="Parts of the report" ref={strip} onKeyDown={move}>
        {tabs.map((tab) => (
          <button
            key={tab.id}
            type="button"
            role="tab"
            id={`${id}-${tab.id}`}
            aria-selected={tab.id === active}
            aria-controls={`${id}-panel`}
            tabIndex={tab.id === active ? 0 : -1}
            onClick={() => change(tab.id)}
          >
            {tab.label}
          </button>
        ))}
      </div>
      <div className="equivgate-tab" role="tabpanel" id={`${id}-panel`} aria-labelledby={`${id}-${active}`}>
        {children}
      </div>
    </>
  );
}
