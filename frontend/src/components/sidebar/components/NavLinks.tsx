import { href, type Route } from "@/route.ts";

interface NavItem {
  label: string;
  target: Route;
  matches: Route["screen"][];
  count?: number | undefined;
}

export function NavLinks({
  route,
  caseCount,
  pendingCount,
}: {
  route: Route;
  caseCount: number | undefined;
  pendingCount: number | undefined;
}) {
  const nav: NavItem[] = [
    { label: "Cases", target: { screen: "cases" }, matches: ["cases", "case"], count: caseCount },
    {
      label: "Review queue",
      target: { screen: "runs" },
      matches: ["runs", "run"],
      count: pendingCount,
    },
    { label: "Meeting room", target: { screen: "meeting" }, matches: ["meeting"] },
    { label: "Policy", target: { screen: "policy" }, matches: ["policy"] },
  ];

  return (
    <nav className="mt-7 space-y-0.5">
      {nav.map((item) => {
        const current = item.matches.includes(route.screen);

        return (
          <a
            key={item.label}
            href={href(item.target)}
            className={`flex w-full items-center justify-between rounded-lg px-2.5 py-1.5 text-left text-sm transition-colors ${
              current ? "bg-white font-medium text-ink shadow-card" : "text-ink-2 hover:bg-cream-2"
            }`}
          >
            {item.label}
            {item.count !== undefined && <span className="text-xs text-ink-3">{item.count}</span>}
          </a>
        );
      })}
    </nav>
  );
}
