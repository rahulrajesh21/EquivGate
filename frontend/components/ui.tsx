"use client";

/**
 * Small shared building blocks for a dense, neutral UI: buttons, segmented controls, status icons,
 * avatars, labels, panels and property rows. Colour carries status; everything else stays quiet.
 */
import type { ButtonHTMLAttributes, ReactNode } from "react";

export function cx(...parts: (string | false | null | undefined)[]): string {
  return parts.filter(Boolean).join(" ");
}

// --- Buttons ---------------------------------------------------------------------------------------

type ButtonVariant = "primary" | "secondary" | "ghost" | "danger";

const BUTTON: Record<ButtonVariant, string> = {
  primary: "bg-accent text-white hover:bg-accent-hover border border-white/10 shadow-[0_1px_0_rgb(255_255_255/0.08)_inset]",
  secondary: "bg-surface-2 text-fg hover:bg-surface-3 border border-line-strong",
  ghost: "text-fg-2 hover:text-fg hover:bg-hover border border-transparent",
  danger: "bg-st-urgent/15 text-[#ffb4b4] hover:bg-st-urgent/25 border border-st-urgent/40",
};

export function Button({
  variant = "secondary",
  size = "sm",
  className,
  children,
  ...rest
}: ButtonHTMLAttributes<HTMLButtonElement> & { variant?: ButtonVariant; size?: "xs" | "sm" | "md" }) {
  const sizing = size === "xs" ? "h-6 px-2 text-[12px]" : size === "md" ? "h-8 px-3.5 text-[13px]" : "h-7 px-2.5 text-[12.5px]";
  return (
    <button
      type="button"
      {...rest}
      className={cx(
        "inline-flex items-center justify-center gap-1.5 rounded-md font-medium whitespace-nowrap transition-colors disabled:cursor-not-allowed disabled:opacity-45",
        sizing,
        BUTTON[variant],
        className
      )}
    >
      {children}
    </button>
  );
}

// --- Segmented control -----------------------------------------------------------------------------

export function Segmented<T extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: T;
  options: { value: T; label: ReactNode; title?: string; tone?: "danger" }[];
  onChange: (value: T) => void;
  label: string;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex h-7 items-center rounded-md border border-line bg-sidebar p-0.5">
      {options.map((o) => {
        const active = o.value === value;
        return (
          <button
            key={o.value}
            type="button"
            role="radio"
            aria-checked={active}
            title={o.title}
            onClick={() => onChange(o.value)}
            className={cx(
              "h-full rounded-[5px] px-2.5 text-[12px] font-medium transition-colors",
              active
                ? o.tone === "danger"
                  ? "bg-st-urgent/20 text-[#ffb4b4]"
                  : "bg-surface-3 text-fg shadow-[0_1px_2px_rgb(0_0_0/0.4)]"
                : "text-fg-3 hover:text-fg-2"
            )}
          >
            {o.label}
          </button>
        );
      })}
    </div>
  );
}

// --- Status icons ----------------------------------------------------------------------------------

export type StatusKind = "todo" | "progress" | "review" | "done" | "urgent" | "canceled" | "backlog";

const STATUS_COLOR: Record<StatusKind, string> = {
  backlog: "var(--color-fg-3)",
  todo: "var(--color-st-todo)",
  progress: "var(--color-st-progress)",
  review: "var(--color-st-review)",
  done: "var(--color-st-done)",
  urgent: "var(--color-st-urgent)",
  canceled: "var(--color-fg-3)",
};

/** Circle icons: dashed (backlog), empty (to do), half (in progress), three-quarter (review), check (done). */
export function StatusIcon({ kind, size = 14 }: { kind: StatusKind; size?: number }) {
  const c = STATUS_COLOR[kind];
  const common = { width: size, height: size, viewBox: "0 0 14 14", "aria-hidden": true } as const;
  if (kind === "done") {
    return (
      <svg {...common}>
        <circle cx="7" cy="7" r="6" fill={c} />
        <path d="M4.3 7.2 6.1 9 9.8 5.2" fill="none" stroke="#0f1012" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    );
  }
  if (kind === "urgent") {
    return (
      <svg {...common}>
        <rect x="1" y="1" width="12" height="12" rx="3" fill={c} />
        <path d="M7 3.8v3.8" stroke="#0f1012" strokeWidth="1.7" strokeLinecap="round" />
        <circle cx="7" cy="10" r="0.95" fill="#0f1012" />
      </svg>
    );
  }
  if (kind === "canceled") {
    return (
      <svg {...common}>
        <circle cx="7" cy="7" r="6" fill={c} />
        <path d="M5 5l4 4M9 5l-4 4" stroke="#0f1012" strokeWidth="1.5" strokeLinecap="round" />
      </svg>
    );
  }
  const fraction = kind === "progress" ? 0.5 : kind === "review" ? 0.75 : 0;
  return (
    <svg {...common}>
      <circle
        cx="7"
        cy="7"
        r="5.6"
        fill="none"
        stroke={c}
        strokeWidth="1.5"
        strokeDasharray={kind === "backlog" ? "1.6 1.6" : undefined}
      />
      {fraction > 0 && <path d={pie(fraction)} fill={c} />}
    </svg>
  );
}

function pie(fraction: number): string {
  const r = 3.2;
  const a = fraction * 2 * Math.PI;
  const x = 7 + r * Math.sin(a);
  const y = 7 - r * Math.cos(a);
  return `M7 7 L7 ${7 - r} A${r} ${r} 0 ${fraction > 0.5 ? 1 : 0} 1 ${x.toFixed(2)} ${y.toFixed(2)} Z`;
}

/** Task states of the migration swarm, as status icons and names. */
export const TASK_STATUS: Record<string, { kind: StatusKind; label: string }> = {
  ASSIGNED: { kind: "todo", label: "Assigned" },
  IN_REVIEW: { kind: "review", label: "In review" },
  REVISION_REQUESTED: { kind: "progress", label: "Changes requested" },
  DONE: { kind: "done", label: "Done" },
  ESCALATED: { kind: "urgent", label: "Escalated" },
};

export function TaskStatus({ status, withLabel = true }: { status: string; withLabel?: boolean }) {
  const s = TASK_STATUS[status] ?? { kind: "todo" as StatusKind, label: status };
  return (
    <span className="inline-flex items-center gap-1.5 whitespace-nowrap text-[12px] text-fg-2" title={s.label}>
      <StatusIcon kind={s.kind} />
      {withLabel && s.label}
    </span>
  );
}

// --- Labels and avatars ----------------------------------------------------------------------------

export function Label({ children, color = "var(--color-fg-3)", title }: { children: ReactNode; color?: string; title?: string }) {
  return (
    <span
      title={title}
      className="inline-flex h-[22px] items-center gap-1.5 whitespace-nowrap rounded-full border border-line-strong px-2 text-[11.5px] text-fg-2"
    >
      <span className="h-2 w-2 rounded-full" style={{ background: color }} />
      {children}
    </span>
  );
}

export function Avatar({
  initials,
  color,
  size = 20,
  ring,
  title,
}: {
  initials: string;
  color: string;
  size?: number;
  ring?: string;
  title?: string;
}) {
  return (
    <span
      title={title}
      className="inline-flex shrink-0 items-center justify-center rounded-full font-semibold text-white/95"
      style={{
        width: size,
        height: size,
        fontSize: Math.max(8.5, size * 0.4),
        background: color,
        boxShadow: ring ? `0 0 0 1.5px var(--color-app), 0 0 0 3px ${ring}` : undefined,
      }}
    >
      {initials}
    </span>
  );
}

// --- Panels and properties -------------------------------------------------------------------------

export function Panel({
  title,
  icon,
  actions,
  children,
  className,
  bodyClassName,
}: {
  title?: ReactNode;
  icon?: ReactNode;
  actions?: ReactNode;
  children: ReactNode;
  className?: string;
  bodyClassName?: string;
}) {
  return (
    <section className={cx("rounded-lg border border-line bg-surface", className)}>
      {(title || actions) && (
        <header className="flex min-h-10 flex-wrap items-center justify-between gap-2 border-b border-line px-4 py-1.5">
          <h2 className="flex items-center gap-2 text-[13px] font-medium text-fg">
            {icon}
            {title}
          </h2>
          {actions && <div className="flex flex-wrap items-center gap-1.5">{actions}</div>}
        </header>
      )}
      <div className={bodyClassName}>{children}</div>
    </section>
  );
}

export function Tabs<T extends string>({
  value,
  tabs,
  onChange,
}: {
  value: T;
  tabs: { value: T; label: ReactNode; count?: number }[];
  onChange: (value: T) => void;
}) {
  return (
    <nav role="tablist" className="flex items-center gap-0.5">
      {tabs.map((t) => (
        <button
          key={t.value}
          type="button"
          role="tab"
          aria-selected={value === t.value}
          onClick={() => onChange(t.value)}
          className={cx(
            "inline-flex h-7 items-center gap-1.5 rounded-md px-2.5 text-[12.5px] font-medium transition-colors",
            value === t.value ? "bg-surface-3 text-fg" : "text-fg-3 hover:bg-hover hover:text-fg-2"
          )}
        >
          {t.label}
          {t.count !== undefined && <span className="text-[11.5px] font-normal text-fg-3">{t.count}</span>}
        </button>
      ))}
    </nav>
  );
}

export function PropertyRow({ label, children }: { label: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[104px_minmax(0,1fr)] items-start gap-2 py-1">
      <span className="pt-[3px] text-[12px] text-fg-3">{label}</span>
      <div className="min-w-0 text-[12.5px] text-fg">{children}</div>
    </div>
  );
}

export function SectionLabel({ children, actions }: { children: ReactNode; actions?: ReactNode }) {
  return (
    <div className="flex items-center justify-between pb-1.5 pt-3">
      <span className="text-[11.5px] font-medium text-fg-3">{children}</span>
      {actions}
    </div>
  );
}

export function EmptyState({ children }: { children: ReactNode }) {
  return <p className="px-4 py-6 text-center text-[12.5px] text-fg-3">{children}</p>;
}

export function Notice({ tone = "info", title, children }: { tone?: "info" | "danger" | "warn"; title?: ReactNode; children: ReactNode }) {
  const styles = {
    info: "border-line-strong bg-surface-2 text-fg-2",
    warn: "border-st-progress/35 bg-st-progress/10 text-[#f3dca0]",
    danger: "border-st-urgent/40 bg-st-urgent/10 text-[#ffc4c4]",
  };
  return (
    <div className={cx("rounded-md border px-3 py-2 text-[12.5px]", styles[tone])}>
      {title && <div className="mb-0.5 font-medium text-fg">{title}</div>}
      {children}
    </div>
  );
}

/** Thin progress bar. */
export function Meter({ value, color = "var(--color-accent)" }: { value: number; color?: string }) {
  return (
    <div className="h-1.5 w-full overflow-hidden rounded-full bg-surface-3">
      <div className="h-full rounded-full transition-all duration-500" style={{ width: `${Math.max(0, Math.min(100, value))}%`, background: color }} />
    </div>
  );
}

/** Ring that fills as work completes, like a project's progress icon. */
export function ProgressRing({ value, size = 16, color = "var(--color-st-done)" }: { value: number; size?: number; color?: string }) {
  const r = 6;
  const c = 2 * Math.PI * r;
  const v = Math.max(0, Math.min(1, value));
  return (
    <svg width={size} height={size} viewBox="0 0 16 16" aria-hidden>
      <circle cx="8" cy="8" r={r} fill="none" stroke="var(--color-surface-3)" strokeWidth="2" />
      <circle
        cx="8"
        cy="8"
        r={r}
        fill="none"
        stroke={color}
        strokeWidth="2"
        strokeDasharray={`${(c * v).toFixed(2)} ${c.toFixed(2)}`}
        strokeLinecap="round"
        transform="rotate(-90 8 8)"
      />
    </svg>
  );
}
