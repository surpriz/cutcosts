import { HardDrive, type LucideIcon } from "lucide-react";

interface CostByTypeProps {
  countByType: Record<string, number>;
  costByType: Record<string, number>;
  icons: Record<string, LucideIcon>;
  formatType: (type: string) => string;
}

const MAX_TYPES = 10;

/** Possible savings per resource type, largest first. Same content on every plan. */
export function CostByType({ countByType, costByType, icons, formatType }: CostByTypeProps) {
  const total = Object.values(costByType).reduce((sum, cost) => sum + cost, 0);
  const rows = Object.entries(countByType)
    .map(([type, count]) => ({ type, count, cost: costByType[type] ?? 0 }))
    .sort((a, b) => b.cost - a.cost)
    .slice(0, MAX_TYPES);

  return (
    <ul className="space-y-4">
      {rows.map(({ type, count, cost }) => {
        const Icon = icons[type] ?? HardDrive;
        // Share of the money, not of the number of resources.
        const share = total > 0 ? (cost / total) * 100 : 0;
        return (
          <li key={type} className="space-y-2">
            <div className="flex items-center justify-between">
              <div className="flex flex-1 items-center gap-3">
                <Icon className="h-5 w-5 flex-shrink-0 text-gray-600" />
                <span className="text-sm font-semibold text-gray-700">{formatType(type)}</span>
              </div>
              <div className="flex items-center gap-4">
                <span className="text-sm text-gray-600">
                  {count} {count === 1 ? "resource" : "resources"}
                </span>
                <span className="min-w-[80px] text-right font-bold text-gray-900">
                  ${cost.toFixed(2)}/mo
                </span>
              </div>
            </div>
            <div className="relative h-2 overflow-hidden rounded-full bg-gray-200">
              <div
                className="absolute h-full rounded-full bg-gradient-to-r from-blue-500 to-purple-600"
                style={{ width: `${share}%` }}
              />
            </div>
            <p className="text-xs text-gray-500">{share.toFixed(1)}% of possible savings</p>
          </li>
        );
      })}
    </ul>
  );
}
