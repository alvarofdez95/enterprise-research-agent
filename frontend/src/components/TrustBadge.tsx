import { getTrustLevelMeta, type TrustLevel } from "../research/citations";

interface TrustBadgeProps {
  level: TrustLevel;
  showCode?: boolean;
}

export function TrustBadge({ level, showCode = false }: TrustBadgeProps) {
  const meta = getTrustLevelMeta(level);
  return (
    <span
      data-trust-level={level}
      title={meta.description}
      className={`inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-medium ${meta.badgeClass}`}
    >
      <span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${meta.dotClass}`} />
      <span>{meta.label}</span>
      {showCode && <span className="font-mono text-[10px] opacity-80">({meta.shortLabel})</span>}
    </span>
  );
}
